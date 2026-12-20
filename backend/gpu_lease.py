"""Unified Colab GPU lease abstraction, workload protocol, and safe same-GPU switcher."""
from __future__ import annotations

import asyncio
import copy
import inspect
import json
import logging
import re
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from typing import Any, Callable

from .runtime import AdapterError, HIGH_RAM_FIXED_GPUS, ROOT, parse_expires_at

log = logging.getLogger(__name__)

_RELEASE_MARKER = 'GPU_LEASE_RELEASE:'
DEFAULT_MAX_RESIDUAL_VRAM_MIB = 512


class LeaseConflictError(RuntimeError):
    """Raised when a lifecycle or switch operation conflicts with an active lease transition (HTTP 409)."""


@dataclass
class GpuLease:
    """Represents ownership of an allocated Colab runtime instance."""

    endpoint: str
    proxy_url: str
    proxy_token: str
    proxy_expires_at: float
    kernel_id: str | None = None
    gpu: str = ''
    actual_gpu: str | None = None
    normalized_gpu: str = ''
    high_ram: bool = False
    account_id: str = 'default'
    started_at: float | None = None
    handoff_balance: float | None = None
    owner_scope: str | None = None

    @property
    def is_cpu(self) -> bool:
        return (self.normalized_gpu or self.gpu or '').strip().upper() == 'CPU'

    def to_public_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop('proxy_token', None)
        return data

    @classmethod
    def from_handle(
        cls,
        handle: dict[str, Any],
        *,
        owner_scope: str,
        account_id: str,
        handoff_balance: float | None = None,
    ) -> 'GpuLease':
        endpoint = str((handle or {}).get('endpoint') or '').strip()
        if not endpoint:
            raise AdapterError('当前实例缺少有效 endpoint，无法建立算力租约')
        proxy_url = str((handle or {}).get('proxy_url') or '').strip()
        proxy_token = str((handle or {}).get('proxy_token') or '').strip()
        if not proxy_url or not proxy_token:
            raise AdapterError('当前实例缺少代理连接信息，无法切换算力租约')
        actual_gpu = handle.get('actual_gpu')
        declared_gpu = handle.get('gpu')
        norm_gpu = normalize_lease_gpu(actual_gpu, declared_gpu)
        return cls(
            endpoint=endpoint,
            proxy_url=proxy_url,
            proxy_token=proxy_token,
            proxy_expires_at=parse_expires_at(handle.get('proxy_expires_at'), default=0.0) or 0.0,
            kernel_id=handle.get('kernel_id'),
            gpu=str(declared_gpu or norm_gpu),
            actual_gpu=str(actual_gpu) if actual_gpu else None,
            normalized_gpu=norm_gpu,
            high_ram=bool(handle.get('high_ram')),
            account_id=str(account_id or handle.get('colab_account') or 'default'),
            started_at=handle.get('started_at'),
            handoff_balance=handoff_balance,
            owner_scope=owner_scope,
        )


def normalize_lease_gpu(actual_gpu: str | None, fallback_gpu: str | None = None) -> str:
    """Normalize measured nvidia-smi GPU name or declared Colab accelerator into a canonical tier."""
    fb = str(fallback_gpu or '').strip().upper()
    raw = str(actual_gpu or '').strip()

    def _classify(text: str) -> str | None:
        up = re.sub(r'\s+', ' ', text.strip().upper())
        if not up or up in {'NONE', 'N/A', 'NO DEVICES WERE FOUND'} or 'NVIDIA-SMI HAS FAILED' in up or 'NOT FOUND' in up:
            return None
        if up == 'CPU':
            return 'CPU'
        if up == 'G4' or 'BLACKWELL' in up or 'RTX PRO' in up or 'RTX 6000 PRO' in up or 'B200' in up or 'GB200' in up:
            return 'G4'
        if 'H100' in up:
            return 'H100'
        if 'A100_80GB' in up or ('A100' in up and '80GB' in up) or ('A100' in up and '80G' in up):
            return 'A100_80GB'
        if 'A100' in up:
            return 'A100'
        if re.search(r'(^|[\s\-_/])L4($|[\s\-_/])', up):
            return 'L4'
        if 'V100' in up:
            return 'V100'
        if re.search(r'(^|[\s\-_/])T4($|[\s\-_/])', up):
            return 'T4'
        return None

    if raw:
        detected = _classify(raw)
        if detected:
            return detected
        # If nvidia-smi failed on a CPU runtime, accept CPU fallback
        if fb == 'CPU' and ('NVIDIA-SMI' in raw.upper() or 'NOT FOUND' in raw.upper() or 'NO DEVICES' in raw.upper()):
            return 'CPU'
        raise AdapterError(f'无法识别实测 GPU 型号（{raw}），已中止同卡切换以防配置错配')

    if fb:
        detected_fb = _classify(fb)
        if detected_fb:
            return detected_fb
        raise AdapterError(f'无法识别声明的 GPU 型号（{fb}），已中止同卡切换')

    raise AdapterError('缺少有效 GPU 型号信息，无法执行同卡切换')


