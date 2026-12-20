"""Drawing runtime lifecycle, unified GpuLease switching, CU accounting, and ComfyUI proxy routes."""
from __future__ import annotations

import asyncio
import json
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse

from ..gpu_lease import LeaseConflictError
from ..runtime import AdapterError
from . import studio

router = APIRouter()

_INCOMPAT_ERROR_MARKERS = ('仅兼容', '不兼容', '无法识别', '缺少有效 GPU', '不支持', '未知的 NInfer')


def cu_budget_guard_response(m=None, *, now: float | None = None) -> JSONResponse | None:
    """Return HTTP 402 JSONResponse when CU budget guard is exceeded and configured to block new jobs."""
    mod = m if m is not None else studio()
    get_ledger = getattr(mod, '_get_cu_ledger', None)
    if not callable(get_ledger):
        return None
    ledger = get_ledger()
    if ledger is None or not hasattr(ledger, 'should_block_new_jobs'):
        return None
    blocked, status = ledger.should_block_new_jobs(now=now)
    if not blocked:
        return None
    reason = status.get('exceeded_reason') or '已超过预设 CU 预算上限'
    suggestion = '请前往「机器与额度 → CU 预算硬熔断」调高上限、切换为“仅预警”或关闭预算熔断后重试。'
    message = f'CU 预算硬熔断已拦截新任务：{reason}。{suggestion}'
    return JSONResponse(
        {
            'code': 'cu_budget_exceeded',
            'detail': message,
            'error': {
                'code': 'cu_budget_exceeded',
                'type': 'budget_exceeded_error',
                'message': message,
            },
            'session_used_cu': status.get('session_used_cu'),
            'session_limit_cu': status.get('session_limit_cu'),
            'daily_used_cu': status.get('daily_used_cu'),
            'daily_limit_cu': status.get('daily_limit_cu'),
            'action': status.get('action'),
            'exceeded_reason': reason,
            'suggestion': suggestion,
            'budget': status,
        },
        status_code=402,
    )


async def perform_gpu_switch(target: str, options: dict | None = None) -> dict:
    """Execute unified same-GPU workload switch ('image' <-> 'llm') via GpuLeaseManager."""
    m = studio()
    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked
    dst = str(target or '').strip().lower()
    if dst == 'llm':
        src = 'image'
        m._get_llm_runtime()
    elif dst == 'image':
        src = 'llm'
        m._get_llm_runtime()
    else:
        raise HTTPException(400, 'target 仅支持 "llm" 或 "image"')

    manager = m._get_gpu_lease_manager()

    def _pre_check():
        if src == 'image' and m._has_active_gpu_work():
            raise LeaseConflictError('绘图侧当前有进行中的生成任务、模型同步或 Colab 模型下载，请等待完成或取消后再同卡切换')
        if src == 'llm' and hasattr(m, '_has_active_colab_downloads') and m._has_active_colab_downloads(scope='llm'):
            raise LeaseConflictError('大模型侧当前有进行中的 Colab 模型直传下载任务，请等待完成或取消后再同卡切换')

    def _on_committed(lease, from_scope, to_scope):
        if from_scope == 'image':
            m._reset_gpu_model_states(reason='gpu_switch_to_llm', new_endpoint='')
            m._invalidate_task_caches()
        elif to_scope == 'image':
            # Conservatively reset GPU model cache state to Drive when switching back to Drawing.
            m._reset_gpu_model_states(reason='gpu_switch_to_image', new_endpoint=lease.endpoint)
            m._invalidate_task_caches()

    try:
        return await manager.switch(
            src,
            dst,
            options=options or {},
            pre_check=_pre_check,
            on_committed=_on_committed,
            spawn_fn=m.spawn,
        )
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except AdapterError as exc:
        msg = str(exc)
        status = 400 if any(tok in msg for tok in _INCOMPAT_ERROR_MARKERS) else 409
        raise HTTPException(status, msg) from None


