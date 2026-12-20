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
    build_remote_stop_and_release_script,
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
        # L-2: L40 / L40S / T40 must never be misclassified as L4 or T4
        for bad_gpu in ('NVIDIA L40', 'NVIDIA L40S', 'L40S', 'NVIDIA T40', 'Unknown SuperGPU 9000'):
            with self.assertRaises(AdapterError, msg=f'Expected rejection for {bad_gpu}'):
                normalize_lease_gpu(bad_gpu, 'G4')
        # L-10: ISO string proxy_expires_at is parsed cleanly via parse_expires_at
        lease_iso = GpuLease.from_handle(
            {
                'endpoint': 'ep-iso',
                'proxy_url': 'https://proxy.example.com',
                'proxy_token': 'tok-1',
                'proxy_expires_at': '2030-01-01T00:00:00Z',
                'actual_gpu': 'NVIDIA L4',
            },
            owner_scope='image',
            account_id='default',
        )
        self.assertGreater(lease_iso.proxy_expires_at, 1_800_000_000.0)

    def test_parse_release_verification_strict(self):
        ok = parse_release_verification({
            'stdout': 'noise\nGPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": "0, 24576"}\n',
            'executionError': None,
        })
        self.assertTrue(ok['ok'])
        # CPU mode allows empty memory string
        ok_cpu = parse_release_verification(
            {'stdout': 'GPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": ""}\n', 'executionError': None},
            expect_gpu=False,
        )
        self.assertTrue(ok_cpu['ok'])
        with self.assertRaises(AdapterError):
            parse_release_verification({'stdout': '', 'executionError': {'name': 'RuntimeError', 'value': 'PID mismatch'}})
        with self.assertRaises(AdapterError):
            parse_release_verification({'stdout': 'GPU_LEASE_RELEASE:{"ok": false, "reason": "residual pid 42"}\n', 'executionError': None})
        with self.assertRaises(AdapterError):
            parse_release_verification({'stdout': 'no marker here', 'executionError': None})
        # M-3: Fail-closed when memory.used exceeds 512 MiB or is [Not Supported] / N/A / missing in GPU mode
        with self.assertRaises(AdapterError) as ctx_vram:
            parse_release_verification({
                'stdout': 'GPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": "2048, 24576"}\n',
                'executionError': None,
            })
        self.assertIn('2048', str(ctx_vram.exception))
        for bad_mem in ('', '[Not Supported], [Not Supported]', 'N/A, 24576', 'garbage'):
            with self.assertRaises(AdapterError, msg=f'Expected rejection for memory={bad_mem!r}'):
                parse_release_verification({
                    'stdout': f'GPU_LEASE_RELEASE:{json.dumps({"ok": True, "residual_pids": [], "memory": bad_mem})}\n',
                    'executionError': None,
                })
        # Remote script must check compute-apps empty output strictly and avoid naive substring scan
        script = build_remote_stop_and_release_script('llm', expect_gpu=True)
        self.assertIn("_raw_out == ''", script)
        self.assertIn('_ds_matches_workload', script)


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

    async def test_inflight_status_poll_does_not_corrupt_detached_source(self):
        """H-1: In-flight status() poll on Drawing or LLM must not raise KeyError or mutate detached handle."""
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, _, _ = _make_runtimes(Path(tmp))
            _seed_ready_image(img_rt, ledger, endpoint='ep-img-race', gpu='L4', actual_gpu='NVIDIA L4')
            _seed_ready_llm(llm_rt, ledger, endpoint='ep-llm-race', gpu='L4', actual_gpu='NVIDIA L4')

            for rt, ep in ((img_rt, 'ep-img-race'), (llm_rt, 'ep-llm-race')):
                # Case 1: detached while awaiting _assignments()
                rt._status_checked = 0.0
                in_assign = asyncio.Event()
                resume_assign = asyncio.Event()

                async def _slow_assignments(*args, _in=in_assign, _res=resume_assign, **kwargs):
                    _in.set()
                    await _res.wait()
                    return []

                rt._assignments = _slow_assignments
                poll_task = asyncio.create_task(rt.status())
                await in_assign.wait()
                # Simulate switch detaching source handle while _assignments() is in flight
                rt.handle = {'state': 'off', 'stop_trigger': 'switch'}
                resume_assign.set()
                res = await poll_task
                self.assertEqual(res['state'], 'off')
                self.assertEqual(rt.handle['state'], 'off')
                self.assertIsNone(rt.handle.get('endpoint'))

                # Case 2: detached while awaiting health-check execute()
                rt.handle = {
                    'state': 'ready',
                    'endpoint': ep,
                    'proxy_url': 'https://proxy.example.com',
                    'proxy_token': 'tok-ok',
                    'proxy_expires_at': time.time() + 3600,
                    'started_at': time.time() - 60,
                    'ready_at': time.time() - 30,
                }
                rt._status_checked = 0.0
                rt._health_checked = 0.0
                in_exec = asyncio.Event()
                resume_exec = asyncio.Event()

                async def _ok_assignments(*args, _ep=ep, **kwargs):
                    return [{
                        'endpoint': _ep,
                        'runtimeProxyInfo': {'url': 'https://proxy.example.com', 'token': 'tok-ok', 'tokenExpiresInSeconds': 3600},
                    }]

                async def _slow_health(*args, _in=in_exec, _res=resume_exec, **kwargs):
                    _in.set()
                    await _res.wait()
                    return {'stdout': 'DRAWING_HEALTH:{"ok":true}\nLLM_HEALTH:{"ok":true}\n', 'stderr': '', 'executionError': None}

                rt._assignments = _ok_assignments
                rt.execute = _slow_health
                poll_task2 = asyncio.create_task(rt.status())
                await in_exec.wait()
                rt.handle = {'state': 'off', 'stop_trigger': 'switch'}
                resume_exec.set()
                res2 = await poll_task2
                self.assertEqual(res2['state'], 'off')
                self.assertEqual(rt.handle['state'], 'off')
                self.assertIsNone(rt.handle.get('endpoint'))

    async def test_unknown_gpu_preserves_protected_endpoints_and_exposes_real_adapter_error(self):
        """H-2 & L-10: Unknown actual_gpu must keep sibling unassign protection and surface real AdapterError (HTTP 400)."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(tmp_path)
            _seed_ready_image(img_rt, ledger, endpoint='ep-weird-gpu', gpu='G4', actual_gpu='NVIDIA Unknown X999')

            # Sibling endpoint protection and exclusivity must NOT swallow or lose 'ep-weird-gpu'
            self.assertEqual(manager.owner_of('ep-weird-gpu'), 'image')
            self.assertEqual(manager.protected_endpoints_for('llm'), ['ep-weird-gpu'])
            with self.assertRaises(LeaseConflictError):
                manager.assert_exclusive('ep-weird-gpu', allow_scope='llm')

            # Switch must expose real AdapterError rather than generic '没有可移交的有效算力租约'
            with self.assertRaises(AdapterError) as ctx:
                await manager.switch('image', 'llm')
            self.assertIn('无法识别实测 GPU 型号', str(ctx.exception))

            # HTTP route maps unknown/incompatible GPU AdapterError to HTTP 400 (not 503)
            db = Database(tmp_path / 'studio.sqlite3')
            db.save('settings', {'id': 'main', 'password_hash': password_hash('pw-h2'), 'mode': 'temporary'})
            auth_obj = Auth(db)
            token_val = 'h2-session'
            auth_obj.sessions[digest(token_val)] = time.time() + 3600
            with patch.object(main, 'db', db), \
                 patch.object(main, 'auth', auth_obj), \
                 patch.object(main, 'runtime', img_rt), \
                 patch.object(main, 'llm_runtime', llm_rt), \
                 patch.object(main, 'gpu_lease_manager', manager):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=main.app),
                    base_url='http://test',
                    cookies={'drawing_session': token_val},
                ) as client:
                    resp = await client.post('/api/gpu/switch', json={'target': 'llm'})
                    self.assertEqual(resp.status_code, 400, resp.text)
                    self.assertIn('无法识别实测 GPU 型号', resp.json()['detail'])

    async def test_start_route_toctou_blocked_when_switch_begins_during_body_read(self):
        """M-1: Even if a switch starts while start_runtime/start_llm_runtime awaits body read, reserve_start is blocked with 409."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = Database(tmp_path / 'studio.sqlite3')
            db.save('settings', {'id': 'main', 'password_hash': password_hash('pw-m1'), 'mode': 'temporary'})
            auth_obj = Auth(db)
            token_val = 'm1-session'
            auth_obj.sessions[digest(token_val)] = time.time() + 3600
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(tmp_path)

            class _FlappingManager(GpuLeaseManager):
                def __init__(self, workloads):
                    super().__init__(workloads)
                    self.checks = 0

                def ensure_not_switching(self, action='生命周期操作'):
                    self.checks += 1
                    # First check before awaiting body succeeds; second check right before reserve_start catches switch!
                    if self.checks % 2 == 0:
                        raise LeaseConflictError(f'切换已开始，拒绝{action}')

            flapping = _FlappingManager({'image': ImageWorkload(img_rt), 'llm': LlmWorkload(llm_rt)})
            with patch.object(main, 'db', db), \
                 patch.object(main, 'auth', auth_obj), \
                 patch.object(main, 'runtime', img_rt), \
                 patch.object(main, 'llm_runtime', llm_rt), \
                 patch.object(main, 'gpu_lease_manager', flapping):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=main.app),
                    base_url='http://test',
                    cookies={'drawing_session': token_val},
                ) as client:
                    r_img = await client.post('/api/runtime/start', json={'gpu': 'L4'})
                    self.assertEqual(r_img.status_code, 409, r_img.text)
                    self.assertEqual(img_rt.handle['state'], 'off')

                    r_llm = await client.post('/api/llm/runtime/start', json={'gpu': 'L4'})
                    self.assertEqual(r_llm.status_code, 409, r_llm.text)
                    self.assertEqual(llm_rt.handle['state'], 'off')

    async def test_post_commit_cancelled_error_still_spawns_target_bootstrap(self):
        """M-2: CancelledError during post-commit hooks/emits must NOT skip spawn_fn(boot_coro)."""
        with tempfile.TemporaryDirectory() as tmp:
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            _seed_ready_image(img_rt, ledger, endpoint='ep-m2', gpu='L4', actual_gpu='NVIDIA L4')

            async def _ok_exec(code, **kwargs):
                return {'stdout': 'GPU_LEASE_RELEASE:{"ok": true, "residual_pids": [], "memory": "0, 23034"}\n', 'stderr': '', 'executionError': None}

            async def _ok_quota(force=False):
                return {'balance': 60.0, 'consumption_rate': 4.8, 'account_id': 'default'}

            async def _llm_exec(code, **kwargs):
                return {'stdout': 'LLM_READY:{"engine":"llama_cpp","gpu":"NVIDIA L4","models":["qwen3.8-27b-uncensored"],"memory":"16000, 23034"}\n', 'stderr': '', 'executionError': None}

            img_rt.execute = _ok_exec
            img_rt.quota = _ok_quota
            llm_rt.execute = _llm_exec
            llm_rt.quota = _ok_quota

            async def _cancelling_commit(lease, src, dst):
                raise asyncio.CancelledError('client disconnected after commit')

            spawned: list[asyncio.Task] = []
            res = await manager.switch(
                'image',
                'llm',
                on_committed=_cancelling_commit,
                spawn_fn=lambda c: spawned.append(asyncio.create_task(c)),
            )
            self.assertEqual(len(spawned), 1)
            self.assertEqual(res['endpoint'], 'ep-m2')
            await asyncio.gather(*spawned)
            self.assertEqual(llm_rt.handle['state'], 'ready')
            self.assertEqual(llm_rt.handle['endpoint'], 'ep-m2')

    async def test_open_stream_increments_active_requests_early_and_resets_on_early_error(self):
        """M-4: open_stream counts _active_requests before _connection() and decrements cleanly on early failure."""
        with tempfile.TemporaryDirectory() as tmp:
            _, llm_rt, ledger, manager, _ = _make_runtimes(Path(tmp))
            _seed_ready_llm(llm_rt, ledger, endpoint='ep-m4', gpu='L4', actual_gpu='NVIDIA L4')

            in_conn = asyncio.Event()
            release_conn = asyncio.Event()

            async def _slow_conn():
                in_conn.set()
                await release_conn.wait()
                raise AdapterError('simulated connection error')

            llm_rt._connection = _slow_conn
            task = asyncio.create_task(llm_rt.open_stream('POST', '/v1/chat/completions', payload={'stream': True}))
            await in_conn.wait()

            # While awaiting _connection(), _active_requests is already 1 and blocks switch!
            self.assertEqual(llm_rt._active_requests, 1)
            ok_rel, reason = manager.get_workload('llm').check_can_release()
            self.assertFalse(ok_rel)
            self.assertIn('推理请求', reason)

            release_conn.set()
            with self.assertRaises(AdapterError):
                await task
            # Counter must cleanly return to 0 with no leak
            self.assertEqual(llm_rt._active_requests, 0)

    async def test_active_colab_model_download_blocks_switch_with_409(self):
        """M-5: Active Colab model_downloader jobs block GPU switch with 409, while server-mode jobs do not."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = Database(tmp_path / 'studio.sqlite3')
            db.save('settings', {'id': 'main', 'password_hash': password_hash('pw-m5'), 'mode': 'temporary'})
            auth_obj = Auth(db)
            token_val = 'm5-session'
            auth_obj.sessions[digest(token_val)] = time.time() + 3600
            img_rt, llm_rt, ledger, manager, _ = _make_runtimes(tmp_path)
            _seed_ready_image(img_rt, ledger, endpoint='ep-m5', gpu='L4', actual_gpu='NVIDIA L4')

            class _FakeDownloader:
                def __init__(self, jobs):
                    self._jobs = jobs

                def list_jobs(self):
                    return list(self._jobs)

            dl_draw = _FakeDownloader([{'id': 'j1', 'status': 'downloading', 'mode': 'colab', 'colab_scope': 'draw'}])
            with patch.object(main, 'db', db), \
                 patch.object(main, 'auth', auth_obj), \
                 patch.object(main, 'runtime', img_rt), \
                 patch.object(main, 'llm_runtime', llm_rt), \
                 patch.object(main, 'model_downloader', dl_draw), \
                 patch.object(main, 'gpu_lease_manager', manager):
                main.sync_locks.clear()
                main.sync_tasks.clear()
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=main.app),
                    base_url='http://test',
                    cookies={'drawing_session': token_val},
                ) as client:
                    r1 = await client.post('/api/gpu/switch', json={'target': 'llm'})
                    self.assertEqual(r1.status_code, 409, r1.text)
                    self.assertIn('Colab 模型下载', r1.json()['detail'])

            # LLM-scoped Colab download blocks LLM -> Drawing switch
            img_rt.handle = {'state': 'off'}
            _seed_ready_llm(llm_rt, ledger, endpoint='ep-m5-llm', gpu='L4', actual_gpu='NVIDIA L4')
            dl_llm = _FakeDownloader([{'id': 'j2', 'status': 'uploading', 'mode': 'colab', 'colab_scope': 'llm'}])
            with patch.object(main, 'db', db), \
                 patch.object(main, 'auth', auth_obj), \
                 patch.object(main, 'runtime', img_rt), \
                 patch.object(main, 'llm_runtime', llm_rt), \
                 patch.object(main, 'model_downloader', dl_llm), \
                 patch.object(main, 'gpu_lease_manager', manager):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=main.app),
                    base_url='http://test',
                    cookies={'drawing_session': token_val},
                ) as client:
                    r2 = await client.post('/api/gpu/switch', json={'target': 'image'})
                    self.assertEqual(r2.status_code, 409, r2.text)
                    self.assertIn('Colab 模型直传下载', r2.json()['detail'])

            # Server-mode download does NOT count as active GPU work
            dl_server = _FakeDownloader([{'id': 'j3', 'status': 'downloading', 'mode': 'server', 'colab_scope': ''}])
            with patch.object(main, 'db', db), patch.object(main, 'model_downloader', dl_server):
                main.sync_locks.clear()
                main.sync_tasks.clear()
                self.assertFalse(main._has_active_gpu_work())
                self.assertFalse(main._has_active_colab_downloads(scope='llm'))


if __name__ == '__main__':
    unittest.main()
