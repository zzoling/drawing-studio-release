"""Unit & API tests for Cut 3: CU Budget Hard Fuse Guard and Day-0 QuickStart Wizard."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

if 'DRAWING_DATA' not in os.environ:
    os.environ['DRAWING_DATA'] = tempfile.mkdtemp(prefix='drawing-test-cut3-')

from . import main
from .cu_accounting import CuLedger, DEFAULT_BUDGET_CONFIG, evaluate_cu_budget, normalize_budget_config
from .database import Database
from .gpu_lease import GpuLeaseManager, ImageWorkload, LlmWorkload
from .llm_presets import LLM_PRESETS
from .model_catalog import lookup_catalog_model
from .quickstart import (
    build_quickstart_status,
    evaluate_oauth_expiry,
    get_quickstart_recipes,
    run_quickstart_preflight,
)
from .runtime import Runtime
from .workflows import WorkflowStore

ROOT = Path(__file__).resolve().parent.parent


class CuBudgetLogicTests(unittest.TestCase):
    def test_budget_evaluation_states_disabled_ok_warning_exceeded(self):
        # Disabled stays ok even when usage > limit
        disabled = evaluate_cu_budget(
            {'enabled': False, 'session_limit_cu': 5.0, 'daily_limit_cu': 15.0, 'warn_ratio': 0.8, 'action': 'block_new_jobs'},
            session_used_cu=9.5,
            daily_used_cu=20.0,
        )
        self.assertFalse(disabled['enabled'])
        self.assertEqual(disabled['status'], 'ok')
        self.assertIsNone(disabled['exceeded_reason'])

        # Ok (< 80%)
        ok = evaluate_cu_budget(
            {'enabled': True, 'session_limit_cu': 5.0, 'daily_limit_cu': 15.0, 'warn_ratio': 0.8, 'action': 'block_new_jobs'},
            session_used_cu=2.5,
            daily_used_cu=6.0,
        )
        self.assertEqual(ok['status'], 'ok')
        self.assertAlmostEqual(ok['session_ratio'], 0.5, places=3)
        self.assertAlmostEqual(ok['daily_ratio'], 0.4, places=3)

        # Warning (>= 80%, < 100%)
        warn = evaluate_cu_budget(
            {'enabled': True, 'session_limit_cu': 5.0, 'daily_limit_cu': 15.0, 'warn_ratio': 0.8, 'action': 'block_new_jobs'},
            session_used_cu=4.1,
            daily_used_cu=4.1,
        )
        self.assertEqual(warn['status'], 'warning')
        self.assertIsNone(warn['exceeded_reason'])

        # Exceeded by session
        exc_session = evaluate_cu_budget(
            {'enabled': True, 'session_limit_cu': 5.0, 'daily_limit_cu': 15.0, 'warn_ratio': 0.8, 'action': 'block_new_jobs'},
            session_used_cu=5.0,
            daily_used_cu=5.0,
        )
        self.assertEqual(exc_session['status'], 'exceeded')
        self.assertEqual(exc_session['exceeded_by'], 'session')
        self.assertIn('单次会话', exc_session['exceeded_reason'])

        # Exceeded by daily when session limit is null (unlimited)
        exc_daily = evaluate_cu_budget(
            {'enabled': True, 'session_limit_cu': None, 'daily_limit_cu': 10.0, 'warn_ratio': 0.8, 'action': 'auto_stop'},
            session_used_cu=3.0,
            daily_used_cu=10.5,
        )
        self.assertEqual(exc_daily['status'], 'exceeded')
        self.assertEqual(exc_daily['exceeded_by'], 'daily')
        self.assertIsNone(exc_daily['session_ratio'])
        self.assertIn('今日累计', exc_daily['exceeded_reason'])

    def test_budget_config_validation_rejects_invalid_values(self):
        with self.assertRaises(ValueError):
            normalize_budget_config({'session_limit_cu': -1})
        with self.assertRaises(ValueError):
            normalize_budget_config({'daily_limit_cu': 0})
        with self.assertRaises(ValueError):
            normalize_budget_config({'action': 'nuke_account'})
        with self.assertRaises(ValueError):
            normalize_budget_config({'warn_ratio': 1.5})
        with self.assertRaises(ValueError):
            normalize_budget_config({'warn_ratio': 0})
        with self.assertRaises(ValueError):
            normalize_budget_config({'session_limit_cu': True})
        with self.assertRaises(ValueError):
            normalize_budget_config({'session_limit_cu': 1e-9})
        with self.assertRaises(ValueError):
            normalize_budget_config({'session_limit_cu': 0.0004})
        with self.assertRaises(ValueError):
            normalize_budget_config({'daily_limit_cu': 1e300})
        with self.assertRaises(ValueError):
            normalize_budget_config({'daily_limit_cu': float('inf')})
        with self.assertRaises(ValueError):
            normalize_budget_config({'enabled': 'false'})

        valid = normalize_budget_config({'enabled': True, 'session_limit_cu': None, 'daily_limit_cu': 12.5, 'warn_ratio': 0.75, 'action': 'auto_stop'})
        self.assertTrue(valid['enabled'])
        self.assertIsNone(valid['session_limit_cu'])
        self.assertEqual(valid['daily_limit_cu'], 12.5)
        self.assertEqual(valid['warn_ratio'], 0.75)
        self.assertEqual(valid['action'], 'auto_stop')

    def test_ledger_daily_and_session_accumulation_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = Path(tmp) / 'cu_ledger.json'
            t0 = 1767225600.0  # 2026-01-01 00:00:00 UTC
            ledger = CuLedger(ledger_path)
            self.assertFalse(ledger.get_budget_config()['enabled'])

            ledger.update_budget({'enabled': True, 'session_limit_cu': 5.0, 'daily_limit_cu': 10.0, 'action': 'block_new_jobs'}, now=t0)
            # Complete one morning session consuming ~4.82 CU (1 hour L4)
            ledger.start_session('image', account_id='default', gpu='L4', endpoint='ep-1', started_at=t0)
            ledger.end_session('image', reason='manual', ended_at=t0 + 3600.0)

            # Start second session on same UTC day consuming ~3.6 CU (0.75h L4)
            ledger.start_session('image', account_id='default', gpu='L4', endpoint='ep-2', started_at=t0 + 7200.0)
            st_warn = ledger.budget_status(now=t0 + 7200.0 + 2700.0)
            self.assertEqual(st_warn['status'], 'warning')  # ~8.43 / 10.0 >= 0.8
            self.assertGreater(st_warn['daily_used_cu'], 8.0)

            # Push past 10.0 CU daily limit
            st_exc = ledger.budget_status(now=t0 + 7200.0 + 4200.0)
            self.assertEqual(st_exc['status'], 'exceeded')
            blocked, _ = ledger.should_block_new_jobs(now=t0 + 7200.0 + 4200.0)
            self.assertTrue(blocked)

            # Reload from disk and verify config & daily totals survived
            reloaded = CuLedger(ledger_path)
            self.assertTrue(reloaded.get_budget_config()['enabled'])
            self.assertEqual(reloaded.get_budget_config()['daily_limit_cu'], 10.0)
            self.assertEqual(reloaded.budget_status(now=t0 + 7200.0 + 4200.0)['status'], 'exceeded')

            # Next UTC day resets daily accumulation for completed sessions
            reloaded.end_session('image', reason='manual', ended_at=t0 + 11400.0)
            next_day_st = reloaded.budget_status(now=t0 + 90000.0)
            self.assertEqual(next_day_st['daily_used_cu'], 0.0)
            self.assertEqual(next_day_st['status'], 'ok')


class CuBudgetRoutesAndWatchdogTests(unittest.IsolatedAsyncioTestCase):
    async def test_budget_api_and_job_blocking_across_image_and_llm_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Database(root / 'studio.sqlite3')
            ledger = CuLedger(root / 'cu_ledger.json')
            now = time.time()
            # Active session burning 6.0 CU
            ledger.start_session('image', account_id='default', gpu='G4', endpoint='ep-g4', started_at=now - 1800.0)

            submitted_tasks = []

            class FakeTasks:
                async def submit(self, payload):
                    submitted_tasks.append(payload)
                    return {'id': 'task-ok', 'status': 'queued'}

            comfy_calls = []

            class FakeComfy:
                async def proxy(self, path, request):
                    comfy_calls.append((request.method, path))
                    return httpx.Response(200, json={'ok': True}) and main.JSONResponse({'ok': True, 'path': path})

            class FakeRuntime:
                handle = {'state': 'ready', 'endpoint': 'ep-g4', 'gpu': 'G4'}

                async def status(self):
                    return dict(self.handle)

                def reserve_start(self, *args, **kwargs):
                    return {'state': 'allocating'}

            class FakeLlmRuntime:
                handle = {'state': 'ready', 'endpoint': 'ep-llm', 'gpu': 'L4', 'model_alias': 'qwen3.8-27b-uncensored'}
                _active_requests = 0

                def get_config(self):
                    return {'model_alias': 'qwen3.8-27b-uncensored', 'engine': 'llama_cpp', 'enable_thinking': True}

                def reserve_start(self, *args, **kwargs):
                    return {'state': 'allocating'}

                async def proxy_http(self, method, path, payload=None, timeout=300.0):
                    return 200, {'content-type': 'application/json'}, b'{"id":"chatcmpl-ok","choices":[]}'

            with patch.object(main, 'db', db), \
                 patch.object(main, 'cu_ledger', ledger), \
                 patch.object(main, 'tasks', FakeTasks()), \
                 patch.object(main, 'comfy', FakeComfy()), \
                 patch.object(main, 'runtime', FakeRuntime()), \
                 patch.object(main, 'llm_runtime', FakeLlmRuntime()), \
                 patch.object(main.auth, 'check', lambda req: 'session'):
                transport = httpx.ASGITransport(app=main.app)
                async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
                    # Default disabled -> GET returns disabled & ok
                    r_get = await client.get('/api/cu/budget')
                    self.assertEqual(r_get.status_code, 200)
                    self.assertFalse(r_get.json()['enabled'])

                    # Invalid PUT rejected with 400
                    r_bad = await client.put('/api/cu/budget', json={'session_limit_cu': -5})
                    self.assertEqual(r_bad.status_code, 400)
                    r_bad_act = await client.put('/api/cu/budget', json={'action': 'invalid_action'})
                    self.assertEqual(r_bad_act.status_code, 400)

                    # Enable budget with 5.0 CU session limit (current session is ~6.0 CU -> exceeded)
                    r_put = await client.put('/api/cu/budget', json={
                        'enabled': True,
                        'session_limit_cu': 5.0,
                        'daily_limit_cu': 15.0,
                        'warn_ratio': 0.8,
                        'action': 'block_new_jobs',
                    })
                    self.assertEqual(r_put.status_code, 200)
                    self.assertEqual(r_put.json()['status'], 'exceeded')

                    # POST /api/tasks blocked with 402 + cu_budget_exceeded
                    r_task = await client.post('/api/tasks', json={'prompt': 'hello'})
                    self.assertEqual(r_task.status_code, 402)
                    body = r_task.json()
                    self.assertEqual(body['code'], 'cu_budget_exceeded')
                    self.assertEqual(body['error']['code'], 'cu_budget_exceeded')
                    self.assertGreaterEqual(body['session_used_cu'], 5.0)
                    self.assertEqual(body['session_limit_cu'], 5.0)
                    self.assertIn('suggestion', body)
                    self.assertEqual(submitted_tasks, [])

                    # POST /v1/images/generations blocked with 402 + cu_budget_exceeded
                    r_img = await client.post('/v1/images/generations', json={'prompt': 'cat'})
                    self.assertEqual(r_img.status_code, 402)
                    self.assertEqual(r_img.json()['code'], 'cu_budget_exceeded')

                    # POST /v1/chat/completions and /api/llm/v1/chat/completions blocked with 402
                    r_llm1 = await client.post('/v1/chat/completions', json={'model': 'qwen3.8-27b-uncensored', 'messages': [{'role': 'user', 'content': 'hi'}]})
                    self.assertEqual(r_llm1.status_code, 402)
                    self.assertEqual(r_llm1.json()['code'], 'cu_budget_exceeded')

                    r_llm2 = await client.post('/api/llm/v1/chat/completions', json={'model': 'qwen3.8-27b-uncensored', 'messages': [{'role': 'user', 'content': 'hi'}]})
                    self.assertEqual(r_llm2.status_code, 402)
                    self.assertEqual(r_llm2.json()['code'], 'cu_budget_exceeded')

                    # POST /comfy/prompt and POST /comfy/queue blocked with 402
                    r_comfy_prompt = await client.post('/comfy/prompt', json={'prompt': {}})
                    self.assertEqual(r_comfy_prompt.status_code, 402)
                    self.assertEqual(r_comfy_prompt.json()['code'], 'cu_budget_exceeded')

                    r_comfy_queue = await client.post('/comfy/queue/', json={'clear': False})
                    self.assertEqual(r_comfy_queue.status_code, 402)
                    self.assertEqual(r_comfy_queue.json()['code'], 'cu_budget_exceeded')

                    # POST /comfy/interrupt and GET /comfy/system_stats stay allowed
                    r_comfy_int = await client.post('/comfy/interrupt')
                    self.assertEqual(r_comfy_int.status_code, 200)
                    r_comfy_get = await client.get('/comfy/system_stats')
                    self.assertEqual(r_comfy_get.status_code, 200)
                    self.assertEqual(comfy_calls, [('POST', 'interrupt'), ('GET', 'system_stats')])

                    # POST /api/runtime/start, restart, gpu/switch, adopt & LLM equivalents blocked with 402
                    r_rt_start = await client.post('/api/runtime/start', json={'gpu': 'T4'})
                    self.assertEqual(r_rt_start.status_code, 402)
                    self.assertEqual(r_rt_start.json()['code'], 'cu_budget_exceeded')

                    r_rt_restart = await client.post('/api/runtime/restart')
                    self.assertEqual(r_rt_restart.status_code, 402)
                    self.assertEqual(r_rt_restart.json()['code'], 'cu_budget_exceeded')

                    r_llm_start = await client.post('/api/llm/runtime/start', json={'gpu': 'L4'})
                    self.assertEqual(r_llm_start.status_code, 402)
                    self.assertEqual(r_llm_start.json()['code'], 'cu_budget_exceeded')

                    r_llm_restart = await client.post('/api/llm/runtime/restart')
                    self.assertEqual(r_llm_restart.status_code, 402)
                    self.assertEqual(r_llm_restart.json()['code'], 'cu_budget_exceeded')

                    r_switch = await client.post('/api/gpu/switch', json={'target': 'llm'})
                    self.assertEqual(r_switch.status_code, 402)
                    self.assertEqual(r_switch.json()['code'], 'cu_budget_exceeded')

                    r_adopt_llm = await client.post('/api/runtime/adopt-llm', json={})
                    self.assertEqual(r_adopt_llm.status_code, 402)
                    self.assertEqual(r_adopt_llm.json()['code'], 'cu_budget_exceeded')

                    r_adopt_img = await client.post('/api/llm/runtime/adopt-image', json={})
                    self.assertEqual(r_adopt_img.status_code, 402)
                    self.assertEqual(r_adopt_img.json()['code'], 'cu_budget_exceeded')

                    # Switching to warn_only allows submissions again
                    r_warn_only = await client.put('/api/cu/budget', json={'action': 'warn_only'})
                    self.assertEqual(r_warn_only.status_code, 200)
                    r_task_ok = await client.post('/api/tasks', json={'prompt': 'allowed'})
                    self.assertEqual(r_task_ok.status_code, 202)
                    self.assertEqual(len(submitted_tasks), 1)
                    r_llm_ok = await client.post('/v1/chat/completions', json={'model': 'qwen3.8-27b-uncensored', 'messages': [{'role': 'user', 'content': 'hi'}]})
                    self.assertEqual(r_llm_ok.status_code, 200)

    async def test_watchdog_auto_stop_records_cu_budget_guard_and_defers_inflight_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Database(root / 'studio.sqlite3')
            ledger = CuLedger(root / 'cu_ledger.json')
            t0 = 1767225600.0
            ledger.update_budget({'enabled': True, 'session_limit_cu': 5.0, 'daily_limit_cu': 15.0, 'action': 'auto_stop'}, now=t0)
            ledger.start_session('image', account_id='default', gpu='G4', endpoint='ep-img', started_at=t0)
            ledger.start_session('llm', account_id='default', gpu='L4', endpoint='ep-llm', started_at=t0)

            cred = root / 'colab.json'
            cred.write_text(json.dumps({
                'client_id': 'cid', 'client_secret': 'sec', 'refresh_token': 'ref',
                'access_token': 'tok', 'expires_at': 9999999999,
            }))
            rt = Runtime(lambda: {'colab_credentials_file': str(cred), 'mode': 'persistent'}, lambda *a: None)
            rt.path = root / 'runtime.json'
            rt.handle = {'state': 'ready', 'gpu': 'G4', 'mode': 'persistent', 'endpoint': 'ep-img'}

            img_stops = []

            async def fake_img_stop(**kwargs):
                img_stops.append(kwargs)
                rt.handle['state'] = 'off'
                rt.handle['endpoint'] = None
                rt.handle['stop_trigger'] = kwargs.get('trigger')
                rt.handle['stop_reason'] = kwargs.get('reason')
                return rt._public()

            rt.stop = fake_img_stop

            llm_stops = []

            class FakeLlm:
                handle = {'state': 'ready', 'gpu': 'L4', 'mode': 'persistent', 'endpoint': 'ep-llm'}
                _active_requests = 1

                async def stop(self, **kwargs):
                    llm_stops.append(kwargs)
                    self.handle['state'] = 'off'
                    self.handle['endpoint'] = None
                    self.handle['stop_trigger'] = kwargs.get('trigger')
                    self.handle['stop_reason'] = kwargs.get('reason')
                    return dict(self.handle)

            llm_rt = FakeLlm()
            lease_mgr = GpuLeaseManager({
                'image': ImageWorkload(lambda: rt),
                'llm': LlmWorkload(lambda: llm_rt),
            })

            # Save an in-flight running task so image stop is safely deferred
            db.save('tasks', {'id': 't-writing', 'status': 'running'})

            t_exceeded = t0 + 3600.0  # > 5 CU
            with patch.object(main, 'db', db), \
                 patch.object(main, 'cu_ledger', ledger), \
                 patch.object(main, 'runtime', rt), \
                 patch.object(main, 'llm_runtime', llm_rt), \
                 patch.object(main, 'gpu_lease_manager', lease_mgr):
                main.sync_locks.clear()
                main.sync_tasks.clear()

                # Tick 1: both have active work -> deferred safely, zero abrupt kills
                res1 = await main.cu_budget_watchdog_tick(now=t_exceeded)
                self.assertTrue(res1['triggered'])
                self.assertEqual(res1['stopped'], [])
                self.assertEqual(set(res1['deferred']), {'image', 'llm'})
                self.assertEqual(img_stops, [])
                self.assertEqual(llm_stops, [])

                # Mark in-flight work completed -> Tick 2 cleanly stops both with stop_trigger="cu_budget_guard"
                db.save('tasks', {'id': 't-writing', 'status': 'completed'})
                llm_rt._active_requests = 0

                res2 = await main.cu_budget_watchdog_tick(now=t_exceeded + 30.0)
                self.assertTrue(res2['triggered'])
                self.assertEqual(set(res2['stopped']), {'image', 'llm'})
                self.assertEqual(res2['deferred'], [])
                self.assertEqual(len(img_stops), 1)
                self.assertEqual(img_stops[0]['trigger'], 'cu_budget_guard')
                self.assertIn('CU 预算硬熔断', img_stops[0]['reason'])
                self.assertEqual(rt.handle['stop_trigger'], 'cu_budget_guard')
                self.assertEqual(len(llm_stops), 1)
                self.assertEqual(llm_stops[0]['trigger'], 'cu_budget_guard')
                self.assertEqual(llm_rt.handle['stop_trigger'], 'cu_budget_guard')

    async def test_watchdog_max_defer_grace_forces_stop_and_cleans_caches_on_stop_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Database(root / 'studio.sqlite3')
            ledger = CuLedger(root / 'cu_ledger.json')
            t0 = 1767225600.0
            ledger.update_budget({'enabled': True, 'session_limit_cu': 5.0, 'daily_limit_cu': 15.0, 'action': 'auto_stop'}, now=t0)
            ledger.start_session('image', account_id='default', gpu='G4', endpoint='ep-img', started_at=t0)

            cred = root / 'colab.json'
            cred.write_text(json.dumps({
                'client_id': 'cid', 'client_secret': 'sec', 'refresh_token': 'ref',
                'access_token': 'tok', 'expires_at': 9999999999,
            }))
            rt = Runtime(lambda: {'colab_credentials_file': str(cred), 'mode': 'persistent'}, lambda *a: None)
            rt.path = root / 'runtime.json'
            rt.handle = {'state': 'ready', 'gpu': 'G4', 'mode': 'persistent', 'endpoint': 'ep-img'}
            db.save('tasks', {'id': 'stuck-task', 'status': 'running'})
            db.save('models', {'id': 'm1', 'filename': 'a.safetensors', 'status': 'ready', 'gpu_path': '/gpu/a.safetensors'})

            stop_attempts = []
            cache_invalidated = []

            async def failing_stop(**kwargs):
                stop_attempts.append(kwargs)
                raise RuntimeError('remote stop RPC failed')

            rt.stop = failing_stop
            lease_mgr = GpuLeaseManager({'image': ImageWorkload(lambda: rt)})

            t_exceeded = t0 + 3600.0
            main._budget_defer_since.clear()
            with patch.object(main, 'db', db), \
                 patch.object(main, 'cu_ledger', ledger), \
                 patch.object(main, 'runtime', rt), \
                 patch.object(main, 'llm_runtime', None), \
                 patch.object(main, 'gpu_lease_manager', lease_mgr), \
                 patch.object(main, '_invalidate_task_caches', lambda: cache_invalidated.append(True)):
                main.sync_locks.clear()
                main.sync_tasks.clear()

                # Within 60s grace period -> deferred
                res1 = await main.cu_budget_watchdog_tick(now=t_exceeded, max_defer_seconds=60.0)
                self.assertEqual(res1['deferred'], ['image'])
                self.assertEqual(stop_attempts, [])

                # Past 60s grace period -> forced stop runs; even when stop raises, finally resets GPU model states & invalidates caches
                with self.assertRaises(RuntimeError):
                    await main.cu_budget_watchdog_tick(now=t_exceeded + 61.0, max_defer_seconds=60.0)
                self.assertEqual(len(stop_attempts), 1)
                self.assertEqual(stop_attempts[0]['trigger'], 'cu_budget_guard')
                self.assertIn('超时强制关机', stop_attempts[0]['reason'])
                self.assertEqual(db.get('models', 'm1')['status'], 'drive')
                self.assertEqual(len(cache_invalidated), 1)
                self.assertNotIn('image', main._budget_defer_since)

    async def test_llm_closing_stream_calls_aclose_and_releases_active_requests_on_early_exit(self):
        from .routes.openai_compat import _closing_stream

        state = {'active_requests': 0, 'closed': False}

        async def fake_stream():
            state['active_requests'] += 1
            try:
                yield b'data: chunk1\n\n'
                yield b'data: chunk2\n\n'
                yield b'data: chunk3\n\n'
            finally:
                state['active_requests'] -= 1
                state['closed'] = True

        wrapped = _closing_stream(fake_stream())
        first = await wrapped.__anext__()
        self.assertEqual(first, b'data: chunk1\n\n')
        self.assertEqual(state['active_requests'], 1)
        # Simulate client disconnect closing StreamingResponse early
        await wrapped.aclose()
        self.assertTrue(state['closed'])
        self.assertEqual(state['active_requests'], 0)

    async def test_llm_closing_stream_disconnect_poll_breaks_and_closes_fast_producer(self):
        from .routes.openai_compat import _closing_stream

        state = {'active_requests': 0, 'closed': False, 'yielded': 0}

        async def fast_producer():
            state['active_requests'] += 1
            try:
                for i in range(100):
                    yield f'data: {i}\n\n'.encode()
            finally:
                state['active_requests'] -= 1
                state['closed'] = True

        class FakeRequest:
            def __init__(self):
                self.checks = 0

            async def is_disconnected(self):
                self.checks += 1
                return self.checks >= 2

        req = FakeRequest()
        chunks = []
        async for chunk in _closing_stream(fast_producer(), request=req, check_interval=4):
            chunks.append(chunk)
        self.assertEqual(len(chunks), 4)
        self.assertTrue(state['closed'])
        self.assertEqual(state['active_requests'], 0)


class QuickStartAndOAuthExpiryTests(unittest.IsolatedAsyncioTestCase):
    def test_oauth_7day_expiry_warning_boundaries_and_mtime_fallback(self):
        now = 1767225600.0

        # < 5 days (4.9 days) -> None
        res_ok = evaluate_oauth_expiry([
            {'purpose': 'colab', 'label': 'Colab (主账号)', 'configured': True, 'record': {'updated_at': now - 4.9 * 86400}},
        ], now=now)
        self.assertIsNone(res_ok)

        # 5.0 days -> warning
        res_warn5 = evaluate_oauth_expiry([
            {'purpose': 'colab', 'label': 'Colab (主账号)', 'configured': True, 'record': {'updated_at': now - 5.0 * 86400}},
        ], now=now)
        self.assertIsNotNone(res_warn5)
        self.assertEqual(res_warn5['level'], 'warning')
        self.assertEqual(res_warn5['days_since_auth'], 5.0)
        self.assertTrue(res_warn5['setup_doc_url'])

        # 6.9 days -> warning
        res_warn69 = evaluate_oauth_expiry([
            {'purpose': 'drive', 'label': 'Google Drive', 'configured': True, 'record': {'updated_at': now - 6.9 * 86400}},
        ], now=now)
        self.assertEqual(res_warn69['level'], 'warning')

        # >= 7.0 days -> expired
        res_exp = evaluate_oauth_expiry([
            {'purpose': 'colab', 'label': 'Colab (主账号)', 'configured': True, 'record': {'updated_at': now - 7.0 * 86400}},
            {'purpose': 'drive', 'label': 'Google Drive', 'configured': True, 'record': {'updated_at': now - 2.0 * 86400}},
        ], now=now)
        self.assertIsNotNone(res_exp)
        self.assertEqual(res_exp['level'], 'expired')
        self.assertEqual(res_exp['days_since_auth'], 7.0)

        # Fallback to file mtime when updated_at is absent in JSON
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'colab.json'
            p.write_text('{"client_id":"cid","refresh_token":"ref"}', encoding='utf-8')
            old_mtime = now - 6.2 * 86400
            os.utime(p, (old_mtime, old_mtime))
            res_mtime = evaluate_oauth_expiry([
                {'purpose': 'colab', 'label': 'Colab (主账号)', 'configured': True, 'record': {'client_id': 'cid'}, 'path': p},
            ], now=now)
            self.assertIsNotNone(res_mtime)
            self.assertEqual(res_mtime['level'], 'warning')
            self.assertAlmostEqual(res_mtime['days_since_auth'], 6.2, places=1)

    def test_quickstart_recipes_reference_real_workflows_presets_and_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = WorkflowStore(Path(tmp))
            ws.sync_bundled(ROOT / 'workflows')
            real_workflow_ids = {w['id'] for w in ws.list()}
            real_llm_preset_ids = {p['id'] for p in LLM_PRESETS}

            recipes = get_quickstart_recipes()
            self.assertEqual(len(recipes), 4)
            categories = [r['category'] for r in recipes]
            self.assertEqual(categories.count('image'), 2)
            self.assertEqual(categories.count('video'), 1)
            self.assertEqual(categories.count('llm'), 1)

            for r in recipes:
                self.assertTrue(r['id'])
                self.assertTrue(r['title'])
                self.assertTrue(r['recommended_gpu'])
                self.assertGreater(r['estimated_minutes'], 0)
                self.assertGreater(r['estimated_cu_per_run'], 0)
                self.assertTrue(r['required_models'])
                if r['category'] in ('image', 'video'):
                    self.assertIn(r['workflow_id'], real_workflow_ids, f"Unknown workflow_id: {r['workflow_id']}")
                else:
                    self.assertIn(r['llm_preset_id'], real_llm_preset_ids, f"Unknown llm_preset_id: {r['llm_preset_id']}")
                for req in r['required_models']:
                    self.assertIsNotNone(lookup_catalog_model(req['catalog_id']), f"Unknown catalog_id: {req['catalog_id']}")
                    self.assertGreater(req['approx_gb'], 0)

            h3_recipe = next(r for r in recipes if r['id'] == 'h3-turbo-video')
            self.assertEqual(h3_recipe['default_params'].get('video_vae'), 'minimax_h3_video_vae_int8_convrot.safetensors')
            self.assertIn('544×960', h3_recipe['tagline'])
            self.assertNotIn('768p', h3_recipe['tagline'])

    async def test_oauth_test_connection_email_backfill_preserves_updated_at(self):
        from .oauth_flow import OAuthFlowManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            orig_ts = 1767225600.0 - 6.0 * 86400  # 6 days ago
            drive_path = root / 'drive.json'
            drive_path.write_text(json.dumps({
                'client_id': 'cid',
                'refresh_token': 'ref',
                'access_token': 'tok',
                'expires_at': 9999999999,
                'updated_at': orig_ts,
            }), encoding='utf-8')

            class FakeOAuth:
                path = drive_path

                async def token(self, force=False):
                    return 'tok'

            class FakeClient:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return False

                async def get(self, url, **kwargs):
                    return httpx.Response(200, json={'user': {'emailAddress': 'drive-user@example.com', 'displayName': 'Drive User'}})

            mgr = OAuthFlowManager(
                runtime=SimpleNamespace(oauth=FakeOAuth()),
                drive=SimpleNamespace(oauth=FakeOAuth()),
                http_client_factory=lambda timeout=30: FakeClient(),
                time_fn=lambda: 1767225600.0,
            )
            res = await mgr.test_connection('drive')
            self.assertTrue(res['ok'])
            saved = json.loads(drive_path.read_text(encoding='utf-8'))
            self.assertEqual(saved['account_email'], 'drive-user@example.com')
            self.assertEqual(saved['updated_at'], orig_ts)
            self.assertEqual(saved['email_checked_at'], 1767225600.0)

    def test_preflight_detects_missing_models_gb_and_budget_headroom(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = WorkflowStore(root)
            ws.sync_bundled(ROOT / 'workflows')
            ledger = CuLedger(root / 'cu_ledger.json')

            # 1) Empty model library -> all 3 Anima models missing (~5.55 GB)
            pf_empty = run_quickstart_preflight(
                {'recipe_id': 'fast-first-image'},
                installed_models=[],
                workflows_store=ws,
                cu_ledger=ledger,
            )
            self.assertFalse(pf_empty['ready'])
            self.assertFalse(pf_empty['models_ready'])
            self.assertTrue(pf_empty['budget_ok'])
            self.assertEqual(len(pf_empty['missing_models']), 3)
            self.assertAlmostEqual(pf_empty['missing_total_gb'], 5.55, places=2)
            self.assertEqual(
                set(pf_empty['batch_download_payload']['catalog_ids']),
                {'anima-base-v1.0', 'qwen-3-06b-base', 'qwen-image-vae'},
            )
            self.assertEqual(pf_empty['recommended_params']['workflow_id'], 'anima-base')

            # 2) All 3 models present -> ready!
            installed = [
                {'id': 'm1', 'filename': 'anima-base-v1.0.safetensors', 'kind': 'diffusion_models', 'drive_file_id': 'd1', 'status': 'ready'},
                {'id': 'm2', 'filename': 'qwen_3_06b_base.safetensors', 'kind': 'text_encoders', 'drive_file_id': 'd2', 'status': 'drive'},
                {'id': 'm3', 'filename': 'qwen_image_vae.safetensors', 'kind': 'vae', 'drive_file_id': 'd3', 'status': 'drive'},
            ]
            pf_ready = run_quickstart_preflight(
                {'recipe_id': 'fast-first-image'},
                installed_models=installed,
                workflows_store=ws,
                cu_ledger=ledger,
            )
            self.assertTrue(pf_ready['ready'])
            self.assertTrue(pf_ready['models_ready'])
            self.assertEqual(len(pf_ready['present_models']), 3)
            self.assertEqual(pf_ready['missing_models'], [])
            self.assertEqual(pf_ready['missing_total_gb'], 0.0)
            self.assertIsNone(pf_ready['batch_download_payload'])

            # 3) Budget tight / exceeded -> budget_ok becomes False
            t0 = 1767225600.0
            ledger.update_budget({'enabled': True, 'session_limit_cu': 0.5, 'daily_limit_cu': 15.0, 'action': 'block_new_jobs'}, now=t0)
            ledger.start_session('image', account_id='default', gpu='T4', endpoint='ep-t4', started_at=t0)
            # After 0.25h on T4 (1.96 CU/h), ~0.49 CU used -> only 0.01 CU left < 0.15 CU estimated
            pf_over_budget = run_quickstart_preflight(
                {'recipe_id': 'fast-first-image'},
                installed_models=installed,
                workflows_store=ws,
                cu_ledger=ledger,
                now=t0 + 900.0,
            )
            self.assertFalse(pf_over_budget['budget_ok'])
            self.assertFalse(pf_over_budget['ready'])
            self.assertTrue(pf_over_budget['budget_warning'])

            # 4) Preflight by arbitrary workflow_id works too
            pf_wf = run_quickstart_preflight(
                {'workflow_id': 'moss-sft'},
                installed_models=[],
                workflows_store=ws,
                cu_ledger=CuLedger(root / 'cu_ledger_fresh.json'),
            )
            self.assertEqual(pf_wf['recipe_id'], 'hq-moss-image')
            self.assertEqual(len(pf_wf['missing_models']), 3)

            # 5) H3 preflight must require official INT8 video VAE (dully_seamless / fp16 do NOT satisfy it)
            h3_base_models = [
                {'id': 'h1', 'filename': 'minimax_h3_fl2va_pruned_int8_convrot.safetensors', 'kind': 'diffusion_models', 'drive_file_id': 'dh1', 'status': 'drive'},
                {'id': 'h2', 'filename': 'qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors', 'kind': 'text_encoders', 'drive_file_id': 'dh2', 'status': 'drive'},
                {'id': 'h3', 'filename': 'minimax_h3_audio_vae_fp32.safetensors', 'kind': 'vae', 'drive_file_id': 'dh3', 'status': 'drive'},
                {'id': 'h4', 'filename': 'minimax_h3_fl2v_turbo_8step_v1.2_768p_comfyui_bf16.safetensors', 'kind': 'loras', 'drive_file_id': 'dh4', 'status': 'drive'},
            ]
            for alt_vae in (
                'minimax_h3_video_vae_dully_seamless_v1_int8convrot.safetensors',
                'minimax_h3_video_vae_fp16.safetensors',
            ):
                pf_alt = run_quickstart_preflight(
                    {'recipe_id': 'h3-turbo-video'},
                    installed_models=[*h3_base_models, {'id': 'hv-alt', 'filename': alt_vae, 'kind': 'vae', 'drive_file_id': 'dhv', 'status': 'drive'}],
                    workflows_store=ws,
                    cu_ledger=CuLedger(root / 'cu_ledger_h3.json'),
                )
                self.assertFalse(pf_alt['models_ready'])
                self.assertFalse(pf_alt['ready'])
                self.assertEqual([m['filename'] for m in pf_alt['missing_models']], ['minimax_h3_video_vae_int8_convrot.safetensors'])

            pf_official = run_quickstart_preflight(
                {'recipe_id': 'h3-turbo-video'},
                installed_models=[*h3_base_models, {'id': 'hv-ok', 'filename': 'minimax_h3_video_vae_int8_convrot.safetensors', 'kind': 'vae', 'drive_file_id': 'dhv2', 'status': 'drive'}],
                workflows_store=ws,
                cu_ledger=CuLedger(root / 'cu_ledger_h3_ok.json'),
            )
            self.assertTrue(pf_official['models_ready'])
            self.assertTrue(pf_official['ready'])
            self.assertEqual(pf_official['missing_models'], [])

    async def test_quickstart_http_endpoints_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = Database(root / 'studio.sqlite3')
            ws = WorkflowStore(root)
            ws.sync_bundled(ROOT / 'workflows')
            ledger = CuLedger(root / 'cu_ledger.json')
            now = time.time()

            class FakeOAuthAdapter:
                active_account_id = 'default'
                path = root / 'fake_oauth.json'

            class FakeOAuthManager:
                def colab_accounts(self):
                    return [{'id': 'default', 'label': '主账号', 'configured': True, 'account_email': 'colab@example.com'}]

                def status(self, purpose):
                    return {'configured': True, 'account_email': 'drive@example.com'}

                def _adapter(self, purpose):
                    return SimpleNamespace(oauth=FakeOAuthAdapter())

                def _oauth(self, purpose, account_id=None):
                    return FakeOAuthAdapter()

                def _read_record(self, purpose, account_id=None):
                    return {'updated_at': now - 5.5 * 86400}

            with patch.object(main, 'db', db), \
                 patch.object(main, 'workflows', ws), \
                 patch.object(main, 'cu_ledger', ledger), \
                 patch.object(main, 'runtime', None), \
                 patch.object(main, 'llm_runtime', None), \
                 patch.object(main, '_oauth_manager', lambda: FakeOAuthManager()), \
                 patch.object(main.auth, 'check', lambda req: 'session'):
                transport = httpx.ASGITransport(app=main.app)
                async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
                    r_status = await client.get('/api/quickstart/status')
                    self.assertEqual(r_status.status_code, 200)
                    st = r_status.json()
                    self.assertTrue(st['oauth']['ready'])
                    self.assertEqual(st['oauth']['colab_account_count'], 1)
                    self.assertEqual(st['oauth_expiry_warning']['level'], 'warning')
                    self.assertFalse(st['has_generated_before'])
                    self.assertTrue(st['should_expand_default'])

                    # Adding a gallery item flips has_generated_before -> True
                    db.save('gallery', {'id': 'img-1', 'filename': 'first.png'})
                    r_status2 = await client.get('/api/quickstart/status')
                    self.assertTrue(r_status2.json()['has_generated_before'])
                    self.assertFalse(r_status2.json()['should_expand_default'])

                    r_recipes = await client.get('/api/quickstart/recipes')
                    self.assertEqual(r_recipes.status_code, 200)
                    self.assertEqual(len(r_recipes.json()['recipes']), 4)

                    r_pf = await client.post('/api/quickstart/preflight', json={'recipe_id': 'hq-moss-image'})
                    self.assertEqual(r_pf.status_code, 200)
                    self.assertEqual(r_pf.json()['workflow_id'], 'moss-sft')
                    self.assertEqual(len(r_pf.json()['missing_models']), 3)

                    r_pf_404 = await client.post('/api/quickstart/preflight', json={'recipe_id': 'nonexistent'})
                    self.assertEqual(r_pf_404.status_code, 404)


if __name__ == '__main__':
    unittest.main()
