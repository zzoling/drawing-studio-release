"""Day-0 5-Minute QuickStart recipe wizard and preflight check routes."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ..quickstart import (
    RECOMMENDED_SAFE_BUDGET,
    build_quickstart_status,
    get_quickstart_recipes,
    run_quickstart_preflight,
)
from . import studio

router = APIRouter()


@router.get('/api/quickstart/status')
async def quickstart_status(warn_days: float | None = None):
    m = studio()
    oauth_mgr = None
    try:
        oauth_mgr = m._oauth_manager()
    except Exception:
        oauth_mgr = None
    return build_quickstart_status(
        oauth_manager=oauth_mgr,
        db=m.db,
        cu_ledger=m._get_cu_ledger(),
        runtime=m.runtime,
        llm_runtime=m.llm_runtime,
        settings_dict=m.settings(),
        warn_days=warn_days,
    )


@router.get('/api/quickstart/recipes')
async def quickstart_recipes():
    return {
        'recipes': get_quickstart_recipes(),
        'recommended_budget': dict(RECOMMENDED_SAFE_BUDGET),
    }


@router.post('/api/quickstart/preflight')
async def quickstart_preflight(request: Request):
    m = studio()
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, '请求体必须是有效的 JSON') from None
    if not isinstance(body, dict):
        raise HTTPException(400, '请求体必须是 JSON 对象')
    try:
        return run_quickstart_preflight(
            body,
            installed_models=m.db.list('models') if m.db is not None else [],
            workflows_store=m.workflows,
            cu_ledger=m._get_cu_ledger(),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
