"""OpenAI-compatible LLM and Image API routes (/v1/* and /api/llm/v1/*)."""
from __future__ import annotations

import asyncio
import base64
import copy
import json
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import studio
from .gallery import image_path
from .runtime import cu_budget_guard_response
from .tasks import upload_image

router = APIRouter()


def api_error(message, code, status):
    return JSONResponse({'error': {'message': message, 'type': 'invalid_request_error', 'code': code}}, status_code=status)


def _llm_api_error(message, code='llm_not_ready', status=503):
    return JSONResponse({'error': {'message': message, 'type': 'server_error', 'code': code}}, status_code=status)


def _is_qwen4_llm(cfg: dict, handle: dict, model_id: str | None = None) -> bool:
    candidates = (
        model_id,
        cfg.get('preset_id'),
        cfg.get('filename'),
        cfg.get('model_alias'),
        handle.get('model_alias'),
    )
    return any('qwen4' in str(val or '').lower() for val in candidates)


def _enrich_llm_model_item(item: dict, cfg: dict, handle: dict) -> dict:
    out = dict(item or {})
    mid = str(out.get('id') or handle.get('model_alias') or cfg.get('model_alias') or '').strip()
    if mid:
        out['id'] = mid
    out.setdefault('object', 'model')
    out.setdefault('created', int(time.time()))
    out.setdefault('owned_by', 'drawing-studio-llm')

    ready = handle.get('state') == 'ready'
    engine = str(handle.get('engine') or cfg.get('engine') or 'llama_cpp')
    enable_vision = bool(cfg.get('enable_vision'))
    enable_thinking = bool(cfg.get('enable_thinking', True))
    ctx_size = int(cfg.get('ctx_size') or 32768)
    is_qwen4 = _is_qwen4_llm(cfg, handle, mid)

    if not enable_thinking:
        supported_efforts = ['off']
        default_effort = 'off'
    elif is_qwen4 or engine == 'ninfer':
        supported_efforts = ['off', 'low', 'high']
        raw_def = str(cfg.get('reasoning_effort') or 'high').strip().lower()
        default_effort = 'high' if raw_def in {'medium', 'med', 'default', 'auto', 'xhigh', 'max', ''} else raw_def
        if default_effort not in supported_efforts:
            default_effort = 'high'
    else:
        supported_efforts = ['off', 'low', 'medium', 'high']
        raw_def = str(cfg.get('reasoning_effort') or 'medium').strip().lower()
        default_effort = raw_def if raw_def in supported_efforts else 'medium'

    caps = dict(out.get('capabilities') or {}) if isinstance(out.get('capabilities'), dict) else {}
    caps.update({
        'streaming': True,
        'tools': True,
        'reasoning': enable_thinking,
        'vision': enable_vision,
    })

    supported_params = list(out.get('supported_parameters') or [])
    base_params = [
        'temperature', 'top_p', 'max_tokens', 'max_completion_tokens',
        'stop', 'stream', 'tools', 'tool_choice', 'response_format', 'structured_outputs',
    ]
    if enable_thinking:
        base_params.extend(['reasoning', 'include_reasoning', 'reasoning_effort'])
    for p in base_params:
        if p not in supported_params:
            supported_params.append(p)

    defaults = {
        'ctx_size': ctx_size,
        'enable_thinking': enable_thinking,
        'enable_vision': enable_vision,
        'reasoning_effort': default_effort,
    }
    if cfg.get('reasoning_budget') is not None:
        defaults['reasoning_budget'] = cfg.get('reasoning_budget')

    out['ready'] = ready
    out['engine'] = engine
    out['context_length'] = ctx_size
    out['capabilities'] = caps
    out['supported_parameters'] = supported_params
    out['supported_reasoning_efforts'] = supported_efforts
    out['defaults'] = defaults
    return out


