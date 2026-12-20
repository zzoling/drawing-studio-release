"""Authentication, settings, API keys, request log, and SSE event stream routes."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ..auth import password_hash_async
from . import studio

router = APIRouter()

PRIVATE_FIELDS = {
    'password_hash', 'colab_credentials', 'drive_credentials',
    'colab_refresh_token', 'drive_refresh_token', 'client_secret', 'proxy_token',
}

WRITABLE_SETTINGS_FIELDS = frozenset({
    'theme',
    'drive_folder_url',
    'drive_root_id',
    'drive_root_name',
    'drive_folders',
    'prune_local_after_archive',
    'mode',
    'high_ram',
    'comfy_workers',
    'idle_minutes',
    'comfy_url',
    'comfy_ref',
    'custom_nodes',
    'active_colab_account',
    'password',
})


@router.get('/api/health')
async def health():
    return {'ok': True, 'version': '1.1.2'}


@router.get('/api/auth/status')
async def auth_status(request: Request):
    m = studio()
    try:
        m.auth.check(request)
        return {'authenticated': True}
    except HTTPException:
        return {'authenticated': False}


@router.post('/api/auth/login')
async def login(request: Request):
    m = studio()
    client_ip = (request.client.host if request.client else None) or 'unknown'
    m.auth.check_login_rate_limit(client_ip)
    body = await request.json()
    password = body.get('password', '') if isinstance(body, dict) else ''
    token = await m.auth.login_async(password, client_ip=client_ip)
    response = JSONResponse({'ok': True})
    response.set_cookie(
        'drawing_session',
        token,
        httponly=True,
        samesite='strict',
        secure=request.url.scheme == 'https',
        max_age=86400 * 30,
    )
    return response


@router.post('/api/auth/logout')
async def logout(request: Request):
    m = studio()
    m.auth.revoke_session(request.cookies.get('drawing_session', ''))
    response = JSONResponse({'ok': True})
    response.delete_cookie('drawing_session')
    return response


@router.get('/api/settings')
async def get_settings():
    m = studio()
    result = {
        k: v for k, v in m.settings().items()
        if k not in PRIVATE_FIELDS and 'token' not in k and 'secret' not in k and 'credential' not in k
    }
    if m.runtime and m.drive:
        st = m._oauth_manager().all_status()
        result['drive_configured'] = st['drive']['configured']
        result['colab_configured'] = st['colab']['configured']
        result['drive_account_email'] = st['drive']['account_email']
        result['colab_account_email'] = st['colab']['account_email']
        result['active_colab_account'] = st.get('active_colab_account') or 'default'
        result['colab_accounts'] = [
            {
                'id': acc['id'],
                'label': acc.get('label') or acc['id'],
                'configured': bool(acc.get('configured')),
                'account_email': acc.get('account_email') or '',
                'active': bool(acc.get('active')),
                'path_hint': acc.get('path_hint') or '',
            }
            for acc in st.get('colab_accounts') or []
        ]
    else:
        result['drive_configured'] = bool(m.drive and m.drive.oauth.path.is_file())
        result['colab_configured'] = bool(m.runtime and m.runtime.oauth.path.is_file())
        result['drive_account_email'] = ''
        result['colab_account_email'] = ''
        result['active_colab_account'] = result.get('active_colab_account') or 'default'
        result['colab_accounts'] = result.get('colab_accounts') or []
    if result.get('prune_local_after_archive') is None:
        result['prune_local_after_archive'] = True
    if result.get('comfy_workers') is None:
        result['comfy_workers'] = 1
    if m.drive and not result.get('drive_folder_url'):
        try:
            cached = m.drive._folders or {}
            if cached.get('root'):
                result['drive_folder_url'] = 'https://drive.google.com/drive/folders/' + cached['root']
        except AttributeError:
            pass
    return result


@router.patch('/api/settings')
async def update_settings(request: Request):
    from ..runtime import normalize_colab_account_id

    m = studio()
    raw_patch = await request.json()
    if not isinstance(raw_patch, dict):
        raise HTTPException(400, '设置内容必须是 JSON 对象')
    patch = {k: v for k, v in raw_patch.items() if k in WRITABLE_SETTINGS_FIELDS}
    password_changed = False
    new_password = patch.pop('password', None)
    if isinstance(new_password, str) and new_password:
        patch['password_hash'] = await password_hash_async(new_password)
        password_changed = True
    if 'active_colab_account' in patch:
        try:
            target_account = normalize_colab_account_id(patch['active_colab_account'])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        current_active = m.settings().get('active_colab_account') or 'default'
        if target_account != current_active and m._is_runtime_active_for_account_switch():
            raise HTTPException(409, '当前机器正在运行或启动中，请先关机再切换 Colab 账号')
        patch['active_colab_account'] = target_account
        if m.runtime is not None:
            m.runtime._quota = None
            m.runtime._quota_checked = 0.0
    if 'comfy_workers' in patch:
        raw_workers = patch['comfy_workers']
        if isinstance(raw_workers, bool):
            raise HTTPException(400, 'ComfyUI 并发数须为 1 或 2')
        try:
            workers = int(raw_workers)
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, 'ComfyUI 并发数须为 1 或 2') from exc
        patch['comfy_workers'] = max(1, min(2, workers))
    if patch:
        patch['id'] = 'main'
        m.db.save('settings', patch)
    if 'comfy_workers' in patch and m.tasks is not None:
        async with m.tasks._cond:
            m.tasks._cond.notify_all()
    if m.drive and any(k.startswith('drive_') for k in patch):
        if hasattr(m.drive, 'reset_folder_cache'):
            m.drive.reset_folder_cache()
        else:
            m.drive._folders = None
    used_session_cookie = bool(
        password_changed
        and request.cookies.get('drawing_session')
        and not (request.headers.get('authorization') or '').lower().startswith('bearer ')
        and m.auth.has_session_token(request.cookies.get('drawing_session'))
    )
    if password_changed:
        m.auth.invalidate_sessions()
    result = await get_settings()
    if password_changed and used_session_cookie:
        new_token = m.auth.issue_session()
        response = JSONResponse(result)
        response.set_cookie(
            'drawing_session',
            new_token,
            httponly=True,
            samesite='strict',
            secure=request.url.scheme == 'https',
            max_age=86400 * 30,
        )
        return response
    return result


@router.get('/api/keys')
async def list_keys():
    m = studio()
    return [{k: v for k, v in r.items() if k != 'hash'} for r in m.db.list('keys')]


@router.post('/api/keys')
async def create_key(request: Request):
    m = studio()
    return m.auth.key((await request.json()).get('name', ''))


@router.delete('/api/keys/{key_id}')
async def revoke_key(key_id: str):
    m = studio()
    m.db.save('keys', {'id': key_id, 'revoked': True})
    return {'ok': True}


@router.get('/api/requests')
async def request_log():
    m = studio()
    return m.db.list('requests')


@router.get('/api/events')
async def events(request: Request):
    m = studio()
    queue = asyncio.Queue(maxsize=256)

    async def stream():
        m.listeners.add(queue)
        try:
            yield ': connected\n\n'
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), 20)
                    yield 'data: ' + json.dumps(event, ensure_ascii=False) + '\n\n'
                except asyncio.TimeoutError:
                    yield ': heartbeat\n\n'
        finally:
            m.listeners.discard(queue)

    return StreamingResponse(
        stream(),
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no'},
    )