def build_remote_stop_and_release_script(
    scope: str,
    *,
    expect_gpu: bool,
    poll_seconds: float = 15.0,
) -> str:
    """Build remote Colab Python snippet that stops the workload with PID checks and verifies VRAM release."""
    if scope == 'image':
        bootstrap_code = (ROOT / 'colab' / 'bootstrap.py').read_text(encoding='utf-8')
        state_file = '/content/DrawingStudio/process.json'
    elif scope == 'llm':
        bootstrap_code = (ROOT / 'colab' / 'llm_bootstrap.py').read_text(encoding='utf-8')
        state_file = '/content/DrawingStudioLLM/process.json'
    else:
        raise AdapterError(f'不支持释放未知工作负载类型：{scope}')

    helper = f'''
import json as _ds_json, os as _ds_os, signal as _ds_signal, subprocess as _ds_sub, time as _ds_time
from pathlib import Path as _ds_Path

def _ds_is_zombie(_pid):
    try:
        with open(f'/proc/{{_pid}}/status', 'r', encoding='utf-8', errors='replace') as _fh:
            for _ln in _fh:
                if _ln.startswith('State:'):
                    return _ln.split(':', 1)[1].strip().startswith('Z')
    except OSError:
        return True
    return False

def _ds_proc_alive(_pid):
    try:
        _ds_os.kill(_pid, 0)
    except OSError:
        return False
    if _ds_is_zombie(_pid):
        try:
            _ds_os.waitpid(_pid, getattr(_ds_os, 'WNOHANG', 1))
        except OSError:
            pass
        return False
    return True

def _ds_matches_workload(_entry, _argv, _scope):
    if not _argv:
        return False
    _exe = _argv[0]
    _exe_name = _ds_Path(_exe).name
    if _scope == 'image':
        if not _exe_name.startswith('python'):
            return False
        for _arg in _argv[1:]:
            if _arg in ('/content/DrawingStudio/ComfyUI/main.py', 'ComfyUI/main.py') or _arg.endswith('/DrawingStudio/ComfyUI/main.py'):
                return True
            if _arg == 'main.py':
                try:
                    _cwd = _ds_os.readlink(str(_entry / 'cwd'))
                    if _cwd.rstrip('/') == '/content/DrawingStudio/ComfyUI':
                        return True
                except OSError:
                    pass
        return False
    if _scope == 'llm':
        if _exe_name in ('llama-server', 'ninfer-serve'):
            return True
        if _exe_name in ('frpc', 'frpc-llm'):
            if _exe.startswith('/content/DrawingStudioLLM/'):
                return True
            if any('/content/DrawingStudioLLM/' in _a or 'frpc-llm' in _a for _a in _argv[1:]):
                return True
        return False
    return False

def _ds_fallback_scan_kill(_scope):
    _self_pid = _ds_os.getpid()
    try:
        _self_pgrp = _ds_os.getpgrp()
    except OSError:
        _self_pgrp = -1
    _targets = []
    _proc_root = _ds_Path('/proc')
    if _proc_root.is_dir():
        for _entry in _proc_root.iterdir():
            if not _entry.name.isdigit():
                continue
            _pid = int(_entry.name)
            if _pid == _self_pid or _pid <= 1:
                continue
            try:
                if _self_pgrp > 0 and _ds_os.getpgid(_pid) == _self_pgrp:
                    continue
            except OSError:
                continue
            if _ds_is_zombie(_pid):
                continue
            try:
                _raw_cmd = (_entry / 'cmdline').read_bytes()
            except OSError:
                continue
            _argv = [p.decode('utf-8', errors='replace') for p in _raw_cmd.split(b'\\x00') if p]
            if _ds_matches_workload(_entry, _argv, _scope):
                _targets.append(_pid)
    for _pid in _targets:
        try:
            _ds_os.kill(_pid, _ds_signal.SIGTERM)
        except OSError:
            pass
    if _targets:
        _deadline = _ds_time.monotonic() + 8.0
        while _ds_time.monotonic() < _deadline:
            if not any(_ds_proc_alive(_p) for _p in _targets):
                break
            _ds_time.sleep(0.25)
        for _pid in _targets:
            if _ds_proc_alive(_pid):
                try:
                    _ds_os.kill(_pid, _ds_signal.SIGKILL)
                except OSError:
                    pass

def _ds_release_workload():
    _stop()
    _ds_fallback_scan_kill({scope!r})
    try:
        _sf = _ds_Path({state_file!r})
        if _sf.is_file():
            _sf.unlink()
    except OSError:
        pass
    _expect_gpu = {bool(expect_gpu)!r}
    if not _expect_gpu:
        print({_RELEASE_MARKER!r} + _ds_json.dumps({{'ok': True, 'residual_pids': [], 'memory': ''}}), flush=True)
        return
    _deadline = _ds_time.monotonic() + {float(poll_seconds)!r}
    _last_err = ''
    _residual = []
    _mem = ''
    while True:
        try:
            _r = _ds_sub.run(
                ['nvidia-smi', '--query-compute-apps=pid,used_memory', '--format=csv,noheader,nounits'],
                capture_output=True, text=True, timeout=10,
            )
        except Exception as _exc:
            _last_err = str(_exc)
            _r = None
        if _r is None or _r.returncode != 0:
            _rc = _r.returncode if _r is not None else -1
            _err_txt = ((_r.stderr or _r.stdout or '').strip() if _r is not None else _last_err)
            _last_err = f'nvidia-smi 退出码 {{_rc}}: {{_err_txt}}'
            _residual = ['nvidia-smi-error']
        else:
            _raw_out = (_r.stdout or '').strip()
            if _raw_out == '':
                _residual = []
                try:
                    _mr = _ds_sub.run(
                        ['nvidia-smi', '--query-gpu=memory.used,memory.total', '--format=csv,noheader,nounits'],
                        capture_output=True, text=True, timeout=10,
                    )
                    if _mr.returncode == 0:
                        _mem = (_mr.stdout or '').strip()
                    else:
                        _last_err = f'nvidia-smi memory 查询失败 (rc={{_mr.returncode}})'
                        _residual = ['nvidia-smi-memory-error']
                except Exception as _mexc:
                    _last_err = f'nvidia-smi memory 查询异常: {{_mexc}}'
                    _residual = ['nvidia-smi-memory-error']
                if not _residual:
                    print({_RELEASE_MARKER!r} + _ds_json.dumps({{'ok': True, 'residual_pids': [], 'memory': _mem}}), flush=True)
                    return
            else:
                _residual = [ln.strip() for ln in _raw_out.splitlines() if ln.strip()]
                _last_err = '仍有残留 GPU 计算进程或不可验证输出: ' + '; '.join(_residual)
        if _ds_time.monotonic() >= _deadline:
            print({_RELEASE_MARKER!r} + _ds_json.dumps({{'ok': False, 'reason': _last_err, 'residual_pids': _residual}}), flush=True)
            return
        _ds_time.sleep(0.5)

_ds_release_workload()
'''
    return bootstrap_code + '\n' + helper


def parse_release_verification(
    exec_result: dict[str, Any],
    *,
    expect_gpu: bool = True,
    max_residual_vram_mib: int = DEFAULT_MAX_RESIDUAL_VRAM_MIB,
) -> dict[str, Any]:
    """Validate remote stop + VRAM release execution output strictly."""
    if not isinstance(exec_result, dict):
        raise AdapterError('远端停止服务未返回有效执行结果，已中止切换')
    err = exec_result.get('executionError')
    if err:
        detail = f"{err.get('name', 'Error')}: {err.get('value', '')}".strip(': ') if isinstance(err, dict) else str(err)
        raise AdapterError(f'停止源服务时发生错误，已中止切换：{detail or "未知执行异常"}')
    stdout = str(exec_result.get('stdout') or '')
    marker_line = None
    for line in reversed(stdout.splitlines()):
        if line.startswith(_RELEASE_MARKER):
            marker_line = line[len(_RELEASE_MARKER):]
            break
    if not marker_line:
        raise AdapterError('未收到远端显存释放确认信号，已中止切换')
    try:
        payload = json.loads(marker_line)
    except ValueError as exc:
        raise AdapterError('远端显存释放回执 JSON 无效，已中止切换') from exc
    if not isinstance(payload, dict) or payload.get('ok') is not True:
        reason = (payload.get('reason') if isinstance(payload, dict) else '') or '显存或计算进程未完全释放'
        raise AdapterError(f'源服务显存释放校验失败，已中止切换：{reason}')
    if expect_gpu:
        raw_mem = str(payload.get('memory') or '').strip()
        if not raw_mem:
            raise AdapterError('远端显存释放回执缺少显存使用数据，无法确认显存已释放，已中止切换')
        first_line = raw_mem.splitlines()[0].strip()
        parts = [p.strip() for p in first_line.split(',')]
        if len(parts) < 2:
            raise AdapterError(f'远端显存读数格式异常（{first_line}），已中止切换')
        try:
            used_mib = float(parts[0])
            total_mib = float(parts[1])
        except ValueError as exc:
            raise AdapterError(f'远端显存读数不可解析（{first_line}），已中止切换') from exc
        if total_mib <= 0 or used_mib < 0:
            raise AdapterError(f'远端显存读数无效（{first_line}），已中止切换')
        if used_mib > float(max_residual_vram_mib):
            raise AdapterError(
                f'源服务显存未彻底释放（残留 {int(round(used_mib))} MiB > 阈值 {max_residual_vram_mib} MiB），已中止切换'
            )
    return payload


async def safe_emit_event(runtime_obj: Any, event_name: str, payload: dict[str, Any]) -> None:
    """Broadcast runtime SSE event without letting callback errors drop a GPU lease."""
    emit_fn = getattr(runtime_obj, 'emit', None)
    if not callable(emit_fn):
        return
    try:
        res = emit_fn(event_name, payload)
        if inspect.isawaitable(res):
            await res
    except Exception as exc:
        log.warning('Ignored %s emit error during lease transition: %s', event_name, exc)


