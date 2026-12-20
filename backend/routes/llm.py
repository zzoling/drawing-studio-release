"""LLM runtime lifecycle, preset catalog, deploy script, and same-GPU adopt alias routes."""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request

from ..gpu_lease import LeaseConflictError
from . import studio
from .runtime import cu_budget_guard_response, perform_gpu_switch

router = APIRouter()


@router.get('/api/llm/presets')
async def llm_presets():
    from ..llm_runtime import DEFAULT_LLM_CONFIG, LLM_PRESETS, public_llm_config

    return {'presets': LLM_PRESETS, 'default_config': public_llm_config(DEFAULT_LLM_CONFIG)}


@router.get('/api/llm/runtime')
async def llm_runtime_status():
    return await studio()._get_llm_runtime().status()


@router.get('/api/llm/runtime/gpus')
async def llm_gpu_list(account_id: str | None = None):
    return await studio()._get_llm_runtime().gpus(account_id=account_id)


@router.get('/api/llm/runtime/logs')
async def llm_runtime_logs(lines: int = 120):
    rt = studio()._get_llm_runtime()
    st = await rt.status()
    server_log = ''
    if st.get('endpoint'):
        try:
            server_log = await rt.read_server_logs(lines=lines)
        except Exception:
            server_log = ''
    return {'logs': st.get('logs', []), 'server_log': server_log}


@router.patch('/api/llm/config')
async def update_llm_config(request: Request):
    body = await request.json()
    try:
        return {'ok': True, 'config': studio()._get_llm_runtime().update_config(body)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post('/api/llm/runtime/start', status_code=202)
async def start_llm_runtime(request: Request):
    m = studio()
    try:
        m._get_gpu_lease_manager().ensure_not_switching('启动大模型服务')
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked
    raw = await request.body()
    body = json.loads(raw) if raw else {}
    rt = m._get_llm_runtime()
    try:
        m._get_gpu_lease_manager().ensure_not_switching('启动大模型服务')
        accepted = rt.reserve_start(body)
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None
    m.spawn(rt.start(body, reserved=True))
    return accepted


@router.post('/api/llm/runtime/stop')
async def stop_llm_runtime():
    m = studio()
    try:
        m._get_gpu_lease_manager().ensure_not_switching('关闭大模型服务')
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    return await m._get_llm_runtime().stop(reason='手动关机', trigger='manual')


@router.post('/api/llm/runtime/reset')
async def reset_llm_runtime():
    m = studio()
    try:
        m._get_gpu_lease_manager().ensure_not_switching('复位大模型服务')
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    return await m._get_llm_runtime().reset()


@router.post('/api/llm/runtime/restart')
async def restart_llm_runtime():
    m = studio()
    try:
        m._get_gpu_lease_manager().ensure_not_switching('重启大模型服务')
    except LeaseConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked
    return await m._get_llm_runtime().restart_server()


@router.post('/api/llm/runtime/adopt-image', status_code=202)
async def adopt_image_runtime(request: Request):
    """Compatibility alias: switch active Colab GPU from Drawing (ComfyUI) to LLM."""
    raw = await request.body()
    body = json.loads(raw) if raw else {}
    if not isinstance(body, dict):
        raise HTTPException(400, '请求体必须是 JSON 对象')
    return await perform_gpu_switch('llm', body)


@router.get('/api/llm/deploy-script')
async def llm_deploy_script(request: Request, preset_id: str | None = None):
    from ..llm_runtime import normalize_llm_config, public_llm_config

    rt = studio()._get_llm_runtime()
    cur_cfg = rt.get_config()
    if preset_id:
        try:
            cur_cfg = public_llm_config(normalize_llm_config({'preset_id': preset_id}, rt._config))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    base_url = str(request.base_url).rstrip('/')
    pid = cur_cfg.get('preset_id') or 'custom'
    gpu = cur_cfg.get('gpu') or 'L4'
    ctx = cur_cfg.get('ctx_size') or 32768
    kv = cur_cfg.get('kv_cache_type') or 'q8_0'
    parallel = cur_cfg.get('parallel') or 2
    cli_parts = [
        'python3 ops/deploy_llm.py',
        f'--base-url "{base_url}"',
        f'--preset {pid}',
        f'--gpu {gpu}',
        f'--ctx {ctx}',
        f'--kv {kv}',
        f'--parallel {parallel}',
        '--mode persistent',
        '--auto-retry',
        '--smoke-test',
    ]
    if cur_cfg.get('high_ram'):
        cli_parts.append('--high-ram')
    if cur_cfg.get('hf_endpoint') == 'https://hf-mirror.com':
        cli_parts.append('--hf-mirror')
    sanitized_boot = {
        'engine': cur_cfg.get('engine') or 'llama_cpp',
        'ninfer_profile': cur_cfg.get('ninfer_profile') or 'l4_sm89',
        'repo_id': cur_cfg.get('repo_id'),
        'revision': cur_cfg.get('revision') or None,
        'filename': cur_cfg.get('filename'),
        'aux_filename': cur_cfg.get('aux_filename') or None,
        'mmproj_filename': cur_cfg.get('mmproj_filename') or None,
        'model_alias': cur_cfg.get('model_alias'),
        'ctx_size': ctx,
        'kv_cache_type': kv,
        'parallel': parallel,
        'gpu_layers': cur_cfg.get('gpu_layers', 999),
        'enable_thinking': cur_cfg.get('enable_thinking', True),
        'enable_vision': cur_cfg.get('enable_vision', False),
        'hf_endpoint': cur_cfg.get('hf_endpoint') or None,
        'hf_token': '<YOUR_HF_TOKEN>' if cur_cfg.get('has_hf_token') else None,
        'frp_enabled': bool(cur_cfg.get('frp_enabled')),
        'frp_server_addr': cur_cfg.get('frp_server_addr') or None,
        'frp_server_port': cur_cfg.get('frp_server_port') or 7000,
        'frp_remote_port': cur_cfg.get('frp_remote_port') or 7029,
        'frp_token': '<YOUR_FRP_TOKEN>' if cur_cfg.get('frp_enabled') else None,
    }
    colab_script = (
        '# 在 Colab Jupyter 内核中执行，需先将 colab/llm_bootstrap.py 置于工作目录\n'
        'from colab.llm_bootstrap import bootstrap_llm\n\n'
        f'config = {json.dumps(sanitized_boot, ensure_ascii=False, indent=4)}\n'
        'info = bootstrap_llm(config)\n'
        'print(info)\n'
    )
    return {
        'cli_command': ' '.join(cli_parts),
        'colab_script': colab_script,
        'config': cur_cfg,
    }