@router.get('/api/runtime')
async def runtime_status():
    m = studio()
    state = await m.runtime.status()
    state['queue_count'] = (
        m.db.active_task_count()
        if hasattr(m.db, 'active_task_count')
        else len([t for t in m.db.list('tasks') if t['status'] in {'queued', 'running'}])
    )
    state['comfy_url'] = '/comfy/' if state.get('state') == 'ready' else None
    return state


@router.get('/api/runtime/gpus')
async def gpu_list(account_id: str | None = None):
    return await studio().runtime.gpus(account_id=account_id)


@router.get('/api/runtime/logs')
async def runtime_logs():
    return (await studio().runtime.status()).get('logs', [])


@router.post('/api/runtime/start', status_code=202)
async def start_runtime(request: Request):
    from ..runtime import HIGH_RAM_FIXED_GPUS, normalize_colab_account_id

    m = studio()
    try:
        m._get_gpu_lease_manager().ensure_not_switching('启动绘图机器')
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None

    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked

    body = await request.json()
    gpu, mode = body.get('gpu', 'G4'), body.get('mode', m.settings().get('mode', 'temporary'))
    raw_account = body.get('account_id') or body.get('colab_account')
    account_id = None
    if raw_account is not None and str(raw_account).strip() != '':
        try:
            account_id = normalize_colab_account_id(raw_account)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    raw_high_ram = body.get('high_ram')
    high_ram = bool(raw_high_ram) if raw_high_ram is not None else None
    policy_kwargs = {
        'gpu_strategy': body.get('gpu_strategy', 'single'),
        'fallback_gpus': body.get('fallback_gpus'),
        'min_vram_gb': body.get('min_vram_gb', 0),
        'auto_retry': body.get('auto_retry'),
        'max_retries': body.get('max_retries'),
        'retry_interval': body.get('retry_interval'),
        'high_ram': high_ram,
    }
    try:
        m._get_gpu_lease_manager().ensure_not_switching('启动绘图机器')
        accepted = m.runtime.reserve_start(gpu, mode, account_id=account_id, **policy_kwargs)
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None
    settings_patch = {}
    if account_id is not None and account_id != (m.settings().get('active_colab_account') or 'default'):
        settings_patch['active_colab_account'] = account_id
        m.runtime._quota = None
        m.runtime._quota_checked = 0.0
    primary_upper = str(gpu or '').strip().upper()
    can_persist_high_ram = policy_kwargs['gpu_strategy'] == 'fallback' or primary_upper not in HIGH_RAM_FIXED_GPUS
    if high_ram is not None and can_persist_high_ram and bool(m.settings().get('high_ram')) != high_ram:
        settings_patch['high_ram'] = high_ram
    if settings_patch:
        m.db.save('settings', {'id': 'main', **settings_patch})
    m._reset_gpu_model_states(reason='runtime_starting', new_endpoint='')
    m.spawn(m.runtime.start(gpu, mode, reserved=True, account_id=account_id, **policy_kwargs))
    return accepted


@router.post('/api/runtime/stop')
async def stop_runtime():
    m = studio()
    try:
        m._get_gpu_lease_manager().ensure_not_switching('关闭绘图机器')
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    res = await m.runtime.stop(reason='手动关机', trigger='manual')
    m._reset_gpu_model_states(reason='manual_stop', new_endpoint='')
    m._invalidate_task_caches()
    return res


@router.post('/api/runtime/reset')
async def reset_runtime():
    m = studio()
    try:
        m._get_gpu_lease_manager().ensure_not_switching('复位绘图机器')
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    res = await m.runtime.reset()
    m._reset_gpu_model_states(reason='runtime_reset', new_endpoint='')
    m._invalidate_task_caches()
    return res


@router.post('/api/runtime/recover')
async def recover_runtime():
    m = studio()
    try:
        m._get_gpu_lease_manager().ensure_not_switching('恢复绘图机器')
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    res = await m.runtime.reset()
    m._reset_gpu_model_states(reason='runtime_recover', new_endpoint='')
    m._invalidate_task_caches()
    return res


