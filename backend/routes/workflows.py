"""Presets, workflow store, and SeedVR2 catalog routes."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from . import studio

router = APIRouter()


@router.get('/api/presets')
async def presets():
    return studio().db.list('presets')


@router.post('/api/presets')
async def save_preset(request: Request):
    return studio().db.save('presets', await request.json())


@router.delete('/api/presets/{preset_id}')
async def remove_preset(preset_id: str):
    return {'ok': studio().db.delete('presets', preset_id)}


@router.get('/api/workflows')
async def list_workflows():
    return studio().workflows.list()


@router.post('/api/workflows/sync-defaults')
async def sync_default_workflows():
    m = studio()
    return m.workflows.sync_bundled(m.ROOT / 'workflows')


@router.get('/api/seedvr2/catalog')
async def seedvr2_catalog():
    from ..workflows import SEEDVR2_MODELS, SEEDVR2_PRESETS

    return {'models': SEEDVR2_MODELS, 'presets': SEEDVR2_PRESETS}


@router.get('/api/workflows/{workflow_id}')
async def get_workflow(workflow_id: str):
    result = studio().workflows.get(workflow_id)
    if not result:
        raise HTTPException(404, '工作流不存在')
    return result


@router.post('/api/workflows')
async def save_workflow(request: Request):
    m = studio()
    body = await request.json()
    raw = body.get('workflow') or body.get('prompt') or {}
    info = await m.comfy.request('GET', '/object_info') if isinstance(raw, dict) and isinstance(raw.get('nodes'), list) else None
    return m.workflows.save(body, object_info=info)


@router.delete('/api/workflows/{workflow_id}')
async def delete_workflow(workflow_id: str):
    return {'ok': studio().workflows.delete(workflow_id)}
