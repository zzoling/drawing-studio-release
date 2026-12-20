"""Offline unit tests for unified GpuLease, GpuWorkload plugins, GpuLeaseManager, and same-GPU switching."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

if 'DRAWING_DATA' not in os.environ:
    os.environ['DRAWING_DATA'] = tempfile.mkdtemp(prefix='drawing-test-lease-')

from backend import main
from backend.auth import Auth, digest, password_hash
from backend.cu_accounting import CuLedger
from backend.database import Database
from backend.gpu_lease import (
    GpuLease,
    GpuLeaseManager,
    ImageWorkload,
    LeaseConflictError,
    LlmWorkload,
    normalize_lease_gpu,
    parse_release_verification,
)
from backend.llm_runtime import LlmRuntime
from backend.runtime import AdapterError, Runtime


def _write_colab_cred(cred_dir: Path, name: str = 'colab.json') -> Path:
    cred_dir.mkdir(parents=True, exist_ok=True)
    target = cred_dir / name
    target.write_text(json.dumps({
        'client_id': 'cid-test',
        'client_secret': 'sec-test',
        'refresh_token': '1//ref-test',
        'access_token': 'ya29.tok-test',
        'expires_at': 9999999999,
    }), encoding='utf-8')
    return target


def _make_runtimes(tmp_dir: Path, *, emit_fn=None):
    cred_path = _write_colab_cred(tmp_dir / 'private')
    settings_dict = {
        'mode': 'temporary',
        'idle_minutes': 60,
        'colab_credentials_file': str(cred_path),
        'active_colab_account': 'default',
        'comfy_workers': 1,
    }
    ledger = CuLedger(tmp_dir / 'cu_ledger.json')
    events: list[tuple[str, dict]] = []

    def _default_emit(ev, payload=None):
        events.append((ev, payload))

    efn = emit_fn or _default_emit
    img_rt = Runtime(
        lambda: settings_dict,
        efn,
        cu_ledger=ledger,
        scope='image',
    )
    img_rt.path = tmp_dir / 'runtime.json'
    img_rt.handle = {'state': 'off'}

    llm_rt = LlmRuntime(
        lambda: settings_dict,
        efn,
        cu_ledger=ledger,
        scope='llm',
        data_dir=tmp_dir,
    )
    llm_rt.handle = {'state': 'off'}

    manager = GpuLeaseManager({
        'image': ImageWorkload(img_rt),
        'llm': LlmWorkload(llm_rt),
    })
    img_rt.protected_endpoints = lambda: manager.protected_endpoints_for('image')
    llm_rt.protected_endpoints = lambda: manager.protected_endpoints_for('llm')
    return img_rt, llm_rt, ledger, manager, events


def _seed_ready_image(img_rt: Runtime, ledger: CuLedger, *, endpoint='ep-img-1', gpu='G4', actual_gpu='NVIDIA RTX PRO 6000 Blackwell', start_balance=100.0):
    now = time.time() - 600
    img_rt.handle = {
        'state': 'ready',
        'gpu': gpu,
        'actual_gpu': actual_gpu,
        'mode': 'temporary',
        'colab_account': 'default',
        'endpoint': endpoint,
        'proxy_url': 'https://proxy.example.com',
        'proxy_token': 'tok-old',
        'proxy_expires_at': time.time() + 300,
        'kernel_id': 'kernel-old',
        'started_at': now,
        'ready_at': now + 60,
        'last_activity': now + 60,
        'session_start_balance': start_balance,
        'logs': [],
    }
    img_rt._save()
    ledger.start_session('image', account_id='default', gpu=gpu, endpoint=endpoint, started_at=now, start_balance=start_balance)


def _seed_ready_llm(llm_rt: LlmRuntime, ledger: CuLedger, *, endpoint='ep-llm-1', gpu='L4', actual_gpu='NVIDIA L4', start_balance=80.0):
    now = time.time() - 600
    llm_rt.handle = {
        'state': 'ready',
        'gpu': gpu,
        'actual_gpu': actual_gpu,
        'mode': 'temporary',
        'engine': 'llama_cpp',
        'colab_account': 'default',
        'endpoint': endpoint,
        'proxy_url': 'https://proxy-llm.example.com',
        'proxy_token': 'tok-llm-old',
        'proxy_expires_at': time.time() + 300,
        'kernel_id': 'kernel-llm-old',
        'model_alias': 'qwen3.8-27b-uncensored',
        'started_at': now,
        'ready_at': now + 60,
        'last_activity': now + 60,
        'session_start_balance': start_balance,
        'logs': [],
    }
    llm_rt._control_kernel_id = 'kernel-llm-old'
    llm_rt._save()
    ledger.start_session('llm', account_id='default', gpu=gpu, model='qwen3.8-27b-uncensored', endpoint=endpoint, started_at=now, start_balance=start_balance)


class GpuLeaseUnitTests(unittest.TestCase):
    def test_normalize_lease_gpu_canonical_and_unknown(self):
        self.assertEqual(normalize_lease_gpu('NVIDIA L4'), 'L4')
        self.assertEqual(normalize_lease_gpu('NVIDIA A100-SXM4-80GB'), 'A100_80GB')
        self.assertEqual(normalize_lease_gpu('NVIDIA A100-SXM4-40GB'), 'A100')
        self.assertEqual(normalize_lease_gpu('NVIDIA RTX PRO 6000 Blackwell Server Edition'), 'G4')
        self.assertEqual(normalize_lease_gpu('NVIDIA H100 80GB HBM3'), 'H100')
        self.assertEqual(normalize_lease_gpu('Tesla T4'), 'T4')
        self.assertEqual(normalize_lease_gpu('nvidia-smi: not found', 'CPU'), 'CPU')
        self.assertEqual(normalize_lease_gpu(None, 'L4'), 'L4')
        with self.assertRaises(AdapterError):
            normalize_lease_gpu('Unknown SuperGPU 9000', 'G4')

    def test_parse_release_verification_strict(self):
        ok = parse_release_verification({
            'stdout': 'noise\nGPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": "0, 24576"}\n',
            'executionError': None,
        })
        self.assertTrue(ok['ok'])
        with self.assertRaises(AdapterError):
            parse_release_verification({'stdout': '', 'executionError': {'name': 'RuntimeError', 'value': 'PID mismatch'}})
        with self.assertRaises(AdapterError):
            parse_release_verification({'stdout': 'GPU_LEASE_RELEASE:{"ok": false, "reason": "residual pid 42"}\n', 'executionError': None})
        with self.assertRaises(AdapterError):
            parse_release_verification({'stdout': 'no marker here', 'executionError': None})


class GpuLeaseAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_lease_exclusivity_prevents_double_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            _seed_ready_image(img_rt, ledger, endpoint='ep-shared', gpu='L4', actual_gpu='NVIDIA L4')

            self.assertEqual(manager.owner_of('ep-shared'), 'image')
            self.assertEqual(manager.protected_endpoints_for('llm'), ['ep-shared'])
            self.assertEqual(manager.protected_endpoints_for('image'), [])

            with self.assertRaises(LeaseConflictError):
                manager.assert_exclusive('ep-shared', allow_scope='llm')

            # Target already busy -> switch rejected with LeaseConflictError
            _seed_ready_llm(llm_rt, ledger, endpoint='ep-other', gpu='T4', actual_gpu='Tesla T4')
            with self.assertRaises(LeaseConflictError):
                await manager.switch('image', 'llm')

    async def test_drawing_to_llm_switch_no_unassign_preserves_config_refreshes_token_and_splits_cu(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(tmp_path)
            llm_rt.update_config({
                'preset_id': 'huihui-qwen3.8-27b-ud-q4-k-xl',
                'gpu': 'L4',
                'engine': 'llama_cpp',
            })
            _seed_ready_image(img_rt, ledger, endpoint='ep-g4', gpu='G4', actual_gpu='NVIDIA RTX PRO 6000 Blackwell', start_balance=100.0)

            tun_calls: list[tuple[str, str]] = []

            async def _forbid_unassign(method, path, *args, **kwargs):
                tun_calls.append((method, path))
                if 'unassign' in path:
                    raise AssertionError('MUST NEVER call /tun/m/unassign during same-GPU switch!')
                if path == '/tun/m/assignments':
                    return [{
                        'endpoint': 'ep-g4',
                        'runtimeProxyInfo': {
                            'url': 'https://proxy.example.com',
                            'token': 'tok-refreshed-during-stop',
                            'tokenExpiresInSeconds': 3600,
                        },
                    }]
                return {}

            img_rt._tun = _forbid_unassign
            llm_rt._tun = _forbid_unassign

            # During stop execute(), simulate proxy token & kernel refresh on source runtime
            async def _img_execute(code, **kwargs):
                self.assertIn('_ds_release_workload()', code)
                img_rt._save(
                    proxy_token='tok-refreshed-during-stop',
                    proxy_expires_at=time.time() + 3600,
                    kernel_id='kernel-refreshed-42',
                )
                return {
                    'stdout': 'GPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": "2, 97887"}\n',
                    'stderr': '',
                    'executionError': None,
                }

            async def _img_quota(force=False):
                # Balance dropped 2.5 CU during Drawing session (100.0 -> 97.5)
                ledger.record_sample(
                    'default',
                    balance=97.5,
                    consumption_rate=12.0,
                    assignments_count=1,
                    active_runtimes=[{'scope': 'image', 'account_id': 'default', 'gpu': 'G4', 'endpoint': 'ep-g4', 'active': True}],
                )
                img_rt._quota = {'balance': 97.5, 'consumption_rate': 12.0, 'account_id': 'default'}
                return dict(img_rt._quota)

            async def _llm_execute(code, **kwargs):
                self.assertIn('bootstrap_llm(', code)
                return {
                    'stdout': 'LLM_STAGE:starting\nLLM_READY:{"engine":"llama_cpp","gpu":"NVIDIA RTX PRO 6000 Blackwell","models":["qwen3.8-27b-uncensored"],"memory":"18000, 97887"}\n',
                    'stderr': '',
                    'executionError': None,
                }

            async def _llm_quota(force=False):
                llm_rt._quota = {'balance': 97.5, 'consumption_rate': 12.0, 'account_id': 'default'}
                return dict(llm_rt._quota)

            img_rt.execute = _img_execute
            img_rt.quota = _img_quota
            llm_rt.execute = _llm_execute
            llm_rt.quota = _llm_quota

            spawned: list[asyncio.Task] = []
            res = await manager.switch('image', 'llm', spawn_fn=lambda c: spawned.append(asyncio.create_task(c)))
            self.assertEqual(res['switched_from'], 'image')
            self.assertEqual(res['switched_to'], 'llm')
            self.assertEqual(res['endpoint'], 'ep-g4')

            # Wait for background bootstrap to complete
            await asyncio.gather(*spawned)

            # 1) Never called unassign
            self.assertFalse(any('unassign' in p for _, p in tun_calls))
            # 2) Source is cleanly off; target owns ep-g4 with refreshed token/kernel
            self.assertEqual(img_rt.handle['state'], 'off')
            self.assertIsNone(img_rt.handle.get('endpoint'))
            self.assertEqual(llm_rt.handle['state'], 'ready')
            self.assertEqual(llm_rt.handle['endpoint'], 'ep-g4')
            self.assertEqual(llm_rt.handle['gpu'], 'G4')
            self.assertEqual(llm_rt.handle['proxy_token'], 'tok-refreshed-during-stop')
            self.assertEqual(llm_rt.handle['kernel_id'], 'kernel-refreshed-42')
            self.assertEqual(llm_rt.handle['session_start_balance'], 97.5)

            # 3) Persisted llm_config.json kept user's preferred GPU 'L4' (not overwritten by 'G4')
            persisted_cfg = json.loads((tmp_path / 'llm_config.json').read_text(encoding='utf-8'))
            self.assertEqual(persisted_cfg['gpu'], 'L4')
            self.assertEqual(llm_rt.get_config()['gpu'], 'L4')
            self.assertEqual(llm_rt._active_config()['gpu'], 'G4')

            # 3b) restart_server() keeps using session-scoped adopted config without overwriting llm_config.json
            restart_seen = []

            async def _llm_restart_exec(code, **kwargs):
                restart_seen.append(code)
                if 'LLM_HEALTH:' in code:
                    return {
                        'stdout': 'LLM_HEALTH:{"ok":true,"models":["qwen3.8-27b-uncensored"],"memory":"18000, 97887"}\n',
                        'stderr': '',
                        'executionError': None,
                    }
                return {
                    'stdout': 'LLM_READY:{"engine":"llama_cpp","gpu":"NVIDIA RTX PRO 6000 Blackwell","models":["qwen3.8-27b-uncensored"],"memory":"18000, 97887"}\n',
                    'stderr': '',
                    'executionError': None,
                }

            llm_rt.execute = _llm_restart_exec
            await llm_rt.restart_server()
            self.assertEqual(llm_rt.handle['state'], 'ready')
            self.assertTrue(any('restart_llm(' in c for c in restart_seen))
            self.assertEqual(json.loads((tmp_path / 'llm_config.json').read_text(encoding='utf-8'))['gpu'], 'L4')
            self.assertEqual(llm_rt._active_config()['gpu'], 'G4')

            # 4) CU accounting: subsequent balance drop (97.5 -> 95.0) billed ONLY to LLM, no double billing
            now_later = time.time() + 600
            ledger.record_sample(
                'default',
                balance=95.0,
                consumption_rate=12.0,
                assignments_count=1,
                active_runtimes=[{'scope': 'llm', 'account_id': 'default', 'gpu': 'G4', 'endpoint': 'ep-g4', 'active': True}],
                now=now_later,
            )
            img_cu = ledger.scope_metrics('image', now=now_later)
            llm_cu = ledger.scope_metrics('llm', now=now_later)
            self.assertFalse(img_cu['active'])
            self.assertTrue(llm_cu['active'])
            self.assertAlmostEqual(img_cu['total_cu_used'], 2.5, delta=0.15)
            self.assertAlmostEqual(llm_cu['session_cu_actual'], 2.5, delta=0.05)

    async def test_llm_to_drawing_switch_no_unassign(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            _seed_ready_llm(llm_rt, ledger, endpoint='ep-l4', gpu='L4', actual_gpu='NVIDIA L4', start_balance=50.0)

            async def _forbid_unassign(method, path, *args, **kwargs):
                if 'unassign' in path:
                    raise AssertionError('MUST NEVER call /tun/m/unassign during LLM -> Drawing switch!')
                return {}

            img_rt._tun = _forbid_unassign
            llm_rt._tun = _forbid_unassign

            async def _llm_execute(code, **kwargs):
                self.assertIn('_ds_release_workload()', code)
                llm_rt._save(proxy_token='tok-llm-fresh', kernel_id='kernel-llm-fresh')
                return {
                    'stdout': 'GPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": "0, 23034"}\n',
                    'stderr': '',
                    'executionError': None,
                }

            async def _llm_quota(force=False):
                return {'balance': 48.0, 'consumption_rate': 4.8, 'account_id': 'default'}

            img_exec_calls = []

            async def _img_execute(code, **kwargs):
                img_exec_calls.append(code)
                if 'DRAWING_READY:' in code:
                    return {'stdout': 'DRAWING_READY:{"comfy": true, "gpu": "NVIDIA L4"}\n', 'stderr': '', 'executionError': None}
                return {'stdout': 'bootstrapped\n', 'stderr': '', 'executionError': None}

            async def _img_quota(force=False):
                return {'balance': 48.0, 'consumption_rate': 4.8, 'account_id': 'default'}

            llm_rt.execute = _llm_execute
            llm_rt.quota = _llm_quota
            img_rt.execute = _img_execute
            img_rt.quota = _img_quota

            spawned: list[asyncio.Task] = []
            res = await manager.switch('llm', 'image', options={'mode': 'persistent'}, spawn_fn=lambda c: spawned.append(asyncio.create_task(c)))
            self.assertEqual(res['switched_from'], 'llm')
            self.assertEqual(res['switched_to'], 'image')
            await asyncio.gather(*spawned)

            self.assertEqual(llm_rt.handle['state'], 'off')
            self.assertIsNone(llm_rt.handle.get('endpoint'))
            self.assertEqual(img_rt.handle['state'], 'ready')
            self.assertEqual(img_rt.handle['endpoint'], 'ep-l4')
            self.assertEqual(img_rt.handle['gpu'], 'L4')
            self.assertEqual(img_rt.handle['mode'], 'persistent')
            self.assertEqual(img_rt.handle['proxy_token'], 'tok-llm-fresh')
            self.assertEqual(img_rt.handle['kernel_id'], 'kernel-llm-fresh')
            self.assertGreaterEqual(len(img_exec_calls), 2)

    async def test_ninfer_gpu_arch_incompatibility_blocks_before_stopping_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            # Configure NInfer L4 (sm_89) on LLM side while Drawing holds an A100
            llm_rt.update_config({'preset_id': 'qwen4-35b-a3b-l4-ninfer'})
            _seed_ready_image(img_rt, ledger, endpoint='ep-a100', gpu='A100', actual_gpu='NVIDIA A100-SXM4-40GB')

            exec_called = False

            async def _should_not_run(*args, **kwargs):
                nonlocal exec_called
                exec_called = True
                return {'stdout': '', 'stderr': '', 'executionError': None}

            img_rt.execute = _should_not_run

            with self.assertRaises(AdapterError) as ctx:
                await manager.switch('image', 'llm')
            self.assertIn('L4', str(ctx.exception))
            self.assertFalse(exec_called)
            # Source stays completely untouched & ready!
            self.assertEqual(img_rt.handle['state'], 'ready')
            self.assertEqual(img_rt.handle['endpoint'], 'ep-a100')
            self.assertIsNotNone(img_rt.handle['ready_at'])
            self.assertEqual(llm_rt.handle['state'], 'off')

    async def test_stop_error_and_residual_vram_abort_without_false_ready(self):
        # Case 1: remote _stop() raises execution error
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            _seed_ready_image(img_rt, ledger, endpoint='ep-1', gpu='L4', actual_gpu='NVIDIA L4')

            async def _fail_stop(code, **kwargs):
                return {'stdout': '', 'stderr': '', 'executionError': {'name': 'RuntimeError', 'value': 'PID mismatch'}}

            img_rt.execute = _fail_stop
            with self.assertRaises(AdapterError):
                await manager.switch('image', 'llm')

            self.assertEqual(img_rt.handle['state'], 'error')
            self.assertIsNone(img_rt.handle.get('ready_at'))
            self.assertEqual(img_rt.handle['endpoint'], 'ep-1')
            self.assertEqual(llm_rt.handle['state'], 'off')
            self.assertIsNone(llm_rt.handle.get('endpoint'))

        # Case 2: nvidia-smi reports residual GPU compute processes
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            _seed_ready_image(img_rt, ledger, endpoint='ep-2', gpu='L4', actual_gpu='NVIDIA L4')

            async def _residual_vram(code, **kwargs):
                return {
                    'stdout': 'GPU_LEASE_RELEASE:{"ok": false, "reason": "仍有残留 GPU 计算进程未释放显存: 1234, 8192", "residual_pids": ["1234, 8192"]}\n',
                    'stderr': '',
                    'executionError': None,
                }

            img_rt.execute = _residual_vram
            with self.assertRaises(AdapterError) as ctx:
                await manager.switch('image', 'llm')
            self.assertIn('显存释放校验失败', str(ctx.exception))
            self.assertEqual(img_rt.handle['state'], 'error')
            self.assertIsNone(img_rt.handle.get('ready_at'))
            self.assertEqual(img_rt.handle['endpoint'], 'ep-2')
            self.assertEqual(llm_rt.handle['state'], 'off')

    async def test_async_cancel_during_stop_and_quota_refresh_is_safe(self):
        # Case A: Cancelled during execute()
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            _seed_ready_image(img_rt, ledger, endpoint='ep-cancel-1', gpu='L4', actual_gpu='NVIDIA L4')
            started = asyncio.Event()

            async def _hang_exec(code, **kwargs):
                started.set()
                await asyncio.sleep(60)

            img_rt.execute = _hang_exec
            task = asyncio.create_task(manager.switch('image', 'llm'))
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

            self.assertEqual(img_rt.handle['state'], 'error')
            self.assertIsNone(img_rt.handle.get('ready_at'))
            self.assertEqual(img_rt.handle['endpoint'], 'ep-cancel-1')
            self.assertEqual(llm_rt.handle['state'], 'off')
            self.assertFalse(manager.is_switching)

        # Case B: Cancelled during quota(force=True) AFTER remote stop succeeded
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            _seed_ready_image(img_rt, ledger, endpoint='ep-cancel-2', gpu='L4', actual_gpu='NVIDIA L4')
            in_quota = asyncio.Event()

            async def _ok_exec(code, **kwargs):
                return {'stdout': 'GPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": "0, 23034"}\n', 'stderr': '', 'executionError': None}

            async def _hang_quota(force=False):
                in_quota.set()
                await asyncio.sleep(60)

            img_rt.execute = _ok_exec
            img_rt.quota = _hang_quota
            task = asyncio.create_task(manager.switch('image', 'llm'))
            await in_quota.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

            self.assertEqual(img_rt.handle['state'], 'error')
            self.assertIsNone(img_rt.handle.get('ready_at'))
            self.assertEqual(img_rt.handle['endpoint'], 'ep-cancel-2')
            self.assertEqual(llm_rt.handle['state'], 'off')
            self.assertFalse(manager.is_switching)

    async def test_reserve_adopt_failure_rolls_back_without_double_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            _seed_ready_image(img_rt, ledger, endpoint='ep-rb', gpu='L4', actual_gpu='NVIDIA L4', start_balance=90.0)

            async def _ok_exec(code, **kwargs):
                return {'stdout': 'GPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": "0, 23034"}\n', 'stderr': '', 'executionError': None}

            async def _ok_quota(force=False):
                return {'balance': 89.0, 'consumption_rate': 4.8, 'account_id': 'default'}

            img_rt.execute = _ok_exec
            img_rt.quota = _ok_quota

            # Make target reserve_adopt_sync fail midway (after mutating handle)
            target_wl = manager.get_workload('llm')
            orig_reserve = target_wl.reserve_adopt_sync

            def _boom_reserve(lease, prepared_options):
                orig_reserve(lease, prepared_options)
                raise RuntimeError('simulated disk write failure during adopt')

            target_wl.reserve_adopt_sync = _boom_reserve

            with self.assertRaises(RuntimeError):
                await manager.switch('image', 'llm')

            # Target must be completely rolled back (no endpoint, state off, no active CU session)
            self.assertEqual(llm_rt.handle['state'], 'off')
            self.assertIsNone(llm_rt.handle.get('endpoint'))
            self.assertIsNone(llm_rt._adopted_config)
            self.assertFalse(ledger.scope_metrics('llm')['active'])

            # Source must retain the endpoint & CU session in safe 'error' state (ready_at=None)
            self.assertEqual(img_rt.handle['state'], 'error')
            self.assertIsNone(img_rt.handle.get('ready_at'))
            self.assertEqual(img_rt.handle['endpoint'], 'ep-rb')
            self.assertTrue(ledger.scope_metrics('image')['active'])
            self.assertEqual(manager.owner_of('ep-rb'), 'image')

    async def test_post_commit_hook_and_emit_failures_do_not_drop_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            def _boom_emit(ev, payload=None):
                raise RuntimeError('SSE broken pipe')

            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp), emit_fn=_boom_emit)
            _seed_ready_image(img_rt, ledger, endpoint='ep-safe', gpu='L4', actual_gpu='NVIDIA L4')

            async def _ok_exec(code, **kwargs):
                return {'stdout': 'GPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": "0, 23034"}\n', 'stderr': '', 'executionError': None}

            async def _ok_quota(force=False):
                return {'balance': 50.0, 'consumption_rate': 4.8, 'account_id': 'default'}

            async def _llm_exec(code, **kwargs):
                return {'stdout': 'LLM_READY:{"engine":"llama_cpp","gpu":"NVIDIA L4","models":["qwen3.8-27b-uncensored"],"memory":"16000, 23034"}\n', 'stderr': '', 'executionError': None}

            img_rt.execute = _ok_exec
            img_rt.quota = _ok_quota
            llm_rt.execute = _llm_exec
            llm_rt.quota = _ok_quota

            def _boom_commit(lease, src, dst):
                raise RuntimeError('cache reset failed')

            spawned: list[asyncio.Task] = []
            res = await manager.switch(
                'image',
                'llm',
                on_committed=_boom_commit,
                spawn_fn=lambda c: spawned.append(asyncio.create_task(c)),
            )
            await asyncio.gather(*spawned)
            self.assertEqual(res['endpoint'], 'ep-safe')
            self.assertEqual(llm_rt.handle['state'], 'ready')
            self.assertEqual(llm_rt.handle['endpoint'], 'ep-safe')
            self.assertEqual(img_rt.handle['state'], 'off')

    async def test_http_api_concurrent_lifecycle_409_and_active_work_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = Database(tmp_path / 'studio.sqlite3')
            db.save('settings', {'id': 'main', 'password_hash': password_hash('pw-lease'), 'mode': 'temporary'})
            auth_obj = Auth(db)
            token_val = 'lease-test-session'
            auth_obj.sessions[digest(token_val)] = time.time() + 3600

            img_rt, llm_rt, ledger, _, _ = _make_runtimes(tmp_path)
            _seed_ready_image(img_rt, ledger, endpoint='ep-api', gpu='L4', actual_gpu='NVIDIA L4')

            entered_stop = asyncio.Event()
            allow_stop_finish = asyncio.Event()

            async def _slow_stop_exec(code, **kwargs):
                entered_stop.set()
                await allow_stop_finish.wait()
                return {'stdout': 'GPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": "0, 23034"}\n', 'stderr': '', 'executionError': None}

            async def _ok_quota(force=False):
                return {'balance': 70.0, 'consumption_rate': 4.8, 'account_id': 'default'}

            async def _llm_exec(code, **kwargs):
                return {'stdout': 'LLM_READY:{"engine":"llama_cpp","gpu":"NVIDIA L4","models":["qwen3.8-27b-uncensored"],"memory":"16000, 23034"}\n', 'stderr': '', 'executionError': None}

            img_rt.execute = _slow_stop_exec
            img_rt.quota = _ok_quota
            llm_rt.execute = _llm_exec
            llm_rt.quota = _ok_quota

            fresh_mgr = GpuLeaseManager({
                'image': ImageWorkload(lambda: main.runtime),
                'llm': LlmWorkload(lambda: main.llm_runtime),
            })
            spawned: list[asyncio.Task] = []

            with patch.object(main, 'db', db), \
                 patch.object(main, 'auth', auth_obj), \
                 patch.object(main, 'runtime', img_rt), \
                 patch.object(main, 'llm_runtime', llm_rt), \
                 patch.object(main, 'cu_ledger', ledger), \
                 patch.object(main, 'gpu_lease_manager', fresh_mgr), \
                 patch.object(main, 'spawn', lambda c: spawned.append(asyncio.create_task(c))):
                main.sync_locks.clear()
                main.sync_tasks.clear()
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=main.app),
                    base_url='http://test',
                    cookies={'drawing_session': token_val},
                ) as client:
                    # 1) Active drawing task blocks switch with 409
                    db.save('tasks', {'id': 't-busy', 'status': 'running'})
                    r_busy = await client.post('/api/gpu/switch', json={'target': 'llm'})
                    self.assertEqual(r_busy.status_code, 409)
                    db.delete('tasks', 't-busy')

                    # 2) Start switch via compat alias /api/llm/runtime/adopt-image, pause inside stop
                    switch_req = asyncio.create_task(client.post('/api/llm/runtime/adopt-image', json={}))
                    await entered_stop.wait()

                    # Every concurrent lifecycle endpoint must return 409 Conflict!
                    for method, url, body in (
                        ('POST', '/api/runtime/start', {'gpu': 'L4'}),
                        ('POST', '/api/runtime/stop', {}),
                        ('POST', '/api/runtime/reset', {}),
                        ('POST', '/api/runtime/recover', {}),
                        ('POST', '/api/runtime/restart', {}),
                        ('POST', '/api/llm/runtime/start', {}),
                        ('POST', '/api/llm/runtime/stop', {}),
                        ('POST', '/api/llm/runtime/reset', {}),
                        ('POST', '/api/llm/runtime/restart', {}),
                        ('POST', '/api/gpu/switch', {'target': 'llm'}),
                    ):
                        resp = await client.request(method, url, json=body)
                        self.assertEqual(resp.status_code, 409, f'Expected 409 for {method} {url}, got {resp.status_code}: {resp.text}')

                    allow_stop_finish.set()
                    r_ok = await switch_req
                    self.assertEqual(r_ok.status_code, 202, r_ok.text)
                    await asyncio.gather(*spawned)
                    self.assertEqual(llm_rt.handle['state'], 'ready')
                    self.assertEqual(llm_rt.handle['endpoint'], 'ep-api')

                    # 3) Active LLM inference request blocks LLM -> Drawing switch with 409
                    llm_rt._active_requests = 1
                    r_llm_busy = await client.post('/api/runtime/adopt-llm', json={})
                    self.assertEqual(r_llm_busy.status_code, 409)
                    llm_rt._active_requests = 0

                    # 4) Inspect unified lease summary endpoint
                    r_lease = await client.get('/api/gpu/lease')
                    self.assertEqual(r_lease.status_code, 200)
                    lease_data = r_lease.json()
                    self.assertIn('llm', lease_data['leases'])
                    self.assertNotIn('image', lease_data['leases'])
                    self.assertNotIn('proxy_token', lease_data['leases']['llm'])

    async def test_stale_bootstrap_adopted_does_not_pollute_state_after_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            lease = GpuLease(
                endpoint='ep-stale',
                proxy_url='https://proxy.example.com',
                proxy_token='tok',
                proxy_expires_at=time.time() + 3600,
                gpu='L4',
                actual_gpu='NVIDIA L4',
                normalized_gpu='L4',
                account_id='default',
                owner_scope='llm',
            )
            wl = manager.get_workload('llm')
            prepared = wl.validate_target_compatibility(lease)
            wl.reserve_adopt_sync(lease, prepared)

            async def _slow_exec(code, **kwargs):
                # Simulate target having been stopped/replaced before bootstrap completes
                llm_rt.handle = {'state': 'off'}
                return {'stdout': 'LLM_READY:{"engine":"llama_cpp","gpu":"NVIDIA L4","models":["m"]}\n', 'stderr': '', 'executionError': None}

            llm_rt.execute = _slow_exec
            await wl.bootstrap_adopted(lease, prepared)
            # Stale bootstrap must NOT overwrite 'off' back to 'ready'
            self.assertEqual(llm_rt.handle['state'], 'off')
            self.assertIsNone(llm_rt.handle.get('endpoint'))


if __name__ == '__main__':
    unittest.main()