def _snapshot_cu_scope(cu_ledger: Any, scope: str) -> dict[str, Any] | None:
    if cu_ledger is None or not isinstance(getattr(cu_ledger, 'data', None), dict):
        return None
    scopes = cu_ledger.data.get('scopes') or {}
    accounts = cu_ledger.data.get('accounts') or {}
    return {
        'scope_state': copy.deepcopy(scopes.get(scope)),
        'accounts': copy.deepcopy(accounts),
    }


def _restore_cu_scope(cu_ledger: Any, scope: str, snapshot: dict[str, Any] | None) -> None:
    if cu_ledger is None or snapshot is None or not isinstance(getattr(cu_ledger, 'data', None), dict):
        return
    if snapshot.get('scope_state') is not None:
        cu_ledger.data.setdefault('scopes', {})[scope] = copy.deepcopy(snapshot['scope_state'])
    if snapshot.get('accounts') is not None:
        cu_ledger.data['accounts'] = copy.deepcopy(snapshot['accounts'])
    if hasattr(cu_ledger, '_persist'):
        cu_ledger._persist()


class GpuWorkload(ABC):
    """Plugin protocol for a workload that can hold, release, or adopt a Colab GpuLease."""

    scope: str
    label: str

    def owned_endpoint(self) -> str | None:
        """Return raw owned Colab endpoint directly from runtime handle without GPU normalization."""
        rt = getattr(self, 'runtime', None)
        if rt is None:
            return None
        h = getattr(rt, 'handle', None) or {}
        ep = str(h.get('endpoint') or '').strip()
        return ep or None

    @abstractmethod
    def current_lease(self) -> GpuLease | None:
        """Return currently held GpuLease if this workload owns a valid lease, else None."""

    def require_lease(self) -> GpuLease:
        """Return currently held GpuLease, propagating AdapterError on invalid GPU or proxy metadata."""
        lease = self.current_lease()
        if lease is None:
            raise LeaseConflictError(f'{self.label}当前没有可移交的有效算力租约')
        return lease

    @abstractmethod
    def is_idle_for_adopt(self) -> tuple[bool, str]:
        """Return (True, '') when this workload is idle and eligible to adopt an existing lease."""

    @abstractmethod
    def check_can_release(self) -> tuple[bool, str]:
        """Return (True, '') when this workload holds a ready, transferable lease with no active work."""

    @abstractmethod
    def validate_target_compatibility(self, lease: GpuLease, options: dict[str, Any] | None = None) -> dict[str, Any]:
        """Validate target options/config compatibility with `lease` BEFORE stopping source."""

    @abstractmethod
    async def prepare_release(self, *, expect_gpu: bool, target_label: str) -> GpuLease:
        """Stop workload processes on Colab VM, verify VRAM is free, refresh connection/quota, return fresh GpuLease."""

    @abstractmethod
    def detach_lease_sync(self, *, lease: GpuLease, target_scope: str, target_label: str) -> dict[str, Any]:
        """Synchronously (ZERO await) detach local ownership and close source CU session without calling unassign."""

    @abstractmethod
    def restore_lease_sync(self, rollback_snapshot: dict[str, Any], *, error: str) -> None:
        """Synchronously restore source ownership & CU session if target reservation fails."""

    @abstractmethod
    def mark_release_failed_sync(self, error: str, *, had_side_effects: bool) -> None:
        """Record failure during release: if side effects occurred, transition to error with ready_at=None."""

    @abstractmethod
    async def emit_detached(self, *, target_label: str) -> None:
        """Broadcast deferred 'off' event after target has committed lease ownership."""

    @abstractmethod
    async def emit_current_state(self, message: str | None = None) -> None:
        """Safely broadcast current public state."""

    @abstractmethod
    def reserve_adopt_sync(self, lease: GpuLease, prepared_options: dict[str, Any]) -> dict[str, Any]:
        """Synchronously (ZERO await) take lease ownership, bind CU session, and persist bootstrapping state."""

    @abstractmethod
    def rollback_adopt_sync(self, *, reason: str) -> None:
        """Synchronously roll back any partial target reservation."""

    @abstractmethod
    async def bootstrap_adopted(self, lease: GpuLease, prepared_options: dict[str, Any]) -> dict[str, Any]:
        """Start the target workload processes on the already-allocated Colab VM."""