async def _llm_models_list():
    rt = studio()._get_llm_runtime()
    cfg = rt._active_config() if hasattr(rt, '_active_config') else rt.get_config()
    handle = rt.handle
    if handle.get('state') == 'ready':
        try:
            status_code, _, raw_bytes = await rt.proxy_http('GET', '/v1/models', timeout=20.0)
            if status_code == 200:
                parsed = json.loads(raw_bytes.decode('utf-8'))
                if isinstance(parsed, dict) and isinstance(parsed.get('data'), list):
                    parsed['data'] = [
                        _enrich_llm_model_item(item, cfg, handle) if isinstance(item, dict) else item
                        for item in parsed['data']
                    ]
                    return parsed
        except Exception:
            pass
    alias = handle.get('model_alias') or cfg.get('model_alias') or 'qwen3.8-27b-uncensored'
    ids = list(handle.get('loaded_models') or []) or [alias]
    now_i = int(time.time())
    return {
        'object': 'list',
        'data': [
            _enrich_llm_model_item({
                'id': mid,
                'object': 'model',
                'created': now_i,
                'owned_by': 'drawing-studio-llm',
            }, cfg, handle)
            for mid in ids
        ],
    }


def _is_unsupported_reasoning_placeholder(text: str) -> bool:
    return text.strip().lower().startswith('reasoning summary is not supported.')


def _sanitize_reasoning_input_item(item: dict, *, engine: str) -> dict | None:
    cleaned = dict(item)
    strip_placeholder = engine == 'ninfer'
    saw_placeholder = False

    def _extract_text(entry) -> str:
        if isinstance(entry, str):
            return entry
        if isinstance(entry, dict):
            val = entry.get('text')
            if val is None:
                val = entry.get('content')
            return '' if val is None else str(val)
        return ''

    summary_items = []
    raw_summary = cleaned.get('summary')
    if isinstance(raw_summary, list):
        for s_item in raw_summary:
            txt = _extract_text(s_item)
            if strip_placeholder and _is_unsupported_reasoning_placeholder(txt):
                saw_placeholder = True
                continue
            if isinstance(s_item, dict):
                summary_items.append(dict(s_item))
            elif txt:
                summary_items.append({'type': 'summary_text', 'text': txt})
    elif isinstance(raw_summary, str):
        if strip_placeholder and _is_unsupported_reasoning_placeholder(raw_summary):
            saw_placeholder = True
        elif raw_summary:
            summary_items.append({'type': 'summary_text', 'text': raw_summary})

    content_items = []
    raw_content = cleaned.get('content')
    if isinstance(raw_content, list):
        for c_item in raw_content:
            txt = _extract_text(c_item)
            if strip_placeholder and _is_unsupported_reasoning_placeholder(txt):
                saw_placeholder = True
                continue
            if txt or (isinstance(c_item, dict) and 'text' in c_item):
                entry = dict(c_item) if isinstance(c_item, dict) else {}
                entry['type'] = 'reasoning_text'
                entry['text'] = txt
                content_items.append(entry)
    elif isinstance(raw_content, str):
        if strip_placeholder and _is_unsupported_reasoning_placeholder(raw_content):
            saw_placeholder = True
        elif raw_content:
            content_items.append({'type': 'reasoning_text', 'text': raw_content})
    elif isinstance(raw_content, dict):
        txt = _extract_text(raw_content)
        if strip_placeholder and _is_unsupported_reasoning_placeholder(txt):
            saw_placeholder = True
        elif txt or 'text' in raw_content:
            entry = dict(raw_content)
            entry['type'] = 'reasoning_text'
            entry['text'] = txt
            content_items.append(entry)
    elif isinstance(cleaned.get('text'), str):
        txt = cleaned['text']
        if strip_placeholder and _is_unsupported_reasoning_placeholder(txt):
            saw_placeholder = True
        elif txt:
            content_items.append({'type': 'reasoning_text', 'text': txt})

    if not content_items and summary_items:
        for s_item in summary_items:
            txt = _extract_text(s_item)
            if txt:
                content_items.append({'type': 'reasoning_text', 'text': txt})

    if strip_placeholder and saw_placeholder and not content_items and not summary_items:
        return None

    cleaned['content'] = content_items
    cleaned['summary'] = summary_items
    return cleaned


