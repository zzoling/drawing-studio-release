"""Google Colab & Drive OAuth flow and multi-account management routes."""
from __future__ import annotations

import html
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from . import studio

router = APIRouter()


@router.get('/api/oauth/status')
async def oauth_status(request: Request):
    return studio()._oauth_manager().all_status(request)


@router.post('/api/oauth/{purpose}/start')
async def oauth_start(purpose: str, request: Request):
    from ..oauth_flow import resolve_callback_url

    raw = await request.body()
    body = json.loads(raw) if raw else {}
    return studio()._oauth_manager().start(purpose, body, callback_url=resolve_callback_url(request, purpose))


@router.post('/api/oauth/{purpose}/exchange')
async def oauth_exchange(purpose: str, request: Request):
    body = await request.json()
    return await studio()._oauth_manager().exchange(
        purpose,
        flow_id=body.get('flow_id'),
        state=body.get('state'),
        code_or_url=body.get('code_or_url') or body.get('code') or '',
    )


def _oauth_callback_html(*, purpose: str, ok: bool, account_email: str = '', error: str = '') -> str:
    label = 'Google Colab' if purpose == 'colab' else 'Google Drive'
    title = f'{label} 授权完成' if ok else f'{label} 授权未完成'
    heading = html.escape(title)
    detail = (
        f'已绑定账号：{html.escape(account_email)}。你可以关闭此窗口并返回 Drawing Studio。'
        if ok and account_email
        else '授权凭据已安全保存至服务端，请关闭此窗口返回 Drawing Studio。'
        if ok
        else html.escape(error or '授权失败')
    )
    payload_json = json.dumps(
        {
            'type': 'studio:oauth-complete',
            'purpose': purpose,
            'ok': ok,
            'account_email': account_email,
            'error': error,
        },
        ensure_ascii=False,
    ).replace('<', '\\u003c')
    badge_bg = '#dcfce7' if ok else '#fee2e2'
    badge_fg = '#15803d' if ok else '#b91c1c'
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{heading}</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; min-height: 100vh; display: grid; place-items: center; background: #f6f7f9; color: #15171c; padding: 20px; }}
    .card {{ max-width: 460px; width: 100%; background: #fff; border: 1px solid #e2e6ed; border-radius: 14px; padding: 24px; box-shadow: 0 8px 28px rgba(0,0,0,.06); }}
    .badge {{ display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; background: {badge_bg}; color: {badge_fg}; margin-bottom: 12px; }}
    h1 {{ font-size: 18px; margin: 0 0 10px; }}
    p {{ font-size: 14px; line-height: 1.6; color: #4b5563; margin: 0 0 16px; word-break: break-word; }}
    button {{ border: 1px solid #d1d5db; background: #14171f; color: #fff; border-radius: 9px; padding: 8px 14px; font-size: 13px; cursor: pointer; }}
  </style>
</head>
<body>
  <div class="card">
    <span class="badge">{'SUCCESS' if ok else 'ERROR'}</span>
    <h1>{heading}</h1>
    <p>{detail}</p>
    <button type="button" onclick="window.close()">关闭窗口</button>
  </div>
  <script>
    (function () {{
      var msg = {payload_json};
      try {{
        if (window.opener && window.location && window.location.origin) {{
          window.opener.postMessage(msg, window.location.origin);
        }}
      }} catch (e) {{}}
      if (msg.ok) {{
        setTimeout(function () {{ try {{ window.close(); }} catch (e) {{}} }}, 1200);
      }}
    }})();
  </script>
</body>
</html>"""


@router.get('/api/oauth/{purpose}/callback')
async def oauth_callback(purpose: str, request: Request, code: str = '', state: str = '', error: str = '', error_description: str = ''):
    from ..oauth_flow import validate_purpose
    from ..runtime import AdapterError

    safe_purpose = purpose
    try:
        safe_purpose = validate_purpose(purpose)
        if error:
            detail = f'{error}: {error_description}' if error_description else error
            raise ValueError(f'Google 授权被拒绝或取消（{detail}）')
        res = await studio()._oauth_manager().exchange(safe_purpose, state=state, code_or_url=code)
        return HTMLResponse(_oauth_callback_html(purpose=safe_purpose, ok=True, account_email=res.get('account_email', '')))
    except (ValueError, AdapterError) as exc:
        return HTMLResponse(_oauth_callback_html(purpose=safe_purpose, ok=False, error=str(exc)), status_code=400)


@router.post('/api/oauth/{purpose}/import')
async def oauth_import(purpose: str, request: Request):
    return await studio()._oauth_manager().import_credentials(purpose, await request.json())


@router.post('/api/oauth/{purpose}/test')
async def oauth_test(purpose: str, account_id: str | None = None):
    return await studio()._oauth_manager().test_connection(purpose, account_id=account_id)


@router.delete('/api/oauth/{purpose}')
async def oauth_disconnect(purpose: str, account_id: str | None = None):
    return studio()._oauth_manager().disconnect(purpose, account_id=account_id)


@router.get('/api/oauth/colab/accounts')
async def oauth_colab_accounts(request: Request):
    from ..oauth_flow import resolve_callback_url

    m = studio()
    return {
        'active_colab_account': m.runtime.oauth.active_account_id if m.runtime else 'default',
        'accounts': m._oauth_manager().colab_accounts(callback_url=resolve_callback_url(request, 'colab')),
    }


@router.post('/api/oauth/colab/accounts')
async def oauth_create_colab_account(request: Request):
    from ..oauth_flow import resolve_callback_url

    m = studio()
    body = await request.json()
    try:
        return m._oauth_manager().create_colab_account(
            m.db,
            account_id=body.get('account_id') or body.get('id'),
            label=body.get('label'),
            callback_url=resolve_callback_url(request, 'colab'),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.delete('/api/oauth/colab/accounts/{account_id}')
async def oauth_delete_colab_account(account_id: str, request: Request):
    from ..oauth_flow import resolve_callback_url
    from ..runtime import normalize_colab_account_id

    m = studio()
    try:
        target = normalize_colab_account_id(account_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    bound = (getattr(m.runtime, 'handle', None) or {}).get('colab_account') if m.runtime else None
    if m._is_runtime_active_for_account_switch() and bound == target:
        raise HTTPException(409, '该 Colab 账号正在运行或抢卡中，请先关机或停止抢卡后再删除')
    llm_bound = (getattr(m.llm_runtime, 'handle', None) or {}).get('colab_account') if m.llm_runtime else None
    if m._is_llm_runtime_active_for_account_switch() and llm_bound == target:
        raise HTTPException(409, '该 Colab 账号正在运行大模型或抢卡中，请先关闭大模型后再删除')
    try:
        return m._oauth_manager().delete_colab_account(
            m.db,
            target,
            callback_url=resolve_callback_url(request, 'colab'),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post('/api/oauth/colab/active')
async def oauth_select_colab_account(request: Request):
    from ..runtime import normalize_colab_account_id

    m = studio()
    body = await request.json()
    try:
        target = normalize_colab_account_id(body.get('account_id'))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    current = m.settings().get('active_colab_account') or 'default'
    if target != current and m._is_runtime_active_for_account_switch():
        raise HTTPException(409, '当前机器正在运行或启动中，请先关机再切换 Colab 账号')
    patch = {'id': 'main', 'active_colab_account': target}
    if body.get('label'):
        meta = [dict(x) for x in (m.settings().get('colab_accounts') or []) if isinstance(x, dict) and x.get('id')]
        existing = next((x for x in meta if x.get('id') == target), None)
        if existing:
            existing['label'] = str(body['label']).strip()
        else:
            meta.append({'id': target, 'label': str(body['label']).strip()})
        patch['colab_accounts'] = meta
    m.db.save('settings', patch)
    if m.runtime is not None:
        m.runtime._quota = None
        m.runtime._quota_checked = 0.0
    if m.llm_runtime is not None:
        m.llm_runtime._quota = None
        m.llm_runtime._quota_checked = 0.0
    return {
        'ok': True,
        'active_colab_account': target,
        'status': m._oauth_manager().all_status(request),
    }