class ImageWorkload(GpuWorkload):
    """Drawing / ComfyUI workload adapter backed by backend.runtime.Runtime."""

    scope = 'image'
    label = '绘图 (ComfyUI)'

    def __init__(self, runtime_provider: Any):
        self._provider = runtime_provider
        self._last_adopt_cu_snapshot: dict[str, Any] | None = None
        self._last_adopt_handle_snapshot: dict[str, Any] | None = None

    @property
    def runtime(self):
        return self._provider() if callable(self._provider) else self._provider

    def current_lease(self) -> GpuLease | None:
        try:
            return self.require_lease()
        except (AdapterError, LeaseConflictError):
            return None

    def require_lease(self) -> GpuLease:
        rt = self.runtime
        if rt is None:
            raise LeaseConflictError('绘图运行时未初始化')
        h = getattr(rt, 'handle', None) or {}
        if not h.get('endpoint'):
            raise LeaseConflictError('绘图侧当前没有可移交的有效算力租约')
        aid = rt._effective_account_id() if hasattr(rt, '_effective_account_id') else (h.get('colab_account') or 'default')
        return GpuLease.from_handle(h, owner_scope=self.scope, account_id=aid)

    def is_idle_for_adopt(self) -> tuple[bool, str]:
        rt = self.runtime
        if rt is None:
            return False, '绘图运行时未初始化'
        if getattr(rt, 'lifecycle_lock', None) and rt.lifecycle_lock.locked():
            return False, '绘图侧正在执行生命周期操作，无法接管'
        h = getattr(rt, 'handle', None) or {}
        if h.get('endpoint'):
            return False, '绘图侧已持有活跃 GPU 实例，请先关机或复位后再接管'
        if h.get('state') not in {None, 'off', 'error'}:
            return False, f'绘图侧当前状态为 {h.get("state")}，无法接管同卡实例'
        return True, ''

    def check_can_release(self) -> tuple[bool, str]:
        rt = self.runtime
        if rt is None:
            return False, '绘图运行时未初始化'
        if getattr(rt, 'lifecycle_lock', None) and rt.lifecycle_lock.locked():
            return False, '绘图机器正在执行启停操作，暂不可切换'
        h = getattr(rt, 'handle', None) or {}
        if not h.get('endpoint'):
            return False, '绘图侧没有正在运行的 Colab GPU 实例'
        if h.get('state') != 'ready':
            return False, f'绘图机器当前状态为 {h.get("state")}，仅就绪状态支持同卡切换'
        return True, ''

    def validate_target_compatibility(self, lease: GpuLease, options: dict[str, Any] | None = None) -> dict[str, Any]:
        rt = self.runtime
        opts = dict(options or {})
        raw_mode = opts.get('mode')
        if not raw_mode and rt is not None and callable(getattr(rt, 'settings', None)):
            raw_mode = (rt.settings() or {}).get('mode')
        mode = str(raw_mode or 'temporary').strip().lower()
        if mode not in {'temporary', 'persistent'}:
            raise ValueError('mode 仅支持 temporary 或 persistent')
        return {
            'mode': mode,
            'gpu': lease.normalized_gpu,
            'high_ram': bool(lease.high_ram) and lease.normalized_gpu not in HIGH_RAM_FIXED_GPUS,
        }

    async def prepare_release(self, *, expect_gpu: bool, target_label: str) -> GpuLease:
        rt = self.runtime
        if rt is None:
            raise AdapterError('绘图运行时未初始化')
        had_side_effects = False
        async with rt.lifecycle_lock:
            h = rt.handle or {}
            if not h.get('endpoint') or h.get('state') != 'ready':
                raise AdapterError('绘图机器已不在就绪状态，无法切换')
            try:
                rt._save(state='stopping', error=None, message=f'正在停止 ComfyUI 以便同卡切换至{target_label}')
                await safe_emit_event(rt, 'runtime', {**rt._public(), 'message': rt.handle.get('message')})
                had_side_effects = True
                script = build_remote_stop_and_release_script('image', expect_gpu=expect_gpu)
                exec_res = await rt.execute(script, timeout=90, activity=False)
                parse_release_verification(exec_res, expect_gpu=expect_gpu)

                # Refresh quota lightly for handoff CU split (never swallow CancelledError!)
                handoff_balance = None
                try:
                    quota_info = await asyncio.wait_for(rt.quota(force=True), timeout=8)
                    if isinstance(quota_info, dict) and quota_info.get('balance') is not None:
                        handoff_balance = float(quota_info['balance'])
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning('Image quota refresh before switch skipped: %s', exc)
                    cached = getattr(rt, '_quota', None) or {}
                    if cached.get('balance') is not None and cached.get('account_id') in (None, rt._effective_account_id()):
                        handoff_balance = float(cached['balance'])

                aid = rt._effective_account_id()
                return GpuLease.from_handle(
                    rt.handle,
                    owner_scope=self.scope,
                    account_id=aid,
                    handoff_balance=handoff_balance,
                )
            except BaseException as exc:
                msg = '同卡切换被取消，原 ComfyUI 服务可能已停止，请检查后重启或关机' if isinstance(exc, asyncio.CancelledError) else str(exc)
                self.mark_release_failed_sync(msg, had_side_effects=had_side_effects)
                await safe_emit_event(rt, 'runtime', {**rt._public(), 'message': msg})
                raise

    def mark_release_failed_sync(self, error: str, *, had_side_effects: bool) -> None:
        rt = self.runtime
        if rt is None:
            return
        if had_side_effects:
            logs = list(rt.handle.get('logs') or [])[-199:] + [
                {'time': time.time(), 'state': 'error', 'message': error},
            ]
            rt._save(state='error', ready_at=None, error=error, message=error, logs=logs)
        else:
            rt._save(error=error, message=error)

    def detach_lease_sync(self, *, lease: GpuLease, target_scope: str, target_label: str) -> dict[str, Any]:
        rt = self.runtime
        if rt is None:
            raise AdapterError('绘图运行时未初始化')
        now = time.time()
        rollback_snapshot = {
            'handle': copy.deepcopy(rt.handle),
            'last_activity': rt.last_activity,
            'health_failures': getattr(rt, '_health_failures', 0),
            'kernel_verified_id': getattr(rt, '_kernel_verified_id', None),
            'kernel_verified_at': getattr(rt, '_kernel_verified_at', 0.0),
            'cu_snapshot': _snapshot_cu_scope(rt.cu_ledger, self.scope),
        }
        if rt.cu_ledger is not None:
            rt.cu_ledger.end_session(self.scope, reason=f'switch_to_{target_scope}', ended_at=now)
        prev_logs = list(rt.handle.get('logs') or [])[-180:] + [
            {'time': now, 'state': 'off', 'message': f'已同卡移交至{target_label}（未退卡）'},
        ]
        rt.handle = {
            'state': 'off',
            'stopped_at': now,
            'stop_reason': f'同卡切换至{target_label}',
            'stop_trigger': f'switch_to_{target_scope}',
            'message': f'已同卡移交至{target_label}',
            'logs': prev_logs,
        }
        rt._health_failures = 0
        rt._kernel_verified_id = None
        rt._kernel_verified_at = 0.0
        rt._save()
        return rollback_snapshot

    def restore_lease_sync(self, rollback_snapshot: dict[str, Any], *, error: str) -> None:
        rt = self.runtime
        if rt is None or not rollback_snapshot:
            return
        _restore_cu_scope(rt.cu_ledger, self.scope, rollback_snapshot.get('cu_snapshot'))
        restored = copy.deepcopy(rollback_snapshot['handle'])
        # Source service was already stopped; never falsely restore 'ready'.
        restored['state'] = 'error'
        restored['ready_at'] = None
        restored['error'] = error
        restored['message'] = error
        restored['logs'] = list(restored.get('logs') or [])[-199:] + [
            {'time': time.time(), 'state': 'error', 'message': error},
        ]
        rt.handle = restored
        rt.last_activity = rollback_snapshot.get('last_activity', time.time())
        rt._health_failures = rollback_snapshot.get('health_failures', 0)
        rt._kernel_verified_id = rollback_snapshot.get('kernel_verified_id')
        rt._kernel_verified_at = rollback_snapshot.get('kernel_verified_at', 0.0)
        rt._save()

    async def emit_detached(self, *, target_label: str) -> None:
        rt = self.runtime
        if rt is not None:
            await safe_emit_event(rt, 'runtime', {**rt._public(), 'message': f'已同卡移交至{target_label}'})

    async def emit_current_state(self, message: str | None = None) -> None:
        rt = self.runtime
        if rt is not None:
            payload = {**rt._public(), **({'message': message} if message else {})}
            await safe_emit_event(rt, 'runtime', payload)

    def reserve_adopt_sync(self, lease: GpuLease, prepared_options: dict[str, Any]) -> dict[str, Any]:
        rt = self.runtime
        if rt is None:
            raise AdapterError('绘图运行时未初始化')
        idle, reason = self.is_idle_for_adopt()
        if not idle:
            raise LeaseConflictError(reason)
        self._last_adopt_handle_snapshot = copy.deepcopy(rt.handle)
        self._last_adopt_cu_snapshot = _snapshot_cu_scope(rt.cu_ledger, self.scope)
        now = time.time()
        msg = f'已接管同卡实例（{lease.normalized_gpu}），正在启动 ComfyUI'
        rt.handle = {
            'state': 'bootstrapping',
            'gpu': lease.normalized_gpu,
            'actual_gpu': lease.actual_gpu or lease.normalized_gpu,
            'mode': prepared_options['mode'],
            'colab_account': lease.account_id,
            'high_ram': bool(prepared_options.get('high_ram')),
            'endpoint': lease.endpoint,
            'proxy_url': lease.proxy_url,
            'proxy_token': lease.proxy_token,
            'proxy_expires_at': lease.proxy_expires_at,
            'kernel_id': lease.kernel_id,
            'gpu_strategy': 'single',
            'candidate_gpus': [lease.normalized_gpu],
            'min_vram_gb': 0,
            'retry_attempt': 0,
            'retry_max': 0,
            'retry_interval': 30.0,
            'next_retry_at': None,
            'current_target_gpu': lease.normalized_gpu,
            'started_at': now,
            'ready_at': None,
            'stopped_at': None,
            'stop_reason': None,
            'stop_trigger': None,
            'disconnected_at': None,
            'last_activity': now,
            'session_start_balance': lease.handoff_balance,
            'error': None,
            'message': msg,
            'logs': [{'time': now, 'state': 'bootstrapping', 'message': msg}],
        }
        rt.last_activity = now
        rt._health_failures = 0
        rt._kernel_verified_id = None
        rt._kernel_verified_at = 0.0
        rt._save()
        if rt.cu_ledger is not None:
            rt.cu_ledger.start_session(
                self.scope,
                account_id=lease.account_id,
                gpu=lease.normalized_gpu,
                endpoint=lease.endpoint,
                started_at=now,
                start_balance=lease.handoff_balance,
            )
        return rt._public()

    def rollback_adopt_sync(self, *, reason: str) -> None:
        rt = self.runtime
        if rt is None or self._last_adopt_handle_snapshot is None:
            return
        _restore_cu_scope(rt.cu_ledger, self.scope, self._last_adopt_cu_snapshot)
        rt.handle = copy.deepcopy(self._last_adopt_handle_snapshot)
        rt._health_failures = 0
        rt._kernel_verified_id = None
        rt._kernel_verified_at = 0.0
        rt._save()
        self._last_adopt_handle_snapshot = None
        self._last_adopt_cu_snapshot = None

    async def bootstrap_adopted(self, lease: GpuLease, prepared_options: dict[str, Any]) -> dict[str, Any]:
        rt = self.runtime
        if rt is None:
            raise AdapterError('绘图运行时未初始化')
        expected_endpoint = lease.endpoint
        async with rt.lifecycle_lock:
            if (rt.handle or {}).get('endpoint') != expected_endpoint:
                return rt._public()
            rt._starting_task = asyncio.current_task()
            try:
                await safe_emit_event(rt, 'runtime', {**rt._public(), 'message': '同卡实例已接管，正在安装/启动 ComfyUI'})
                code = (ROOT / 'colab' / 'bootstrap.py').read_text(encoding='utf-8')
                cfg_settings = rt.settings() if callable(getattr(rt, 'settings', None)) else {}
                boot_cfg = {
                    'cpu': lease.is_cpu,
                    'comfy_ref': (cfg_settings or {}).get('comfy_ref', 'master'),
                    'custom_nodes': (cfg_settings or {}).get('custom_nodes', []),
                    'comfy_workers': int((cfg_settings or {}).get('comfy_workers', 1)),
                }
                result = await rt.execute(code + '\nbootstrap(' + repr(boot_cfg) + ')', timeout=1800)
                if (rt.handle or {}).get('endpoint') != expected_endpoint:
                    return rt._public()
                if result.get('executionError'):
                    raise AdapterError('ComfyUI初始化失败，请检查启动日志')
                probe = await rt.execute(
                    "import json,requests,subprocess\nprint('DRAWING_READY:'+json.dumps({'comfy': requests.get('http://127.0.0.1:8188/system_stats',timeout=15).status_code == 200, 'gpu': subprocess.getoutput('nvidia-smi --query-gpu=name --format=csv,noheader')}))",
                    timeout=30,
                )
                if (rt.handle or {}).get('endpoint') != expected_endpoint:
                    return rt._public()
                line = next((v for v in probe['stdout'].splitlines() if v.startswith('DRAWING_READY:')), None)
                if probe.get('executionError') or not line or not json.loads(line[14:]).get('comfy'):
                    raise AdapterError('ComfyUI真实就绪探测失败')
                info = json.loads(line[14:])
                ready_ts = time.time()
                rt.last_activity = ready_ts
                rt._health_failures = 0
                rt._save(
                    state='ready',
                    actual_gpu=info.get('gpu') or lease.actual_gpu or lease.normalized_gpu,
                    error=None,
                    disconnected_at=None,
                    ready_at=ready_ts,
                    last_activity=ready_ts,
                    next_retry_at=None,
                    stopped_at=None,
                    stop_reason=None,
                    stop_trigger=None,
                    message='ComfyUI已就绪（同卡切换）',
                )
                try:
                    await asyncio.wait_for(rt.quota(force=True), timeout=8)
                except Exception:
                    pass
                await safe_emit_event(rt, 'runtime', {**rt._public(), 'message': 'ComfyUI已就绪（同卡切换）'})
                return rt._public()
            except BaseException as exc:
                if (rt.handle or {}).get('endpoint') == expected_endpoint:
                    err_msg = (
                        '同卡启动 ComfyUI 被取消'
                        if isinstance(exc, asyncio.CancelledError)
                        else str(exc) if isinstance(exc, AdapterError) else '同卡启动 ComfyUI 失败，请检查日志'
                    )
                    logs = list(rt.handle.get('logs') or [])[-199:] + [
                        {'time': time.time(), 'state': 'error', 'message': err_msg},
                    ]
                    rt._save(state='error', ready_at=None, error=err_msg, message=err_msg, logs=logs)
                    await safe_emit_event(rt, 'runtime', {**rt._public(), 'message': err_msg})
                raise
            finally:
                if rt._starting_task is asyncio.current_task():
                    rt._starting_task = None