def _normalize_llm_proxy_payload(target_path: str, body: dict, cfg: dict, handle: dict) -> dict:
    norm = copy.deepcopy(body)
    loaded = [str(m).strip() for m in (handle.get('loaded_models') or []) if str(m or '').strip()]
    active_alias = str(handle.get('model_alias') or cfg.get('model_alias') or (loaded[0] if loaded else '')).strip()
    if active_alias and len(loaded) <= 1:
        known = set(loaded) | {active_alias}
        req_model = str(norm.get('model') or '').strip()
        if not req_model or req_model not in known:
            norm['model'] = active_alias

    enable_thinking = bool(cfg.get('enable_thinking', True))
    engine = str(handle.get('engine') or cfg.get('engine') or 'llama_cpp')
    is_qwen4 = _is_qwen4_llm(cfg, handle, str(norm.get('model') or active_alias or ''))

    def _normalize_effort(val):
        if not isinstance(val, str):
            return 'off' if not enable_thinking else val
        raw = val.strip().lower()
        if not enable_thinking:
            return 'none' if raw == 'none' else 'off'
        if is_qwen4 or engine == 'ninfer':
            if raw in {'medium', 'med', 'default', 'auto', 'xhigh', 'max'}:
                return 'high'
            if raw == 'minimal':
                return 'low'
        return raw

    if 'reasoning_effort' in norm:
        norm['reasoning_effort'] = _normalize_effort(norm.get('reasoning_effort'))
    if isinstance(norm.get('reasoning'), dict):
        if 'effort' in norm['reasoning']:
            norm['reasoning']['effort'] = _normalize_effort(norm['reasoning'].get('effort'))

    if target_path in {'/v1/responses', '/v1/responses/input_tokens'}:
        if engine == 'ninfer' and isinstance(norm.get('reasoning'), dict):
            norm['reasoning'].pop('summary', None)
            if not norm['reasoning']:
                norm.pop('reasoning', None)
        if isinstance(norm.get('input'), list):
            cleaned_input = []
            for item in norm['input']:
                if isinstance(item, dict) and item.get('type') == 'reasoning':
                    sanitized = _sanitize_reasoning_input_item(item, engine=engine)
                    if sanitized is not None:
                        cleaned_input.append(sanitized)
                else:
                    cleaned_input.append(item)
            norm['input'] = cleaned_input

    return norm


def _model_not_found_response(model_id: str):
    return JSONResponse(
        {
            'error': {
                'message': f"The model '{model_id}' does not exist",
                'type': 'invalid_request_error',
                'param': 'model',
                'code': 'model_not_found',
            }
        },
        status_code=404,
    )


async def _closing_stream(it, request: Request | None = None, *, check_interval: int = 16):
    step = max(1, int(check_interval or 16))
    count = 0
    try:
        async for chunk in it:
            if request is not None and count % step == 0:
                if await request.is_disconnected():
                    break
            count += 1
            yield chunk
    finally:
        close_fn = getattr(it, 'aclose', None)
        if callable(close_fn):
            await close_fn()


async def _llm_proxy_request(target_path: str, request: Request):
    from ..runtime import AdapterError

    m = studio()
    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked
    rt = m._get_llm_runtime()
    if rt.handle.get('state') != 'ready':
        return _llm_api_error('大模型服务未就绪，请先在「大模型」页启动 GPU', code='llm_not_ready', status=503)
    try:
        body = await request.json()
    except Exception:
        return api_error('请求体必须是有效的 JSON', 'invalid_json', 400)
    if not isinstance(body, dict):
        return api_error('请求体必须是 JSON 对象', 'invalid_json', 400)

    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked

    cfg = rt._active_config() if hasattr(rt, '_active_config') else rt.get_config()
    body = _normalize_llm_proxy_payload(target_path, body, cfg, rt.handle)

    try:
        if bool(body.get('stream')):
            status_code, content_type, byte_iter = await rt.open_stream('POST', target_path, payload=body, timeout=600.0)
            media = (content_type or 'text/event-stream').split(';')[0].strip() or 'text/event-stream'
            return StreamingResponse(
                _closing_stream(byte_iter, request=request),
                status_code=status_code,
                media_type=media,
                headers={'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no'},
            )
        status_code, resp_headers, raw_bytes = await rt.proxy_http('POST', target_path, payload=body, timeout=300.0)
        media = (resp_headers.get('content-type') or 'application/json').split(';')[0].strip() or 'application/json'
        return Response(content=raw_bytes, status_code=status_code, media_type=media)
    except AdapterError as exc:
        return _llm_api_error(str(exc), code='llm_proxy_error', status=503)