@router.post('/api/runtime/restart')
async def restart_comfy():
    m = studio()
    try:
        m._get_gpu_lease_manager().ensure_not_switching('重启 ComfyUI')
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked
    res = await m.runtime.restart_comfy()
    m._invalidate_task_caches()
    return res


@router.get('/api/gpu/lease')
async def gpu_lease_status():
    return studio()._get_gpu_lease_manager().status_summary()


@router.post('/api/gpu/switch', status_code=202)
async def switch_gpu_workload(request: Request):
    raw = await request.body()
    body = json.loads(raw) if raw else {}
    if not isinstance(body, dict):
        raise HTTPException(400, '请求体必须是 JSON 对象')
    target = body.get('target')
    options = {k: v for k, v in body.items() if k != 'target'}
    return await perform_gpu_switch(target, options)


@router.post('/api/runtime/adopt-llm', status_code=202)
async def adopt_llm_runtime(request: Request):
    """Compatibility alias: switch active Colab GPU from LLM to Drawing (ComfyUI)."""
    raw = await request.body()
    body = json.loads(raw) if raw else {}
    if not isinstance(body, dict):
        raise HTTPException(400, '请求体必须是 JSON 对象')
    return await perform_gpu_switch('image', body)


@router.get('/api/cu/summary')
async def cu_summary():
    m = studio()
    ledger = m._get_cu_ledger()
    aid = m.settings().get('active_colab_account') or 'default'
    if m.runtime is not None:
        try:
            await asyncio.wait_for(m.runtime.quota(), timeout=6)
        except Exception:
            pass
        aid = m.runtime._effective_account_id()
    return ledger.summary(account_id=aid)


@router.post('/api/cu/reset-totals')
async def reset_cu_totals(request: Request):
    m = studio()
    raw = await request.body()
    body = json.loads(raw) if raw else {}
    scope = body.get('scope') if isinstance(body, dict) else None
    try:
        return m._get_cu_ledger().reset_totals(scope=scope)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get('/api/cu/budget')
async def get_cu_budget():
    return studio()._get_cu_ledger().budget_status()


@router.put('/api/cu/budget')
async def put_cu_budget(request: Request):
    m = studio()
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, '请求体必须是有效的 JSON') from None
    if not isinstance(body, dict):
        raise HTTPException(400, 'CU 预算配置必须是 JSON 对象')
    try:
        status = m._get_cu_ledger().update_budget(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    m.emit('cu_budget', status)
    return status


@router.api_route('/comfy/{path:path}', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])
async def comfy_proxy(path: str, request: Request):
    m = studio()
    norm_path = '/' + str(path or '').strip('/').lower()
    if request.method.upper() in {'POST', 'PUT', 'PATCH', 'DELETE'} and (
        norm_path.endswith('/prompt') or norm_path.endswith('/queue')
    ):
        blocked = cu_budget_guard_response(m)
        if blocked is not None:
            return blocked
    m._touch_runtime_activity()
    res = await m.comfy.proxy(path, request)
    m._touch_runtime_activity()
    return res


def _is_same_origin_websocket(websocket: WebSocket) -> bool:
    origin = (websocket.headers.get('origin') or '').strip()
    if not origin:
        return False
    parsed = urlsplit(origin)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return False
    origin_host = parsed.netloc.lower()
    candidates = set()
    for raw in (websocket.headers.get('x-forwarded-host'), websocket.headers.get('host'), websocket.url.netloc):
        if raw:
            val = raw.split(',')[0].strip().lower()
            if val:
                candidates.add(val)
    return origin_host in candidates


@router.websocket('/comfy/ws')
async def comfy_websocket(websocket: WebSocket):
    m = studio()
    try:
        identity = m.auth.check(websocket)
    except HTTPException:
        await websocket.close(code=4401)
        return
    if identity == 'session' and not _is_same_origin_websocket(websocket):
        await websocket.close(code=4403)
        return
    m._touch_runtime_activity()
    await m.comfy.websocket_proxy(websocket)