class LlmWorkload(GpuWorkload):
    """LLM (llama-server / ninfer-serve) workload adapter backed by backend.llm_runtime.LlmRuntime."""

    scope = 'llm'
    label = '大模型 (LLM)'

    def __init__(self, runtime_provider: Any):
        self._provider = runtime_provider
        self._last_adopt_cu_snapshot: dict[str, Any] | None = None
        self._last_adopt_handle_snapshot: dict[str, Any] | None = None
        self._last_adopt_cfg_snapshot: dict[str, Any] | None = None

    @property
    def runtime(self):
        return self._provider() if callable(self._provider) else self._provider

    def current_lease(self) -> GpuLease | None:
        try:
            return self.require_lease()
        except (AdapterError, LeaseConflictError):
            return None

    def require_lease(self) -> GpuLease:
        rt = self.runtime
        if rt is None:
            raise LeaseConflictError('大模型运行时未初始化')
        h = getattr(rt, 'handle', None) or {}
        if not h.get('endpoint'):
            raise LeaseConflictError('大模型侧当前没有可移交的有效算力租约')
        aid = rt._effective_account_id() if hasattr(rt, '_effective_account_id') else (h.get('colab_account') or 'default')
        return GpuLease.from_handle(h, owner_scope=self.scope, account_id=aid)

    def is_idle_for_adopt(self) -> tuple[bool, str]:
        rt = self.runtime
        if rt is None:
            return False, '大模型运行时未初始化'
        if getattr(rt, 'lifecycle_lock', None) and rt.lifecycle_lock.locked():
            return False, '大模型侧正在执行生命周期操作，无法接管'
        h = getattr(rt, 'handle', None) or {}
        if h.get('endpoint'):
            return False, '大模型侧已持有活跃 GPU 实例，请先关闭或复位后再接管'
        if h.get('state') not in {None, 'off', 'error'}:
            return False, f'大模型侧当前状态为 {h.get("state")}，无法接管同卡实例'
        return True, ''

    def check_can_release(self) -> tuple[bool, str]:
        rt = self.runtime
        if rt is None:
            return False, '大模型运行时未初始化'
        if getattr(rt, 'lifecycle_lock', None) and rt.lifecycle_lock.locked():
            return False, '大模型正在执行启停操作，暂不可切换'
        if int(getattr(rt, '_active_requests', 0) or 0) > 0:
            return False, '大模型当前有进行中的推理请求，请等待完成后再切换'
        h = getattr(rt, 'handle', None) or {}
        if not h.get('endpoint'):
            return False, '大模型侧没有正在运行的 Colab GPU 实例'
        if h.get('state') != 'ready':
            return False, f'大模型当前状态为 {h.get("state")}，仅就绪状态支持同卡切换'
        return True, ''

    def validate_target_compatibility(self, lease: GpuLease, options: dict[str, Any] | None = None) -> dict[str, Any]:
        from .llm_presets import normalize_llm_config, validate_ninfer_gpu_compatibility

        rt = self.runtime
        if rt is None:
            raise AdapterError('大模型运行时未初始化')
        base_cfg = copy.deepcopy(getattr(rt, '_config', {}) or {})
        patch_opts = dict(options or {})
        # Build a session-only effective config WITHOUT mutating rt._config or llm_config.json!
        session_cfg = normalize_llm_config(patch_opts, base_cfg) if patch_opts else normalize_llm_config(None, base_cfg)
        session_cfg['gpu'] = lease.normalized_gpu
        session_cfg['account_id'] = lease.account_id
        session_cfg['high_ram'] = bool(lease.high_ram)
        session_cfg['gpu_strategy'] = 'single'
        validate_ninfer_gpu_compatibility(session_cfg, [lease.normalized_gpu], gpu_strategy='single')
        return {'adopted_config': session_cfg}

    async def prepare_release(self, *, expect_gpu: bool, target_label: str) -> GpuLease:
        rt = self.runtime
        if rt is None:
            raise AdapterError('大模型运行时未初始化')
        had_side_effects = False
        async with rt.lifecycle_lock:
            if int(getattr(rt, '_active_requests', 0) or 0) > 0:
                raise AdapterError('大模型当前有进行中的推理请求，请等待完成后再切换')
            h = rt.handle or {}
            if not h.get('endpoint') or h.get('state') != 'ready':
                raise AdapterError('大模型已不在就绪状态，无法切换')
            try:
                rt._save(state='stopping', error=None, message=f'正在停止大模型服务以便同卡切换至{target_label}')
                await safe_emit_event(rt, 'llm_runtime', {**rt._public(), 'message': rt.handle.get('message')})
                had_side_effects = True
                if hasattr(rt, '_close_proxy_pool'):
                    await rt._close_proxy_pool()
                script = build_remote_stop_and_release_script('llm', expect_gpu=expect_gpu)
                exec_res = await rt.execute(script, timeout=90, activity=False)
                parse_release_verification(exec_res, expect_gpu=expect_gpu)

                handoff_balance = None
                try:
                    quota_info = await asyncio.wait_for(rt.quota(force=True), timeout=8)
                    if isinstance(quota_info, dict) and quota_info.get('balance') is not None:
                        handoff_balance = float(quota_info['balance'])
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning('LLM quota refresh before switch skipped: %s', exc)
                    cached = getattr(rt, '_quota', None) or {}
                    if cached.get('balance') is not None and cached.get('account_id') in (None, rt._effective_account_id()):
                        handoff_balance = float(cached['balance'])

                aid = rt._effective_account_id()
                return GpuLease.from_handle(
                    rt.handle,
                    owner_scope=self.scope,
                    account_id=aid,
                    handoff_balance=handoff_balance,
                )
            except BaseException as exc:
                msg = '同卡切换被取消，原大模型服务可能已停止，请检查后重启或关机' if isinstance(exc, asyncio.CancelledError) else str(exc)
                self.mark_release_failed_sync(msg, had_side_effects=had_side_effects)
                await safe_emit_event(rt, 'llm_runtime', {**rt._public(), 'message': msg})
                raise

    def mark_release_failed_sync(self, error: str, *, had_side_effects: bool) -> None:
        rt = self.runtime
        if rt is None:
            return
        if had_side_effects:
            logs = list(rt.handle.get('logs') or [])[-199:] + [
                {'time': time.time(), 'state': 'error', 'message': error},
            ]
            rt._save(state='error', ready_at=None, error=error, message=error, logs=logs)
        else:
            rt._save(error=error, message=error)

    def detach_lease_sync(self, *, lease: GpuLease, target_scope: str, target_label: str) -> dict[str, Any]:
        rt = self.runtime
        if rt is None:
            raise AdapterError('大模型运行时未初始化')
        now = time.time()
        rollback_snapshot = {
            'handle': copy.deepcopy(rt.handle),
            'adopted_config': copy.deepcopy(getattr(rt, '_adopted_config', None)),
            'last_activity': rt.last_activity,
            'health_failures': getattr(rt, '_health_failures', 0),
            'control_kernel_id': getattr(rt, '_control_kernel_id', None),
            'kernel_verified_at': getattr(rt, '_kernel_verified_at', 0.0),
            'cu_snapshot': _snapshot_cu_scope(rt.cu_ledger, self.scope),
        }
        if rt.cu_ledger is not None:
            rt.cu_ledger.end_session(self.scope, reason=f'switch_to_{target_scope}', ended_at=now)
        if hasattr(rt, '_schedule_close_proxy_pool'):
            rt._schedule_close_proxy_pool()
        prev_logs = list(rt.handle.get('logs') or [])[-180:] + [
            {'time': now, 'state': 'off', 'message': f'已同卡移交至{target_label}（未退卡）'},
        ]
        rt.handle = {
            'state': 'off',
            'stopped_at': now,
            'stop_reason': f'同卡切换至{target_label}',
            'stop_trigger': f'switch_to_{target_scope}',
            'message': f'已同卡移交至{target_label}',
            'logs': prev_logs,
        }
        rt._adopted_config = None
        rt._health_failures = 0
        rt._control_kernel_id = None
        rt._kernel_verified_at = 0.0
        rt._save()
        return rollback_snapshot

    def restore_lease_sync(self, rollback_snapshot: dict[str, Any], *, error: str) -> None:
        rt = self.runtime
        if rt is None or not rollback_snapshot:
            return
        _restore_cu_scope(rt.cu_ledger, self.scope, rollback_snapshot.get('cu_snapshot'))
        restored = copy.deepcopy(rollback_snapshot['handle'])
        restored['state'] = 'error'
        restored['ready_at'] = None
        restored['error'] = error
        restored['message'] = error
        restored['logs'] = list(restored.get('logs') or [])[-199:] + [
            {'time': time.time(), 'state': 'error', 'message': error},
        ]
        rt.handle = restored
        rt._adopted_config = copy.deepcopy(rollback_snapshot.get('adopted_config'))
        rt.last_activity = rollback_snapshot.get('last_activity', time.time())
        rt._health_failures = rollback_snapshot.get('health_failures', 0)
        rt._control_kernel_id = rollback_snapshot.get('control_kernel_id')
        rt._kernel_verified_at = rollback_snapshot.get('kernel_verified_at', 0.0)
        rt._save()

    async def emit_detached(self, *, target_label: str) -> None:
        rt = self.runtime
        if rt is not None:
            await safe_emit_event(rt, 'llm_runtime', {**rt._public(), 'message': f'已同卡移交至{target_label}'})

    async def emit_current_state(self, message: str | None = None) -> None:
        rt = self.runtime
        if rt is not None:
            payload = {**rt._public(), **({'message': message} if message else {})}
            await safe_emit_event(rt, 'llm_runtime', payload)

    def reserve_adopt_sync(self, lease: GpuLease, prepared_options: dict[str, Any]) -> dict[str, Any]:
        rt = self.runtime
        if rt is None:
            raise AdapterError('大模型运行时未初始化')
        idle, reason = self.is_idle_for_adopt()
        if not idle:
            raise LeaseConflictError(reason)
        self._last_adopt_handle_snapshot = copy.deepcopy(rt.handle)
        self._last_adopt_cu_snapshot = _snapshot_cu_scope(rt.cu_ledger, self.scope)
        self._last_adopt_cfg_snapshot = copy.deepcopy(getattr(rt, '_adopted_config', None))

        cfg = copy.deepcopy(prepared_options['adopted_config'])
        now = time.time()
        msg = f'已接管同卡实例（{lease.normalized_gpu}），正在准备大模型环境'
        if hasattr(rt, '_schedule_close_proxy_pool'):
            rt._schedule_close_proxy_pool()
        rt._adopted_config = cfg
        rt._control_kernel_id = lease.kernel_id
        rt._kernel_verified_at = 0.0
        rt._health_failures = 0
        rt.handle = {
            'state': 'bootstrapping',
            'gpu': lease.normalized_gpu,
            'actual_gpu': lease.actual_gpu or lease.normalized_gpu,
            'mode': cfg['mode'],
            'engine': cfg.get('engine', 'llama_cpp'),
            'high_ram': bool(lease.high_ram),
            'colab_account': lease.account_id,
            'endpoint': lease.endpoint,
            'proxy_url': lease.proxy_url,
            'proxy_token': lease.proxy_token,
            'proxy_expires_at': lease.proxy_expires_at,
            'kernel_id': lease.kernel_id,
            'gpu_strategy': 'single',
            'candidate_gpus': [lease.normalized_gpu],
            'min_vram_gb': cfg.get('min_vram_gb', 0),
            'retry_attempt': 0,
            'retry_max': 0,
            'retry_interval': cfg.get('retry_interval', 30.0),
            'next_retry_at': None,
            'current_target_gpu': lease.normalized_gpu,
            'model_alias': cfg['model_alias'],
            'repo_id': cfg['repo_id'],
            'filename': cfg['filename'],
            'started_at': now,
            'ready_at': None,
            'stopped_at': None,
            'stop_reason': None,
            'stop_trigger': None,
            'disconnected_at': None,
            'last_activity': now,
            'session_start_balance': lease.handoff_balance,
            'error': None,
            'message': msg,
            'logs': [{'time': now, 'state': 'bootstrapping', 'message': msg}],
        }
        rt.last_activity = now
        rt._save()
        if rt.cu_ledger is not None:
            rt.cu_ledger.start_session(
                self.scope,
                account_id=lease.account_id,
                gpu=lease.normalized_gpu,
                model=cfg['model_alias'],
                endpoint=lease.endpoint,
                started_at=now,
                start_balance=lease.handoff_balance,
            )
        return rt._public()

    def rollback_adopt_sync(self, *, reason: str) -> None:
        rt = self.runtime
        if rt is None or self._last_adopt_handle_snapshot is None:
            return
        _restore_cu_scope(rt.cu_ledger, self.scope, self._last_adopt_cu_snapshot)
        rt.handle = copy.deepcopy(self._last_adopt_handle_snapshot)
        rt._adopted_config = copy.deepcopy(self._last_adopt_cfg_snapshot)
        rt._health_failures = 0
        rt._control_kernel_id = (rt.handle or {}).get('kernel_id')
        rt._kernel_verified_at = 0.0
        rt._save()
        self._last_adopt_handle_snapshot = None
        self._last_adopt_cu_snapshot = None
        self._last_adopt_cfg_snapshot = None

    async def bootstrap_adopted(self, lease: GpuLease, prepared_options: dict[str, Any]) -> dict[str, Any]:
        from pathlib import PurePosixPath

        rt = self.runtime
        if rt is None:
            raise AdapterError('大模型运行时未初始化')
        expected_endpoint = lease.endpoint
        cfg = copy.deepcopy(prepared_options['adopted_config'])
        async with rt.lifecycle_lock:
            if (rt.handle or {}).get('endpoint') != expected_endpoint:
                return rt._public()
            rt._starting_task = asyncio.current_task()
            try:
                engine = str(cfg.get('engine') or 'llama_cpp').strip().lower()
                engine_label = 'NInfer' if engine == 'ninfer' else 'llama.cpp'
                bin_label = 'ninfer-serve' if engine == 'ninfer' else 'llama-server (CUDA 12.8)'
                await safe_emit_event(rt, 'llm_runtime', {**rt._public(), 'message': f'同卡实例已接管，正在准备 {engine_label} CUDA 环境'})
                code = (ROOT / 'colab' / 'llm_bootstrap.py').read_text(encoding='utf-8')
                stage_messages = {
                    'binary': ('downloading_binary', f'正在安装或校验 {bin_label}'),
                    'model': ('downloading_model', f'正在拉取模型权重：{PurePosixPath(cfg["filename"]).name}'),
                    'starting': ('starting_llm', f'正在加载 {cfg["model_alias"]} 至显存并启动 OpenAI API'),
                }

                async def _on_stdout_line(line: str):
                    if (rt.handle or {}).get('endpoint') != expected_endpoint:
                        return
                    if line.startswith('LLM_STAGE:'):
                        stage_key = line[len('LLM_STAGE:'):].strip()
                        if stage_key in stage_messages:
                            st_name, st_msg = stage_messages[stage_key]
                            logs = list(rt.handle.get('logs') or [])[-199:] + [
                                {'time': time.time(), 'state': st_name, 'message': st_msg},
                            ]
                            rt._save(state=st_name, message=st_msg, logs=logs)
                            await safe_emit_event(rt, 'llm_runtime', {**rt._public(), 'message': st_msg})

                boot_cfg = await rt._build_boot_config(cfg)
                result = await rt.execute(
                    code + '\nbootstrap_llm(' + repr(boot_cfg) + ')',
                    timeout=1800,
                    on_line=_on_stdout_line,
                )
                if (rt.handle or {}).get('endpoint') != expected_endpoint:
                    return rt._public()
                if result.get('executionError'):
                    err = result['executionError']
                    detail = f"{err.get('name', 'Error')}: {err.get('value', '')}".strip(': ')
                    raise AdapterError(f'大模型服务启动失败：{detail or "请检查启动日志"}')

                ready_line = next((v for v in result['stdout'].splitlines() if v.startswith('LLM_READY:')), None)
                if not ready_line:
                    raise AdapterError(f'{bin_label} 就绪信号缺失，请检查启动日志')
                ready_info = json.loads(ready_line[len('LLM_READY:'):])
                mem_patch: dict[str, Any] = {}
                try:
                    used, total = str(ready_info.get('memory') or '').splitlines()[0].split(',')
                    mem_patch.update(memory_used=int(used.strip()) * 1024**2, memory_total=int(total.strip()) * 1024**2)
                except (ValueError, IndexError):
                    pass

                ready_ts = time.time()
                rt.last_activity = ready_ts
                rt._health_failures = 0
                rt._save(
                    state='ready',
                    engine=ready_info.get('engine') or engine,
                    actual_gpu=ready_info.get('gpu') or lease.actual_gpu or lease.normalized_gpu,
                    loaded_models=ready_info.get('models') or [cfg['model_alias']],
                    model_alias=cfg['model_alias'],
                    repo_id=cfg['repo_id'],
                    filename=cfg['filename'],
                    error=None,
                    disconnected_at=None,
                    ready_at=ready_ts,
                    last_activity=ready_ts,
                    next_retry_at=None,
                    stopped_at=None,
                    stop_reason=None,
                    stop_trigger=None,
                    message=f'大模型 {cfg["model_alias"]} 已就绪（同卡切换）',
                    **mem_patch,
                )
                try:
                    await asyncio.wait_for(rt.quota(force=True), timeout=8)
                except Exception:
                    pass
                await safe_emit_event(rt, 'llm_runtime', {**rt._public(), 'message': f'大模型 {cfg["model_alias"]} 已就绪（同卡切换）'})
                if hasattr(rt, '_schedule_prewarm'):
                    rt._schedule_prewarm()
                return rt._public()
            except BaseException as exc:
                if (rt.handle or {}).get('endpoint') == expected_endpoint:
                    err_msg = (
                        '同卡启动大模型被取消'
                        if isinstance(exc, asyncio.CancelledError)
                        else str(exc) if isinstance(exc, AdapterError) else '同卡启动大模型失败，请检查连接与日志'
                    )
                    logs = list(rt.handle.get('logs') or [])[-199:] + [
                        {'time': time.time(), 'state': 'error', 'message': err_msg},
                    ]
                    rt._save(state='error', ready_at=None, error=err_msg, message=err_msg, logs=logs)
                    await safe_emit_event(rt, 'llm_runtime', {**rt._public(), 'message': err_msg})
                raise
            finally:
                if rt._starting_task is asyncio.current_task():
                    rt._starting_task = None