@router.get('/api/llm/v1/models')
async def llm_openai_models():
    return await _llm_models_list()


@router.get('/api/llm/v1/models/{model_id:path}')
async def llm_openai_model_detail(model_id: str):
    models_payload = await _llm_models_list()
    for item in models_payload.get('data') or []:
        if isinstance(item, dict) and item.get('id') == model_id:
            return item
    return _model_not_found_response(model_id)


@router.get('/v1/models')
async def openai_models():
    m = studio()
    now_i = int(time.time())
    data = [{'id': r['id'], 'object': 'model', 'created': now_i, 'owned_by': 'drawing-studio'} for r in m.db.list('models') if r.get('kind') in {'checkpoint', 'checkpoints'}]
    seen = {item['id'] for item in data}
    try:
        llm_list = await _llm_models_list()
        for item in llm_list.get('data') or []:
            mid = item.get('id')
            if mid and mid not in seen:
                seen.add(mid)
                data.append(item)
    except Exception:
        pass
    return {'object': 'list', 'data': data}


@router.get('/v1/models/{model_id:path}')
async def openai_model_detail(model_id: str):
    models_payload = await openai_models()
    for item in models_payload.get('data') or []:
        if isinstance(item, dict) and item.get('id') == model_id:
            return item
    return _model_not_found_response(model_id)


for _openai_target_path in (
    '/v1/chat/completions',
    '/v1/completions',
    '/v1/embeddings',
    '/v1/responses',
    '/v1/responses/input_tokens',
):
    def _make_llm_proxy_handler(_path: str):
        async def _handler(request: Request):
            return await _llm_proxy_request(_path, request)
        return _handler

    _endpoint_handler = _make_llm_proxy_handler(_openai_target_path)
    router.add_api_route(_openai_target_path, _endpoint_handler, methods=['POST'])
    router.add_api_route('/api/llm' + _openai_target_path, _endpoint_handler, methods=['POST'])


async def image_generation(body, request):
    m = studio()
    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked
    if (await m.runtime.status()).get('state') != 'ready':
        return api_error('GPU 离线，请在机器页开机并等待就绪', 'gpu_not_ready', 503)
    params = dict(body.get('comfy') or {})
    params.update({k: body[k] for k in ('model', 'prompt', 'n', 'size') if k in body})
    for k in ('input_image', 'mask', 'mode', 'project', 'album'):
        if body.get(k):
            params[k] = body[k]
    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked
    task = await m.tasks.submit(params)
    while task['status'] in {'queued', 'running'}:
        await asyncio.sleep(1)
        task = m.db.get('tasks', task['id'])
    if task['status'] != 'completed':
        return api_error(task.get('error') or task['status'], 'generation_failed', 500)
    data = []
    for result in task.get('results', []):
        row = m.db.get('gallery', result if isinstance(result, str) else result['id'])
        path = await image_path(row)
        if body.get('response_format') == 'url':
            data.append({'url': str(request.base_url).rstrip('/') + row['url']})
        else:
            data.append({'b64_json': base64.b64encode(path.read_bytes()).decode()})
    return {'created': int(time.time()), 'data': data}


@router.post('/v1/images/generations')
async def openai_generate(request: Request):
    return await image_generation(await request.json(), request)


@router.post('/v1/images/edits')
async def openai_edit(request: Request):
    if 'application/json' in request.headers.get('content-type', ''):
        body = await request.json()
    else:
        form = await request.form()
        body = {k: str(v) for k, v in form.items() if not hasattr(v, 'read')}
        body['comfy'] = json.loads(body.get('comfy', '{}'))
        file = form.get('image') or form.get('image[]')
        if not file:
            return api_error('缺少 image', 'missing_image', 400)
        body['input_image'] = (await upload_image(file))['path']
        mask = form.get('mask')
        if mask:
            body['mask'] = (await upload_image(mask))['path']
        if 'n' in body:
            body['n'] = int(body['n'])
    body['mode'] = 'inpaint' if body.get('mask') else 'img2img'
    return await image_generation(body, request)
