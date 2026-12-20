"""Dedicated Colab LLM runtime manager (lifecycle + control kernel + GpuWorkload support)."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import random
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlencode

import httpx
from websockets.asyncio.client import connect

from .llm_presets import (
    DEFAULT_LLM_CONFIG,
    LLM_PRESETS,
    NINFER_PROFILE_REQUIRED_GPU,
    REPO_ID_RE,
    _PRESET_MAP,
    build_llm_boot_config,
    normalize_llm_config,
    public_llm_config,
    validate_hf_repo_id,
    validate_ninfer_gpu_compatibility,
    validate_safe_relpath,
)
from .llm_transport import (
    HTTP_PROXY_CODE,
    MAX_PROXY_KERNELS,
    PAYLOAD_ZLIB_MIN_BYTES,
    PROXY_KERNEL_VERIFIED_TTL,
    REMOTE_PAYLOAD_CHUNK_BYTES,
    REMOTE_PAYLOAD_THRESHOLD_BYTES,
    SSE_KEEPALIVE_INTERVAL,
    STREAM_PROXY_CODE,
    STREAM_QUEUE_MAXSIZE,
    LlmProxyTransportMixin,
    _StreamBody,
    _encode_proxy_payload,
    _pack,
    _slot_kid,
    _unpack,
    _ws_is_open,
)
from .runtime import (
    AdapterError,
    DEFAULT_COLAB_ACCOUNT_ID,
    GPU_VRAM_GB,
    HIGH_RAM_FIXED_GPUS,
    OAuth,
    ROOT,
    TUNNEL,
    TunnelRequestError,
    _classify_assign_payload,
    _classify_http_error,
    _strip_xssi,
    effective_gpu_vram_gb,
    normalize_colab_account_id,
    normalize_start_policy,
    private_json,
)

log = logging.getLogger(__name__)

_ACTIVE_LLM_STATES = {
    'allocating', 'waiting_for_capacity', 'bootstrapping',
    'downloading_binary', 'downloading_model', 'starting_llm',
    'ready', 'stopping', 'allocation_unknown',
}


class LlmRuntime(LlmProxyTransportMixin):
    """Manages a dedicated Colab GPU runtime running llama-server or ninfer-serve on loopback port 18080."""

    def __init__(
        self,
        settings,
        emit=lambda *args: None,
        *,
        cu_ledger=None,
        protected_endpoints=None,
        scope='llm',
        active_runtimes_provider=None,
        data_dir: Path | str | None = None,
        drive=None,
        models_provider=None,
    ):
        self.settings = settings
        self.emit = emit
        self.cu_ledger = cu_ledger
        self.protected_endpoints = protected_endpoints
        self.scope = scope
        self.active_runtimes_provider = active_runtimes_provider
        self.drive = drive
        self.models_provider = models_provider
        self.oauth = OAuth(settings, 'colab')
        base_data = Path(data_dir or os.environ.get('DRAWING_DATA', str(ROOT / 'data')))
        self.path = base_data / 'llm_runtime.json'
        self.config_path = base_data / 'llm_config.json'

        try:
            self.handle = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(self.handle, dict):
                raise ValueError()
        except FileNotFoundError:
            self.handle = {'state': 'off'}
        except (OSError, ValueError):
            raise AdapterError('llm_runtime.json 损坏；请保留原文件并人工核对 Colab 实例，禁止自动新申请') from None

        try:
            raw_cfg = json.loads(self.config_path.read_text(encoding='utf-8'))
            self._config = normalize_llm_config(raw_cfg)
        except Exception:
            self._config = dict(DEFAULT_LLM_CONFIG)

        self._adopted_config: dict | None = None
        self.lifecycle_lock = asyncio.Lock()
        self.kernel_lock = asyncio.Lock()
        self._init_proxy_transport()
        self._active_requests = 0
        self._request_count = int(self.handle.get('request_count') or 0)
        self.last_activity = float(self.handle.get('last_activity') or self.handle.get('ready_at') or time.time())
        self._status_checked = 0.0
        self._health_checked = 0.0
        self._health_failures = 0
        self._status_lock = asyncio.Lock()
        self._quota = None
        self._quota_checked = 0.0
        self._quota_lock = asyncio.Lock()
        self._starting_task = None
        self._control_kernel_id = self.handle.get('kernel_id')
        self._kernel_verified_at = 0.0
        self._min_retry_interval = 15.0
        self._sleep = asyncio.sleep
        self._jitter_fn = random.uniform

    def _active_config(self) -> dict:
        """Return session-scoped adopted config when running on an adopted GPU, else persisted config."""
        if isinstance(self._adopted_config, dict) and self.handle.get('endpoint'):
            return self._adopted_config
        return self._config

    def get_config(self) -> dict:
        return public_llm_config(self._config)

    def update_config(self, patch: dict | None) -> dict:
        self._config = normalize_llm_config(patch, self._config)
        private_json(self.config_path, self._config)
        return self.get_config()

    def _save(self, **patch):
        self.handle.update(patch)
        private_json(self.path, self.handle)

    def _protected_endpoint_set(self) -> set[str]:
        if not self.protected_endpoints:
            return set()
        raw = self.protected_endpoints() if callable(self.protected_endpoints) else self.protected_endpoints
        return {str(ep).strip() for ep in (raw or ()) if ep}

    def _active_runtimes_snapshot(self) -> list[dict]:
        if callable(self.active_runtimes_provider):
            return list(self.active_runtimes_provider() or [])
        ep = self.handle.get('endpoint')
        return [{
            'scope': self.scope,
            'account_id': self._effective_account_id(),
            'gpu': self.handle.get('actual_gpu') or self.handle.get('gpu'),
            'model': self.handle.get('model_alias') or self._active_config().get('model_alias'),
            'endpoint': ep,
            'active': bool(ep),
        }]

    def _effective_account_id(self, account_id: str | None = None) -> str:
        if account_id is not None and str(account_id).strip() != '':
            return normalize_colab_account_id(account_id)
        if self.handle.get('endpoint') or self.handle.get('state') in (_ACTIVE_LLM_STATES | {'disconnected'}):
            bound = self.handle.get('colab_account')
            if bound:
                try:
                    return normalize_colab_account_id(bound)
                except ValueError:
                    pass
        cfg_aid = self._config.get('account_id')
        if cfg_aid:
            try:
                return normalize_colab_account_id(cfg_aid)
            except ValueError:
                pass
        return self.oauth.active_account_id

    def touch_activity(self, at=None, *, persist=False):
        ts = time.time() if at is None else float(at)
        self.last_activity = ts if at is not None else max(self.last_activity, ts)
        if persist and self.handle.get('state') not in {None, 'off'}:
            self._save(last_activity=self.last_activity)
        return self.last_activity

    async def _event(self, state=None, message=None):
        if state:
            self._save(state=state)
        if message:
            logs = self.handle.get('logs', [])[-199:] + [{'time': time.time(), 'message': message, 'state': self.handle.get('state')}]
            self._save(logs=logs, message=message)
        res = self.emit('llm_runtime', {**self._public(), **({'message': message} if message else {})})
        if inspect.isawaitable(res):
            await res

    def _public(self) -> dict:
        h = self.handle
        return {
            **{
                k: h.get(k) for k in (
                    'state', 'gpu', 'mode', 'engine', 'endpoint', 'started_at', 'ready_at', 'stopped_at',
                    'stop_reason', 'stop_trigger', 'disconnected_at', 'error', 'actual_gpu',
                    'memory_used', 'memory_total', 'message', 'gpu_strategy', 'candidate_gpus',
                    'min_vram_gb', 'retry_attempt', 'retry_max', 'retry_interval',
                    'next_retry_at', 'current_target_gpu', 'model_alias', 'repo_id', 'filename',
                    'loaded_models', 'high_ram',
                )
            },
            'colab_account': h.get('colab_account') or self._effective_account_id(),
            'active_colab_account': self.oauth.active_account_id,
            'last_activity': h.get('last_activity') if h.get('last_activity') is not None else self.last_activity,
            'runtime_id': h.get('endpoint'),
            'instance_id': h.get('endpoint'),
            'logs': h.get('logs', []),
            'request_count': self._request_count,
            'active_requests': self._active_requests,
            'config': self.get_config(),
            'openai_base_path': '/api/llm/v1',
            'unified_base_path': '/v1',
        }

    def _mark_disconnected(self, reason: str) -> bool:
        disconnected_at = self.handle.get('disconnected_at') or time.time()
        changed = self.handle.get('state') != 'disconnected' or self.handle.get('error') != reason
        if changed and self.cu_ledger is not None:
            self.cu_ledger.end_session(self.scope, reason='disconnected', ended_at=disconnected_at)
        self._schedule_close_proxy_pool()
        self._control_kernel_id = None
        self._kernel_verified_at = 0.0
        self._save(
            state='disconnected',
            error=reason,
            message=reason,
            memory_used=None,
            memory_total=None,
            disconnected_at=disconnected_at,
        )
        return changed

    async def _tun(self, method, path, params=None, headers=None, account_id: str | None = None):
        aid = self._effective_account_id(account_id)
        token = await self.oauth.token(account_id=aid)
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=60) as client:
                    r = await client.request(
                        method,
                        TUNNEL + path,
                        params={'authuser': '0', **(params or {})},
                        headers={
                            'Authorization': 'Bearer ' + token,
                            'Accept': 'application/json',
                            'X-Colab-Client-Agent': 'colab-cli',
                            **(headers or {}),
                        },
                    )
            except httpx.HTTPError:
                raise TunnelRequestError(
                    'Colab隧道网络异常，操作结果可能未知；保留实例句柄后协调',
                    status_code=None,
                    payload=None,
                    kind='network',
                ) from None
            if r.status_code == 401 and attempt == 0:
                token = await self.oauth.token(force=True, account_id=aid)
                continue
            if r.status_code >= 400:
                raise _classify_http_error(r.status_code, r.text)
            text = _strip_xssi(r.text)
            try:
                return json.loads(text) if text.strip() else {}
            except ValueError:
                raise TunnelRequestError('Colab隧道返回无效JSON', status_code=r.status_code, kind='http') from None

    async def _assignments(self, account_id: str | None = None):
        data = await self._tun('GET', '/tun/m/assignments', account_id=account_id)
        return data if isinstance(data, list) else data.get('assignments', [])

    async def gpus(self, account_id: str | None = None):
        aid = self._effective_account_id(account_id)
        info = await self._tun('GET', '/tun/m/ccu-info', account_id=aid)
        if isinstance(info, list):
            info = dict(zip(('currentBalance', 'consumptionRateHourly', 'assignmentsCount', 'eligibleGpus', 'unused4', 'unused5', 'eligibleTpus'), info))
        quota_snapshot = {
            'balance': info.get('currentBalance'),
            'consumption_rate': info.get('consumptionRateHourly'),
            'assignments_count': info.get('assignmentsCount'),
            'account_id': aid,
            'updated_at': time.time(),
        }
        if aid == self._effective_account_id():
            self._quota = quota_snapshot
            self._quota_checked = time.monotonic()
        if self.cu_ledger is not None:
            self.cu_ledger.record_sample(
                aid,
                info.get('currentBalance'),
                info.get('consumptionRateHourly'),
                info.get('assignmentsCount'),
                active_runtimes=self._active_runtimes_snapshot(),
            )
        return {
            'gpus': [{'id': str(g).upper(), 'name': str(g).upper(), 'eligible': True} for g in info.get('eligibleGpus', [])],
            'balance': info.get('currentBalance'),
            'consumption_rate': info.get('consumptionRateHourly'),
            'assignments_count': info.get('assignmentsCount'),
            'cpu_available': True,
            'account_id': aid,
        }

    async def quota(self, force=False):
        aid = self._effective_account_id()
        same_account = self._quota is not None and (self._quota.get('account_id') in (None, aid))
        if not force and same_account and time.monotonic() - self._quota_checked < 60:
            return dict(self._quota)
        async with self._quota_lock:
            same_account = self._quota is not None and (self._quota.get('account_id') in (None, aid))
            if not force and same_account and time.monotonic() - self._quota_checked < 60:
                return dict(self._quota)
            if not self.oauth.path_for(aid).is_file():
                return None
            try:
                await self.gpus(account_id=aid)
            except Exception:
                pass
            return dict(self._quota) if (self._quota and self._quota.get('account_id') in (None, aid)) else None

    def _proxy(self, assignment: dict):
        p = assignment.get('runtimeProxyInfo') or {}
        if not p.get('url') or not p.get('token'):
            raise AdapterError('Colab实例缺少代理连接信息')
        self._save(
            endpoint=assignment['endpoint'],
            proxy_url=p['url'].rstrip('/'),
            proxy_token=p['token'],
            proxy_expires_at=time.time() + int(p.get('tokenExpiresInSeconds') or 3600),
        )

    async def _connection(self) -> tuple[str, str]:
        if not self.handle.get('endpoint'):
            raise AdapterError('大模型 GPU 尚未启动')
        if self.handle.get('proxy_token') and self.handle.get('proxy_expires_at', 0) > time.time() + 120:
            return self.handle['proxy_url'], self.handle['proxy_token']
        matched = next((a for a in await self._assignments() if a.get('endpoint') == self.handle['endpoint']), None)
        if not matched:
            self._mark_disconnected('Colab LLM 运行时已回收或释放')
            await self._event('disconnected', 'Colab LLM 运行时已回收或释放')
            raise AdapterError('Colab LLM 运行时已回收或释放')
        self._proxy(matched)
        return self.handle['proxy_url'], self.handle['proxy_token']

    def reserve_start(self, payload: dict | None = None):
        if self.lifecycle_lock.locked() or self.handle.get('endpoint') or self.handle.get('state') in _ACTIVE_LLM_STATES:
            raise AdapterError('大模型机器正在运行、启动或待协调，禁止重复申请')
        if payload:
            self.update_config(payload)
        self._adopted_config = None
        cfg = self._config
        aid = self._effective_account_id(cfg.get('account_id') or None)
        policy = normalize_start_policy(
            cfg['gpu'],
            gpu_strategy=cfg['gpu_strategy'],
            fallback_gpus=cfg['fallback_gpus'],
            min_vram_gb=cfg['min_vram_gb'],
            auto_retry=cfg['auto_retry'],
            max_retries=cfg['max_retries'],
            retry_interval=cfg['retry_interval'],
            min_retry_interval=self._min_retry_interval,
        )
        compat_gpus = validate_ninfer_gpu_compatibility(
            cfg,
            [policy['gpu']] if policy['gpu_strategy'] == 'single' else policy['candidate_gpus'],
            gpu_strategy=policy['gpu_strategy'],
        )
        if policy['gpu_strategy'] == 'fallback':
            policy['candidate_gpus'] = compat_gpus
            policy['gpu'] = compat_gpus[0]
        now = time.time()
        self._schedule_close_proxy_pool()
        self._control_kernel_id = None
        self._kernel_verified_at = 0.0
        self.handle = {
            'state': 'allocating',
            'gpu': policy['gpu'],
            'mode': cfg['mode'],
            'engine': cfg.get('engine', 'llama_cpp'),
            'high_ram': bool(cfg.get('high_ram')),
            'colab_account': aid,
            'gpu_strategy': policy['gpu_strategy'],
            'candidate_gpus': policy['candidate_gpus'],
            'min_vram_gb': policy['min_vram_gb'],
            'retry_attempt': 0,
            'retry_max': policy['retry_max'],
            'retry_interval': policy['retry_interval'],
            'next_retry_at': None,
            'current_target_gpu': policy['gpu'],
            'model_alias': cfg['model_alias'],
            'repo_id': cfg['repo_id'],
            'filename': cfg['filename'],
            'started_at': now,
            'ready_at': None,
            'stopped_at': None,
            'stop_reason': None,
            'stop_trigger': None,
            'last_activity': now,
            'error': None,
            'message': '正在核对大模型 GPU 可用性',
            'logs': [{'time': now, 'state': 'allocating', 'message': '正在核对大模型 GPU 可用性'}],
        }
        self.last_activity = now
        self._save()
        return self._public()

    async def _build_boot_config(self, cfg: dict) -> dict:
        return await build_llm_boot_config(cfg, drive=self.drive, models_provider=self.models_provider)

    async def start(self, payload: dict | None = None, *, reserved: bool = False):
        if not reserved:
            self.reserve_start(payload)
        async with self.lifecycle_lock:
            self._starting_task = asyncio.current_task()
            post_inflight = False
            try:
                cfg = dict(self._config)
                aid = self._effective_account_id(cfg.get('account_id') or None)
                policy = {
                    'gpu': str(self.handle.get('gpu') or cfg['gpu']).upper(),
                    'gpu_strategy': self.handle.get('gpu_strategy') or cfg['gpu_strategy'],
                    'candidate_gpus': list(self.handle.get('candidate_gpus') or [cfg['gpu']]),
                    'min_vram_gb': float(self.handle.get('min_vram_gb') or 0.0),
                    'retry_max': int(self.handle.get('retry_max') or 0),
                    'retry_interval': float(self.handle.get('retry_interval') if self.handle.get('retry_interval') is not None else 30.0),
                }
                available = await self.gpus(account_id=aid)
                eligible_ids = [str(r['id']).upper() for r in (available.get('gpus') or []) if r.get('eligible', True)]
                primary_gpu = policy['gpu']
                if primary_gpu == 'CPU':
                    candidates = ['CPU']
                elif policy['gpu_strategy'] == 'single':
                    validate_ninfer_gpu_compatibility(cfg, [primary_gpu], gpu_strategy='single')
                    if primary_gpu not in eligible_ids:
                        raise TunnelRequestError('所选 GPU 不在当前账号真实可用列表中', kind='http')
                    candidates = [primary_gpu]
                else:
                    min_vram = policy['min_vram_gb']
                    use_hr = bool(cfg.get('high_ram'))
                    compat_candidates = validate_ninfer_gpu_compatibility(
                        cfg, policy['candidate_gpus'], gpu_strategy='fallback'
                    )
                    candidates = [
                        g for g in compat_candidates
                        if g in eligible_ids and (min_vram <= 0 or effective_gpu_vram_gb(g, use_hr) >= min_vram)
                    ]
                    if not candidates:
                        raise TunnelRequestError(f'当前账号没有满足显存要求（≥ {min_vram:g} GB）的可用 GPU', kind='http')
                self._save(candidate_gpus=candidates, colab_account=aid, session_start_balance=available.get('balance'))

                baseline_rows = await self._assignments(account_id=aid)
                baseline_endpoints = {
                    a.get('endpoint') for a in baseline_rows if isinstance(a, dict) and a.get('endpoint')
                }
                self._save(baseline_endpoints=sorted(baseline_endpoints))
                start_balance = available.get('balance')

                assigned = None
                target_gpu = candidates[0]
                retry_max = max(0, policy['retry_max'])
                retry_interval = max(0.0, policy['retry_interval'])

                for attempt in range(retry_max + 1):
                    target_gpu = candidates[attempt % len(candidates)]
                    request_id = str(uuid.uuid4())
                    params = {'nbh': request_id.replace('-', '_').ljust(44, '.')}
                    if target_gpu != 'CPU':
                        params.update(variant='GPU', accelerator=target_gpu)
                    if cfg.get('high_ram') and target_gpu not in HIGH_RAM_FIXED_GPUS:
                        params['shape'] = 'hm'
                    self._save(
                        gpu=target_gpu,
                        current_target_gpu=target_gpu,
                        retry_attempt=attempt,
                        next_retry_at=None,
                        request_id=request_id,
                        assign_params=params,
                        session_start_balance=available.get('balance'),
                        colab_account=aid,
                    )
                    if attempt == 0:
                        await self._event('allocating', f'正在申请大模型 Colab 运行时（{target_gpu}）')
                    else:
                        await self._event('allocating', f'第 {attempt + 1}/{retry_max + 1} 次尝试申请 {target_gpu} 运行时')

                    post_inflight = False
                    try:
                        first = await self._tun('GET', '/tun/m/assign', params, account_id=aid)
                        if isinstance(first, dict) and first.get('endpoint'):
                            assigned = first
                        else:
                            if not isinstance(first, dict) or not first.get('token'):
                                raise _classify_assign_payload(first, is_post=False)
                            post_inflight = True
                            self._save(state='allocation_unknown')
                            assigned = await self._tun(
                                'POST',
                                '/tun/m/assign',
                                params,
                                {'X-Goog-Colab-Token': first['token']},
                                account_id=aid,
                            )
                            if not isinstance(assigned, dict) or not assigned.get('endpoint'):
                                raise _classify_assign_payload(assigned, is_post=True)
                            post_inflight = False
                        break
                    except TunnelRequestError as exc:
                        if post_inflight or exc.kind in {'capacity', 'network'}:
                            try:
                                live_rows = await self._assignments(account_id=aid)
                            except AdapterError:
                                live_rows = None
                            if live_rows is None:
                                if post_inflight:
                                    raise TunnelRequestError(
                                        '分配请求后无法连接 Colab 对账接口，运行状态未知，请人工核对后再试',
                                        kind='unknown',
                                    ) from exc
                            else:
                                protected = self._protected_endpoint_set()
                                new_rows = [
                                    a for a in live_rows
                                    if isinstance(a, dict)
                                    and a.get('endpoint')
                                    and a.get('endpoint') not in baseline_endpoints
                                    and a.get('endpoint') not in protected
                                ]
                                if new_rows:
                                    matched_new = new_rows[0]
                                    proxy_info = matched_new.get('runtimeProxyInfo') or {}
                                    if proxy_info.get('url') and proxy_info.get('token'):
                                        assigned = matched_new
                                        post_inflight = False
                                        self._save(state='allocating', current_target_gpu=target_gpu)
                                        await self._event(
                                            'allocating',
                                            f'远端对账发现已分配的 LLM 实例（{matched_new.get("endpoint")}），直接接管',
                                        )
                                        break
                                    raise TunnelRequestError(
                                        '远端对账发现未完整就绪的 LLM 实例句柄，请人工核对后再试',
                                        kind='unknown',
                                    ) from exc
                                post_inflight = False

                        if exc.kind in {'auth', 'rate_limit', 'quota', 'http', 'unknown'}:
                            raise
                        if attempt >= retry_max:
                            raise TunnelRequestError(
                                f'{target_gpu} 暂无空闲算力（已尝试 {retry_max + 1} 次均未成功）：{exc}',
                                status_code=exc.status_code,
                                payload=exc.payload,
                                kind=exc.kind,
                            ) from exc

                        jitter = float(self._jitter_fn(0.0, 2.0)) if retry_interval > 0 else 0.0
                        delay = max(0.0, retry_interval + jitter)
                        next_gpu = candidates[(attempt + 1) % len(candidates)]
                        next_at = time.time() + delay
                        msg = (
                            f'{target_gpu} 暂无空闲算力，{int(round(delay))} 秒后进行第 '
                            f'{attempt + 2}/{retry_max + 1} 次自动抢卡（目标：{next_gpu}）'
                        )
                        self._save(
                            state='waiting_for_capacity',
                            retry_attempt=attempt + 1,
                            next_retry_at=next_at,
                            current_target_gpu=next_gpu,
                            error=None,
                        )
                        await self._event('waiting_for_capacity', msg)
                        await self._sleep(delay)

                self._save(next_retry_at=None, current_target_gpu=target_gpu)
                self._proxy(assigned)
                if self.cu_ledger is not None:
                    self.cu_ledger.bind_endpoint(
                        self.scope,
                        assigned['endpoint'],
                        gpu=target_gpu,
                        model=cfg['model_alias'],
                        account_id=aid,
                        start_balance=start_balance,
                    )

                engine = str(cfg.get('engine') or 'llama_cpp').strip().lower()
                engine_label = 'NInfer' if engine == 'ninfer' else 'llama.cpp'
                bin_label = 'ninfer-serve' if engine == 'ninfer' else 'llama-server (CUDA 12.8)'
                await self._event('bootstrapping', f'大模型运行时已分配，正在准备 {engine_label} CUDA 环境')
                code = (ROOT / 'colab' / 'llm_bootstrap.py').read_text(encoding='utf-8')
                stage_messages = {
                    'binary': ('downloading_binary', f'正在安装或校验 {bin_label}'),
                    'model': ('downloading_model', f'正在拉取模型权重：{PurePosixPath(cfg["filename"]).name}'),
                    'starting': ('starting_llm', f'正在加载 {cfg["model_alias"]} 至显存并启动 OpenAI API'),
                }

                async def _on_stdout_line(line: str):
                    if line.startswith('LLM_STAGE:'):
                        stage_key = line[len('LLM_STAGE:'):].strip()
                        if stage_key in stage_messages:
                            st_name, st_msg = stage_messages[stage_key]
                            await self._event(st_name, st_msg)

                boot_cfg = await self._build_boot_config(cfg)
                result = await self.execute(
                    code + '\nbootstrap_llm(' + repr(boot_cfg) + ')',
                    timeout=1800,
                    on_line=_on_stdout_line,
                )
                if result.get('executionError'):
                    err = result['executionError']
                    detail = f"{err.get('name', 'Error')}: {err.get('value', '')}".strip(': ')
                    raise AdapterError(f'大模型服务启动失败：{detail or "请检查启动日志"}')

                ready_line = next((v for v in result['stdout'].splitlines() if v.startswith('LLM_READY:')), None)
                if not ready_line:
                    raise AdapterError(f'{bin_label} 就绪信号缺失，请检查启动日志')
                ready_info = json.loads(ready_line[len('LLM_READY:'):])
                mem_patch = {}
                try:
                    used, total = str(ready_info.get('memory') or '').splitlines()[0].split(',')
                    mem_patch.update(memory_used=int(used.strip()) * 1024**2, memory_total=int(total.strip()) * 1024**2)
                except (ValueError, IndexError):
                    pass

                ready_ts = time.time()
                self.last_activity = ready_ts
                self._health_failures = 0
                self._save(
                    engine=ready_info.get('engine') or engine,
                    actual_gpu=ready_info.get('gpu') or target_gpu,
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
                    **mem_patch,
                )
                try:
                    await asyncio.wait_for(self.quota(force=True), timeout=8)
                except Exception:
                    pass
                await self._event('ready', f'大模型 {cfg["model_alias"]} 已就绪（OpenAI API 可用）')
                self._schedule_prewarm()
                return self._public()
            except BaseException as exc:
                state = 'allocation_unknown' if (post_inflight and not self.handle.get('endpoint')) else 'error'
                if self.cu_ledger is not None and not self.handle.get('endpoint') and not post_inflight:
                    try:
                        self.cu_ledger.end_session(self.scope, reason='cancelled' if isinstance(exc, asyncio.CancelledError) else 'failed')
                    except Exception as ledger_exc:
                        log.warning('Failed to end LLM CU session on start failure: %s', ledger_exc)
                self._save(
                    next_retry_at=None,
                    error='启动被取消' if isinstance(exc, asyncio.CancelledError) else str(exc) if isinstance(exc, AdapterError) else '大模型启动失败，请检查连接与日志',
                )
                await self._event(state, self.handle['error'])
                raise
            finally:
                self._starting_task = None

    async def restart_server(self):
        async with self.lifecycle_lock:
            if not self.handle.get('endpoint'):
                raise AdapterError('大模型 GPU 尚未启动')
            cfg = dict(self._active_config())
            engine = str(cfg.get('engine') or 'llama_cpp').strip().lower()
            bin_label = 'ninfer-serve' if engine == 'ninfer' else 'llama-server'
            await self._event('starting_llm', f'重启 {bin_label} 服务，保留 GPU 与已缓存权重')
            code = (ROOT / 'colab' / 'llm_bootstrap.py').read_text(encoding='utf-8')
            boot_cfg = await self._build_boot_config(cfg)
            result = await self.execute(code + '\nrestart_llm(' + repr(boot_cfg) + ')', timeout=600)
            if result.get('executionError'):
                err = result['executionError']
                detail = f"{err.get('name', 'Error')}: {err.get('value', '')}".strip(': ')
                msg = f'{bin_label} 重启失败：{detail}' if detail else f'{bin_label} 重启失败'
                await self._event('error', msg)
                raise AdapterError(msg)
            ready_line = next((v for v in result['stdout'].splitlines() if v.startswith('LLM_READY:')), None)
            if not ready_line:
                msg = f'{bin_label} 重启完成但未返回就绪信号，请检查启动日志'
                await self._event('error', msg)
                raise AdapterError(msg)
            ready_info = json.loads(ready_line[len('LLM_READY:'):])
            mem_patch = {}
            if ready_info.get('gpu'):
                mem_patch['actual_gpu'] = ready_info['gpu']
            try:
                used, total = str(ready_info.get('memory') or '').splitlines()[0].split(',')
                mem_patch.update(memory_used=int(used.strip()) * 1024**2, memory_total=int(total.strip()) * 1024**2)
            except (ValueError, IndexError):
                pass
            ready_ts = time.time()
            self.last_activity = ready_ts
            self._health_failures = 0
            self._save(
                engine=ready_info.get('engine') or engine,
                ready_at=ready_ts,
                last_activity=ready_ts,
                model_alias=cfg['model_alias'],
                repo_id=cfg['repo_id'],
                filename=cfg['filename'],
                loaded_models=ready_info.get('models') or [cfg['model_alias']],
                error=None,
                disconnected_at=None,
                stopped_at=None,
                stop_reason=None,
                stop_trigger=None,
                **mem_patch,
            )
            await self._event('ready', f'{bin_label} 重启完成，{cfg["model_alias"]} 已就绪')
            self._schedule_prewarm()
            return await self.status()

    async def reset(self):
        """Force reset LLM runtime state to off while protecting Draw and external instances."""
        async with self.lifecycle_lock:
            try:
                rows = await self._assignments()
            except Exception:
                rows = []
            owned = self.handle.get('endpoint')
            protected = self._protected_endpoint_set()
            baseline = set(self.handle.get('baseline_endpoints') or [])
            targets = []
            if owned:
                if owned not in protected and any(a.get('endpoint') == owned for a in rows):
                    targets = [owned]
            elif self.handle.get('state') == 'allocation_unknown' or 'baseline_endpoints' in self.handle:
                targets = [
                    a.get('endpoint') for a in rows
                    if a.get('endpoint') and a.get('endpoint') not in protected and a.get('endpoint') not in baseline
                ]
            for endpoint in targets:
                try:
                    path = '/tun/m/unassign/' + quote(endpoint, safe='')
                    c = await self._tun('GET', path)
                    if c.get('token'):
                        await self._tun('POST', path, headers={'X-Goog-Colab-Token': c['token']})
                except Exception:
                    pass
            if self.cu_ledger is not None:
                self.cu_ledger.end_session(self.scope, reason='manual_reset')
            prev_logs = list(self.handle.get('logs') or [])[-180:]
            self.handle = {
                'state': 'off',
                'stopped_at': time.time(),
                'stop_reason': '手动复位大模型状态并清理残留实例',
                'stop_trigger': 'manual_reset',
                'logs': prev_logs,
            }
            self._adopted_config = None
            self._health_failures = 0
            self._control_kernel_id = None
            self._kernel_verified_at = 0.0
            await self._close_proxy_pool()
            await self._event('off', '已完成大模型状态复位与残留清理')
            return self._public()

    async def stop(self, *, reason=None, trigger='manual', require_ready=False):
        if require_ready and self.handle.get('state') != 'ready':
            return self._public()
        starting = self._starting_task
        if starting and starting is not asyncio.current_task() and not starting.done():
            starting.cancel()
            await asyncio.gather(starting, return_exceptions=True)
        async with self.lifecycle_lock:
            if require_ready and self.handle.get('state') != 'ready':
                return self._public()
            reason_text = reason or ('空闲超时自动关机' if trigger == 'idle_watchdog' else '手动关机')
            endpoint = self.handle.get('endpoint')
            protected = self._protected_endpoint_set()
            baseline = set(self.handle.get('baseline_endpoints') or [])
            if not endpoint:
                if self.handle.get('state') == 'allocation_unknown':
                    try:
                        rows = await self._assignments()
                    except Exception:
                        rows = []
                    orphan_rows = [
                        a for a in rows
                        if a.get('endpoint') and a.get('endpoint') not in protected and a.get('endpoint') not in baseline
                    ]
                    if not orphan_rows:
                        if self.cu_ledger is not None:
                            self.cu_ledger.end_session(self.scope, reason=trigger)
                        prev_logs = list(self.handle.get('logs') or [])[-180:]
                        self.handle = {
                            'state': 'off',
                            'stopped_at': time.time(),
                            'stop_reason': reason_text,
                            'stop_trigger': trigger,
                            'logs': prev_logs,
                        }
                        self._adopted_config = None
                        await self._event('off', '已确认无大模型残留实例，状态已复位')
                        return self._public()
                    raise AdapterError('分配结果未知，请先复位核对再关闭')
                if self.cu_ledger is not None:
                    self.cu_ledger.end_session(self.scope, reason=trigger)
                self._adopted_config = None
                if self.handle.get('state') != 'off':
                    prev_logs = list(self.handle.get('logs') or [])[-180:]
                    self.handle = {
                        'state': 'off',
                        'stopped_at': time.time(),
                        'stop_reason': reason_text,
                        'stop_trigger': trigger,
                        'logs': prev_logs,
                    }
                    await self._event('off', f'已停止大模型运行时（{reason_text}）')
                else:
                    await self._event('off')
                return self._public()

            log.info('Stopping LLM runtime %s (trigger=%s, reason=%s)', endpoint, trigger, reason_text)
            await self._event('stopping', f'正在关闭大模型 Colab 运行时（{reason_text}）')
            rows = await self._assignments()
            if endpoint not in protected and any(a.get('endpoint') == endpoint for a in rows):
                path = '/tun/m/unassign/' + quote(endpoint, safe='')
                confirmation = await self._tun('GET', path)
                if not confirmation.get('token'):
                    raise AdapterError('Colab未返回释放确认令牌')
                await self._tun('POST', path, headers={'X-Goog-Colab-Token': confirmation['token']})
                if any(a.get('endpoint') == endpoint for a in await self._assignments()):
                    raise AdapterError('Colab尚未确认释放，保留句柄，请重试关闭')
            if self.cu_ledger is not None:
                self.cu_ledger.end_session(self.scope, reason=trigger)
            prev_logs = list(self.handle.get('logs') or [])[-180:]
            self.handle = {
                'state': 'off',
                'stopped_at': time.time(),
                'stop_reason': reason_text,
                'stop_trigger': trigger,
                'logs': prev_logs,
            }
            self._adopted_config = None
            self._health_failures = 0
            self._control_kernel_id = None
            self._kernel_verified_at = 0.0
            await self._close_proxy_pool()
            await self._event('off', f'大模型 Colab 运行时已确认释放（{reason_text}）')
            try:
                await asyncio.wait_for(self.quota(force=True), timeout=8)
            except Exception:
                pass
            return await self.status()

    async def status(self) -> dict:
        if self.handle.get('endpoint') and time.monotonic() - self._status_checked > 15 and not self._status_lock.locked():
            async with self._status_lock:
                ep = self.handle.get('endpoint')
                if ep:
                    self._status_checked = time.monotonic()
                    try:
                        rows = await self._assignments()
                        if self.handle.get('endpoint') != ep:
                            return self._public()
                        matched = next((a for a in rows if a.get('endpoint') == ep), None)
                        if not matched:
                            if self.handle.get('endpoint') != ep:
                                return self._public()
                            if self._mark_disconnected('Colab LLM 运行时已回收或释放'):
                                await self._event('disconnected', 'Colab LLM 运行时已回收或释放')
                        else:
                            if self.handle.get('endpoint') != ep:
                                return self._public()
                            self._proxy(matched)
                            if self.handle.get('state') in {'ready', 'disconnected', 'error'} and not self.kernel_lock.locked() and time.monotonic() - self._health_checked > 30:
                                self._health_checked = time.monotonic()
                                try:
                                    code = (
                                        "import requests,json,subprocess\n"
                                        "_ok=False;_models=[]\n"
                                        "try:\n"
                                        " _r=requests.get('http://127.0.0.1:18080/health',timeout=4)\n"
                                        " _ok=(_r.status_code==200)\n"
                                        " if _ok:\n"
                                        "  _mr=requests.get('http://127.0.0.1:18080/v1/models',timeout=4)\n"
                                        "  if _mr.status_code==200: _models=[m.get('id') for m in (_mr.json().get('data') or []) if m.get('id')]\n"
                                        "except Exception: pass\n"
                                        "print('LLM_HEALTH:'+json.dumps({'ok':_ok,'models':_models,'memory':subprocess.getoutput('nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits')}))"
                                    )
                                    result = await self.execute(code, timeout=20, activity=False)
                                    if self.handle.get('endpoint') != ep:
                                        return self._public()
                                    line = next((x[len('LLM_HEALTH:'):] for x in result['stdout'].splitlines() if x.startswith('LLM_HEALTH:')), None)
                                    health = json.loads(line) if line and not result.get('executionError') else {}
                                    if health.get('ok'):
                                        self._health_failures = 0
                                    active_cfg = self._active_config()
                                    alias = self.handle.get('model_alias') or active_cfg.get('model_alias')
                                    bin_label = 'ninfer-serve' if (self.handle.get('engine') or active_cfg.get('engine')) == 'ninfer' else 'llama-server'
                                    patch = {
                                        'state': 'ready' if health.get('ok') else 'error',
                                        'error': None if health.get('ok') else f'{bin_label} 不可用，可尝试重启服务',
                                        'message': f'大模型 {alias} 已就绪（OpenAI API 可用）' if health.get('ok') else f'{bin_label} 不可用，可尝试重启服务',
                                        'disconnected_at': None,
                                    }
                                    if health.get('models'):
                                        patch['loaded_models'] = health['models']
                                    if health.get('ok') and (self.handle.get('state') != 'ready' or not self.handle.get('ready_at')):
                                        recovered_at = float(self.handle.get('ready_at') or self.touch_activity(persist=False))
                                        patch['ready_at'] = recovered_at
                                        patch['last_activity'] = max(float(self.handle.get('last_activity') or 0.0), recovered_at)
                                        self.last_activity = patch['last_activity']
                                    try:
                                        used, total = health['memory'].splitlines()[0].split(',')
                                        patch.update(memory_used=int(used.strip()) * 1024**2, memory_total=int(total.strip()) * 1024**2)
                                    except (KeyError, ValueError, IndexError):
                                        pass
                                    if self.handle.get('endpoint') != ep:
                                        return self._public()
                                    self._save(**patch)
                                except AdapterError as exc:
                                    if self.handle.get('endpoint') != ep:
                                        return self._public()
                                    self._health_failures += 1
                                    log.warning('LLM Jupyter health check failed (%d): %s', self._health_failures, exc)
                                    if self.handle.get('state') == 'ready' and self._health_failures < 2:
                                        self._health_checked = time.monotonic() - 20
                                    else:
                                        if self.handle.get('endpoint') != ep:
                                            return self._public()
                                        if self._mark_disconnected('LLM Jupyter 控制通道不可达'):
                                            await self._event('disconnected', 'LLM Jupyter 控制通道不可达')
                    except AdapterError as exc:
                        if self.handle.get('endpoint') != ep:
                            return self._public()
                        if self._mark_disconnected(str(exc)):
                            await self._event('disconnected', str(exc))

        aid = self._effective_account_id()
        same_quota_account = self._quota is not None and (self._quota.get('account_id') in (None, aid))
        if self.oauth.path_for(aid).is_file() and (not same_quota_account or time.monotonic() - self._quota_checked > 60) and not self._quota_lock.locked():
            try:
                await asyncio.wait_for(self.quota(), timeout=8)
            except Exception:
                pass

        h = self.handle
        result = self._public()
        end_ts = float(h['disconnected_at']) if h.get('state') == 'disconnected' and h.get('disconnected_at') else time.time()
        uptime = max(0, end_ts - float(h.get('started_at') or end_ts)) if h.get('endpoint') else 0
        result['uptime'] = uptime
        result['last_activity'] = self.last_activity
        quota = dict(self._quota) if (self._quota and self._quota.get('account_id') in (None, aid)) else None
        result['quota'] = quota
        result['session_start_balance'] = h.get('session_start_balance')

        if self.cu_ledger is not None:
            scope_cu = self.cu_ledger.scope_metrics(self.scope)
            ledger_summary = self.cu_ledger.summary(account_id=aid)
            result['cu_scope'] = self.scope
            result['cu_breakdown'] = ledger_summary['scopes']
            result['total_cu_used'] = scope_cu.get('total_cu_used')
            result['rate_hourly'] = scope_cu.get('rate_hourly')
            result['shared_account'] = scope_cu.get('shared_account')
            if scope_cu.get('active') and h.get('endpoint'):
                result['session_cu_actual'] = scope_cu.get('session_cu_actual')
                result['session_cu_estimated'] = scope_cu.get('session_cu_estimated')
                result['session_cu_used'] = scope_cu.get('session_cu_used')
            else:
                result['session_cu_actual'] = None
                result['session_cu_estimated'] = None
                result['session_cu_used'] = None
        else:
            result['session_cu_actual'] = None
            result['session_cu_estimated'] = None
            result['session_cu_used'] = None
        return result

    async def read_server_logs(self, lines: int = 120) -> str:
        if not self.handle.get('endpoint'):
            return ''
        n = max(1, int(lines or 120))
        prefer_ninfer = str(self.handle.get('engine') or (self._active_config() or {}).get('engine') or '').strip().lower() == 'ninfer'
        tail_code = (
            "import json\n"
            "from pathlib import Path\n"
            "_root=Path('/content/DrawingStudioLLM')\n"
            "_cands=[_root/'ninfer-serve.log', _root/'llama-server.log']\n"
            "if not " + repr(prefer_ninfer) + ":\n"
            " _cands=[_root/'llama-server.log', _root/'ninfer-serve.log']\n"
            "_sf=_root/'process.json'\n"
            "if _sf.is_file():\n"
            " try:\n"
            "  _eng=str(json.loads(_sf.read_text(encoding='utf-8')).get('engine') or '')\n"
            "  if _eng=='ninfer': _cands=[_root/'ninfer-serve.log', _root/'llama-server.log']\n"
            "  elif _eng: _cands=[_root/'llama-server.log', _root/'ninfer-serve.log']\n"
            " except Exception: pass\n"
            "_ex=[p for p in _cands if p.is_file()]\n"
            "_p=_ex[0] if _ex else _cands[0]\n"
            "print('\\n'.join(_p.read_text(encoding='utf-8',errors='replace').splitlines()[-" + str(n) + ":]) if _p.is_file() else '')\n"
        )
        if self.handle.get('state') == 'ready' and self.handle.get('proxy_url') and self.handle.get('proxy_token'):
            url = self.handle['proxy_url']
            token = self.handle['proxy_token']
            slot = None
            async with self._proxy_pool_lock:
                for idx in range(len(self._proxy_idle) - 1, -1, -1):
                    cand = self._proxy_idle[idx]
                    if isinstance(cand, dict) and _ws_is_open(cand.get('ws')) and cand.get('url') == url and cand.get('token') == token:
                        slot = self._proxy_idle.pop(idx)
                        break
            if slot is not None:
                healthy = False
                try:
                    res = await self._run_proxy_cell_slot(slot, url, token, tail_code, timeout=45.0)
                    healthy = res.get('executionError') is None
                    return res.get('stdout', '')
                except Exception:
                    healthy = False
                finally:
                    await asyncio.shield(self._release_proxy_slot(slot, healthy=healthy, url=url, token=token))
        res = await self.execute(tail_code, timeout=45, activity=False, interrupt_on_timeout=False)
        return res.get('stdout', '')

    async def execute(self, code: str, timeout=120, *, activity=True, interrupt_on_timeout=True, on_line=None):
        async with self.kernel_lock:
            if activity:
                self.touch_activity(persist=False)
            url, token = await self._connection()
            params = {'colab-runtime-proxy-token': token, 'authuser': '0'}
            headers = {'X-Colab-Client-Agent': 'colab-cli', 'X-Colab-Runtime-Proxy-Token': token}
            kernel = self._control_kernel_id
            sent = False
            try:
                async def _discover_kernel(current_kernel):
                    async with httpx.AsyncClient(timeout=30) as client:
                        if current_kernel:
                            r = await client.get(url + '/api/kernels/' + quote(current_kernel, safe=''), params=params, headers=headers)
                            if r.status_code == 404:
                                current_kernel = None
                            elif r.status_code != 200:
                                raise AdapterError(f'内核查询失败（HTTP {r.status_code}）')
                        if not current_kernel:
                            r = await client.get(url + '/api/kernels', params=params, headers=headers)
                            if r.status_code != 200:
                                raise AdapterError(f'内核列表失败（HTTP {r.status_code}）')
                            kernels = [k for k in r.json() if k.get('id') not in self._proxy_all]
                            if kernels:
                                current_kernel = kernels[0]['id']
                            else:
                                r = await client.post(url + '/api/kernels', json={'name': 'python3'}, params=params, headers=headers)
                                if r.status_code not in (200, 201):
                                    raise AdapterError(f'创建内核失败（HTTP {r.status_code}）')
                                current_kernel = r.json()['id']
                            self._control_kernel_id = current_kernel
                            self._save(kernel_id=current_kernel)
                    return current_kernel

                now_m = time.monotonic()
                used_cached = bool(kernel and (now_m - self._kernel_verified_at) < 60.0)
                if not used_cached:
                    kernel = await _discover_kernel(kernel)

                session, msgid = uuid.uuid4().hex, uuid.uuid4().hex
                message = {
                    'header': {
                        'msg_id': msgid, 'session': session, 'username': 'drawing-studio-llm',
                        'date': datetime.now(timezone.utc).isoformat(), 'msg_type': 'execute_request', 'version': '5.3',
                    },
                    'parent_header': {}, 'metadata': {}, 'channel': 'shell',
                    'content': {
                        'code': code, 'silent': False, 'store_history': False, 'user_expressions': {},
                        'allow_stdin': False, 'stop_on_error': True,
                    },
                }

                def _ws_url(kid):
                    return url.replace('https://', 'wss://', 1).replace('http://', 'ws://', 1) + '/api/kernels/' + quote(kid, safe='') + '/channels?' + urlencode({**params, 'session_id': session})

                stdout, stderr, error, reply, idle = [], [], None, False, False
                line_buf = ''

                async def _run_ws(kid):
                    nonlocal error, reply, idle, sent, line_buf
                    async with connect(_ws_url(kid), additional_headers=headers, open_timeout=30, max_size=None) as ws:
                        self._control_kernel_id = kid
                        self._kernel_verified_at = time.monotonic()
                        sent = True
                        await ws.send(_pack(message))
                        async for raw in ws:
                            m = _unpack(raw)
                            if (m.get('parent_header') or {}).get('msg_id') != msgid:
                                continue
                            kind, c = (m.get('header') or {}).get('msg_type'), m.get('content') or {}
                            if kind == 'stream':
                                text = c.get('text', '')
                                if c.get('name') == 'stderr':
                                    stderr.append(text)
                                else:
                                    stdout.append(text)
                                    if on_line is not None and text:
                                        line_buf += text
                                        while '\n' in line_buf:
                                            ln, line_buf = line_buf.split('\n', 1)
                                            res_cb = on_line(ln.rstrip('\r'))
                                            if inspect.isawaitable(res_cb):
                                                await res_cb
                            elif kind in ('execute_result', 'display_data'):
                                stdout.append(str(c.get('data', {}).get('text/plain', '')) + '\n')
                            elif kind == 'error':
                                error = {'name': c.get('ename'), 'value': c.get('evalue')}
                            elif kind == 'execute_reply':
                                reply = True
                                if c.get('status') == 'error':
                                    error = {'name': c.get('ename'), 'value': c.get('evalue')}
                                elif c.get('status') not in {'ok'}:
                                    error = {'name': 'ExecutionAborted', 'value': c.get('status')}
                            elif kind == 'status' and c.get('execution_state') == 'idle':
                                idle = True
                            if reply and idle:
                                break

                async with asyncio.timeout(timeout):
                    try:
                        await _run_ws(kernel)
                    except Exception:
                        self._kernel_verified_at = 0.0
                        if sent or not used_cached:
                            raise
                        kernel = await _discover_kernel(None)
                        await _run_ws(kernel)
                if not (reply and idle):
                    self._kernel_verified_at = 0.0
                    raise AdapterError('Jupyter连接提前关闭，执行结果未知')
                return {'stdout': ''.join(stdout), 'stderr': ''.join(stderr), 'executionError': error}
            except (TimeoutError, asyncio.CancelledError) as exc:
                self._kernel_verified_at = 0.0
                if interrupt_on_timeout and kernel:
                    try:
                        async with httpx.AsyncClient(timeout=10) as client:
                            await client.post(url + '/api/kernels/' + quote(kernel, safe='') + '/interrupt', params=params, headers=headers)
                    except httpx.HTTPError:
                        pass
                if isinstance(exc, asyncio.CancelledError):
                    raise
                msg = 'Jupyter执行超时，已请求中断；不会自动重放代码' if interrupt_on_timeout else 'Jupyter控制通道超时，远端结果未知'
                raise AdapterError(msg) from None
            except AdapterError:
                self._kernel_verified_at = 0.0
                raise
            except Exception as exc:
                self._kernel_verified_at = 0.0
                raise AdapterError(f'Jupyter通道失败（{type(exc).__name__}）') from None


__all__ = [
    'DEFAULT_COLAB_ACCOUNT_ID',
    'DEFAULT_LLM_CONFIG',
    'GPU_VRAM_GB',
    'HIGH_RAM_FIXED_GPUS',
    'HTTP_PROXY_CODE',
    'LLM_PRESETS',
    'LlmRuntime',
    'MAX_PROXY_KERNELS',
    'NINFER_PROFILE_REQUIRED_GPU',
    'PAYLOAD_ZLIB_MIN_BYTES',
    'PROXY_KERNEL_VERIFIED_TTL',
    'REMOTE_PAYLOAD_CHUNK_BYTES',
    'REMOTE_PAYLOAD_THRESHOLD_BYTES',
    'REPO_ID_RE',
    'SSE_KEEPALIVE_INTERVAL',
    'STREAM_PROXY_CODE',
    'STREAM_QUEUE_MAXSIZE',
    '_StreamBody',
    '_encode_proxy_payload',
    '_pack',
    '_slot_kid',
    '_unpack',
    '_ws_is_open',
    'build_llm_boot_config',
    'connect',
    'normalize_llm_config',
    'public_llm_config',
    'validate_hf_repo_id',
    'validate_ninfer_gpu_compatibility',
    'validate_safe_relpath',
]