class GpuLeaseManager:
    """Coordinates exclusive Colab GPU lease ownership and safe zero-unassign workload switching."""

    def __init__(self, workloads: dict[str, GpuWorkload] | None = None):
        self._workloads: dict[str, GpuWorkload] = {}
        self._switch_lock = asyncio.Lock()
        self._switching: dict[str, Any] | None = None
        for scope, wl in (workloads or {}).items():
            self.register(wl, scope=scope)

    def register(self, workload: GpuWorkload, *, scope: str | None = None) -> None:
        key = str(scope or workload.scope).strip().lower()
        if not key:
            raise ValueError('workload scope 不能为空')
        self._workloads[key] = workload

    def get_workload(self, scope: str) -> GpuWorkload:
        key = str(scope or '').strip().lower()
        wl = self._workloads.get(key)
        if wl is None:
            raise ValueError(f'不支持的工作负载目标：{scope}')
        return wl

    @property
    def is_switching(self) -> bool:
        return self._switching is not None or self._switch_lock.locked()

    def ensure_not_switching(self, action: str = '生命周期操作') -> None:
        if self.is_switching:
            info = self._switching or {}
            src = info.get('from') or '?'
            dst = info.get('to') or '?'
            raise LeaseConflictError(f'当前正在执行同卡算力切换（{src} → {dst}），暂不允许执行{action}，请稍候重试')

    def active_leases(self) -> dict[str, GpuLease]:
        leases: dict[str, GpuLease] = {}
        for scope, wl in self._workloads.items():
            lease = wl.current_lease()
            if lease is not None:
                leases[scope] = lease
        return leases

    def owner_of(self, endpoint: str) -> str | None:
        ep = str(endpoint or '').strip()
        if not ep:
            return None
        for scope, wl in self._workloads.items():
            if wl.owned_endpoint() == ep:
                return scope
        return None

    def protected_endpoints_for(self, scope: str) -> list[str]:
        me = str(scope or '').strip().lower()
        protected: list[str] = []
        for sc, wl in self._workloads.items():
            if sc == me:
                continue
            ep = wl.owned_endpoint()
            if ep:
                protected.append(ep)
        return protected

    def assert_exclusive(self, endpoint: str, *, allow_scope: str | None = None) -> None:
        owner = self.owner_of(endpoint)
        if owner is not None and owner != allow_scope:
            raise LeaseConflictError(f'GPU 租约 {endpoint} 已被 {owner} 独占持有，禁止双重持有')

    def status_summary(self) -> dict[str, Any]:
        return {
            'switching': copy.deepcopy(self._switching),
            'leases': {sc: lease.to_public_dict() for sc, lease in self.active_leases().items()},
            'workloads': sorted(self._workloads.keys()),
        }

    async def switch(
        self,
        source_scope: str,
        target_scope: str,
        options: dict[str, Any] | None = None,
        *,
        pre_check: Callable[[], None] | None = None,
        on_committed: Callable[[GpuLease, str, str], Any] | None = None,
        spawn_fn: Callable[[Any], Any] | None = None,
    ) -> dict[str, Any]:
        """Transfer an active Colab GPU lease from `source_scope` to `target_scope` without unassigning."""
        src_key = str(source_scope or '').strip().lower()
        dst_key = str(target_scope or '').strip().lower()
        if src_key == dst_key:
            raise ValueError('源工作负载与目标工作负载不能相同')
        source = self.get_workload(src_key)
        target = self.get_workload(dst_key)

        if self.is_switching:
            self.ensure_not_switching('同卡切换')

        async with self._switch_lock:
            self._switching = {'from': src_key, 'to': dst_key, 'started_at': time.time()}
            try:
                # 1. Pre-flight validation (zero side effects)
                if callable(pre_check):
                    pre_check()
                ok_src, src_reason = source.check_can_release()
                if not ok_src:
                    raise LeaseConflictError(src_reason)
                ok_dst, dst_reason = target.is_idle_for_adopt()
                if not ok_dst:
                    raise LeaseConflictError(dst_reason)

                prelim_lease = source.require_lease()
                self.assert_exclusive(prelim_lease.endpoint, allow_scope=src_key)

                prepared_options = target.validate_target_compatibility(prelim_lease, options)

                # 2. Stop source service on Colab VM & verify GPU VRAM/compute apps released
                fresh_lease = await source.prepare_release(
                    expect_gpu=not prelim_lease.is_cpu,
                    target_label=target.label,
                )

                # Re-validate target idleness right before atomic handoff
                ok_dst2, dst_reason2 = target.is_idle_for_adopt()
                if not ok_dst2:
                    source.mark_release_failed_sync(f'目标侧状态已变更：{dst_reason2}', had_side_effects=True)
                    await source.emit_current_state(f'目标侧状态已变更：{dst_reason2}')
                    raise LeaseConflictError(dst_reason2)

                # 3. Atomic synchronous ownership transfer (ZERO awaits between detach, reserve, and bootstrap spawn!)
                rollback_snapshot = source.detach_lease_sync(
                    lease=fresh_lease,
                    target_scope=dst_key,
                    target_label=target.label,
                )
                try:
                    accepted = target.reserve_adopt_sync(fresh_lease, prepared_options)
                except BaseException as exc:
                    try:
                        target.rollback_adopt_sync(reason='reserve_adopt_failed')
                    except BaseException:
                        log.exception('Failed to roll back target workload %s after reserve failure', dst_key)
                    source.restore_lease_sync(rollback_snapshot, error=f'目标侧接管预留失败，已回滚保留原实例句柄：{exc}')
                    await source.emit_current_state(f'目标侧接管预留失败：{exc}')
                    raise

                # 4. Schedule target workload bootstrap synchronously BEFORE any post-commit awaits,
                # so CancelledError during post-commit hooks/emits can never strand target in bootstrapping.
                boot_coro = target.bootstrap_adopted(fresh_lease, prepared_options)
                try:
                    if callable(spawn_fn):
                        spawn_fn(boot_coro)
                    else:
                        asyncio.create_task(boot_coro)
                except BaseException:
                    boot_coro.close()
                    raise

                # 5. Post-commit hooks & deferred events (fault- and cancel-isolated)
                if callable(on_committed):
                    try:
                        res = on_committed(fresh_lease, src_key, dst_key)
                        if inspect.isawaitable(res):
                            await asyncio.shield(res)
                    except asyncio.CancelledError:
                        log.warning('Post-commit hook cancelled after GPU switch %s -> %s; target bootstrap already scheduled', src_key, dst_key)
                    except Exception as exc:
                        log.warning('Post-commit hook failed after GPU switch %s -> %s: %s', src_key, dst_key, exc)

                try:
                    await asyncio.shield(source.emit_detached(target_label=target.label))
                except (Exception, asyncio.CancelledError) as exc:
                    log.warning('Deferred source emit skipped after GPU switch %s -> %s: %s', src_key, dst_key, exc)
                try:
                    await asyncio.shield(target.emit_current_state())
                except (Exception, asyncio.CancelledError) as exc:
                    log.warning('Target emit skipped after GPU switch %s -> %s: %s', src_key, dst_key, exc)

                return {
                    **accepted,
                    'switched_from': src_key,
                    'switched_to': dst_key,
                    'lease': fresh_lease.to_public_dict(),
                }
            finally:
                self._switching = None
