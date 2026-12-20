"""Model inventory, Drive scan, model catalog/downloader, and GPU sync routes."""
from __future__ import annotations

import asyncio
import inspect
import json
import weakref
from contextlib import nullcontext

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from . import studio

router = APIRouter()

MODEL_SYNC_CONCURRENCY = 2
_sync_semaphores = weakref.WeakKeyDictionary()


def _sync_semaphore():
    loop = asyncio.get_running_loop()
    sem = _sync_semaphores.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(MODEL_SYNC_CONCURRENCY)
        _sync_semaphores[loop] = sem
    return sem


async def sync_model(model_or_id, on_progress=None, *, use_semaphore=False):
    from ..tasks import TaskCancelled

    m = studio()
    if isinstance(model_or_id, dict):
        cand_id = model_or_id.get('id')
        existing = m.db.get('models', cand_id) if cand_id else None
        if existing is None:
            ref_names = {
                v for v in (cand_id, model_or_id.get('comfy_name'), model_or_id.get('filename'), model_or_id.get('name'))
                if v
            }
            if ref_names:
                matches = [
                    row for row in m.db.list('models')
                    if (row.get('drive_file_id') or row.get('file_id'))
                    and (row.get('id') in ref_names or row.get('filename') in ref_names or row.get('name') in ref_names)
                ]
                existing = matches[0] if matches else None
        row = {**existing, **model_or_id, 'id': existing['id']} if existing else dict(model_or_id)
        if (model_or_id.get('unindexed') and existing is None) or (existing is None and not (row.get('drive_file_id') or row.get('file_id'))):
            hint_kind = row.get('kind') or 'checkpoints'
            hint_name = row.get('filename') or row.get('comfy_name') or row.get('name') or row.get('id') or '未知模型'
            raise RuntimeError(f'模型尚未在 Google Drive 中找到，请先上传至 DrawingStudio/models/{hint_kind}/{hint_name} 后点击「模型 → 扫描新模型」')
    else:
        row = m.db.get('models', model_or_id)
        if not row:
            raise RuntimeError('模型不在 Drive 索引中，请先扫描')
    model_id = row['id']
    sem = _sync_semaphore() if use_semaphore else None
    lock = m.sync_locks.setdefault(model_id, asyncio.Lock())
    if sem is not None and sem.locked() and not lock.locked():
        queued_row = m.db.save('models', {
            'id': model_id, 'status': 'queued_sync', 'stage': 'queued_sync', 'error': None,
            'filename': row.get('filename') or row.get('name'),
            'downloaded_bytes': 0, 'total_bytes': int(row.get('size') or 0), 'download_progress': None,
        })
        m.emit('models', queued_row)
    guard = sem if sem is not None else nullcontext()
    async with guard:
        while lock.locked():
            if on_progress:
                value = on_progress(m.db.get('models', model_id) or row)
                if inspect.isawaitable(value):
                    await value
            await asyncio.sleep(1)
        async with lock:
            async def report(progress):
                m._touch_runtime_activity(sync=True)
                saved = m.db.save('models', {'id': model_id, **progress})
                m.emit('models', saved)
                if on_progress:
                    value = on_progress(saved)
                    if inspect.isawaitable(value):
                        await value

            try:
                m._touch_runtime_activity(sync=True)
                await report({
                    'status': 'downloading', 'stage': 'preparing', 'error': None,
                    'filename': row.get('filename') or row.get('name'),
                    'downloaded_bytes': 0, 'total_bytes': int(row.get('size') or 0),
                    'download_progress': None,
                })
                result = await m.comfy.sync_model(row, m.drive, on_progress=report)
                m._touch_runtime_activity(sync=True)
                await report({
                    'status': 'ready', 'stage': 'ready',
                    'gpu_path': result.get('path', row.get('path')), 'error': None,
                })
                m._invalidate_task_caches()
                return m.db.get('models', model_id)
            except (asyncio.CancelledError, TaskCancelled):
                saved = m.db.save('models', {
                    'id': model_id, 'status': 'cancelled', 'stage': 'cancelled',
                    'error': '模型同步已取消，保留.part；远端job结束前不会重复下载',
                })
                m.emit('models', saved)
                raise
            except Exception as exc:
                await report({'status': 'error', 'stage': 'error', 'error': str(exc)})
                raise


def _start_background_sync(model_id):
    m = studio()
    row = m.db.get('models', model_id)
    if not row:
        raise HTTPException(404, '模型不存在')
    existing = m.sync_tasks.get(model_id)
    if existing and not existing.done():
        return row
    saved = m.db.save('models', {
        'id': model_id, 'status': 'queued_sync', 'stage': 'queued_sync', 'error': None,
        'filename': row.get('filename') or row.get('name'),
        'downloaded_bytes': 0, 'total_bytes': int(row.get('size') or 0), 'download_progress': None,
    })
    m.emit('models', saved)

    async def runner():
        try:
            await m.sync_model(model_id, use_semaphore=True)
        except asyncio.CancelledError:
            cur = m.db.get('models', model_id)
            if cur and cur.get('status') in {'queued_sync', 'downloading', 'verifying'}:
                cancelled = m.db.save('models', {
                    'id': model_id, 'status': 'cancelled', 'stage': 'cancelled',
                    'error': '模型同步已取消，保留.part；远端job结束前不会重复下载',
                })
                m.emit('models', cancelled)
        except Exception:
            pass
        finally:
            if m.sync_tasks.get(model_id) is asyncio.current_task():
                m.sync_tasks.pop(model_id, None)

    m._touch_runtime_activity(sync=True)
    m.sync_tasks[model_id] = asyncio.create_task(runner(), name=f'model-sync-{model_id[:8]}')
    return saved


@router.get('/api/models')
async def list_models(kind: str = '', q: str = '', favorite: bool = False, status: str = ''):
    m = studio()
    rt_handle = getattr(m.runtime, 'handle', None) if m.runtime is not None else None
    if isinstance(rt_handle, dict) and rt_handle.get('state') == 'off' and not any(lock.locked() for lock in m.sync_locks.values()):
        m._reset_gpu_model_states(reason='runtime_off_poll', include_syncing=False)
    rows = m.db.list('models')
    if kind:
        rows = [r for r in rows if r.get('kind') == kind]
    if q:
        rows = [r for r in rows if q.lower() in json.dumps(r, ensure_ascii=False).lower()]
    if favorite:
        rows = [r for r in rows if r.get('favorite')]
    if status:
        rows = [r for r in rows if r.get('status') == status]
    return rows


@router.post('/api/models/scan')
async def scan_models():
    m = studio()
    scan_fn = m.drive.scan
    try:
        sig = inspect.signature(scan_fn)
        if 'init_if_missing' in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
            rows = await scan_fn(init_if_missing=True)
        else:
            rows = await scan_fn()
    except (TypeError, ValueError):
        rows = await scan_fn()
    for ghost in m.db.list('models'):
        if not (ghost.get('drive_file_id') or ghost.get('file_id')) and not ghost.get('name') and not ghost.get('size') and not ghost.get('kind'):
            m.db.delete('models', ghost['id'])
    existing = {r.get('drive_file_id', r['id']): r for r in m.db.list('models')}
    rt_state = await m.runtime.status() if m.runtime is not None else {}
    rt_ready = rt_state.get('state', rt_state.get('status')) == 'ready'
    rt_ep = rt_state.get('endpoint') or ''
    prev_ep = (m.db.get('settings', 'main') or {}).get('last_gpu_endpoint') or ''
    same_instance = rt_ready and (not prev_ep or not rt_ep or rt_ep == prev_ep)
    result = []
    for row in rows:
        file_id = row.get('drive_file_id') or row['id']
        old = existing.get(file_id, {})
        row['id'] = old.get('id', file_id)
        row.setdefault('status', 'drive')
        row['modified_time'] = row.get('modified_time') or row.get('modified_at') or row.get('modifiedTime')
        if same_instance and old.get('modified_time') == row.get('modified_time') and old.get('size') == row.get('size'):
            row['status'] = old.get('status', row['status'])
            if old.get('gpu_path') is not None:
                row['gpu_path'] = old.get('gpu_path')
            for keep in ('downloaded_bytes', 'total_bytes', 'download_progress'):
                if old.get(keep) is not None:
                    row[keep] = old[keep]
        else:
            row['status'] = 'drive'
            row['stage'] = 'drive'
            row['gpu_path'] = None
            row['downloaded_bytes'] = 0
            row['download_progress'] = None
        for field in ('favorite', 'tags', 'trigger_words', 'recommended_weight', 'family', 'cover', 'notes', 'defaults'):
            if field in old:
                row[field] = old[field]
        result.append(m.db.save('models', row))
    m.emit('models', result)
    return result


@router.get('/api/models/catalog')
async def models_catalog():
    from ..model_catalog import get_catalog

    m = studio()
    catalog = get_catalog(m.db.list('models'))
    draw_ready = bool(m.runtime and getattr(m.runtime, 'handle', {}).get('state') == 'ready')
    llm_ready = bool(m.llm_runtime and getattr(m.llm_runtime, 'handle', {}).get('state') == 'ready')
    return {
        **catalog,
        'active_colab_ready': {'draw_ready': draw_ready, 'llm_ready': llm_ready},
    }


@router.get('/api/models/workflow-missing/{workflow_id}')
async def workflow_missing_models(workflow_id: str):
    from ..model_catalog import resolve_workflow_downloads

    m = studio()
    if m.workflows is None:
        raise HTTPException(503, '工作流存储尚未就绪')
    wf = m.workflows.get(workflow_id)
    if not wf:
        raise HTTPException(404, '工作流不存在')
    return resolve_workflow_downloads(wf, m.db.list('models'))


@router.get('/api/models/downloads')
async def list_model_downloads():
    return {'jobs': studio()._get_model_downloader().list_jobs()}


@router.post('/api/models/downloads', status_code=202)
async def create_model_download(request: Request):
    from ..runtime import AdapterError

    m = studio()
    body = await request.json()
    try:
        return await m._get_model_downloader().enqueue(body, workflows_store=m.workflows)
    except (AdapterError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None


@router.post('/api/models/downloads/{job_id}/cancel')
async def cancel_model_download(job_id: str):
    from ..runtime import AdapterError

    try:
        return await studio()._get_model_downloader().cancel(job_id)
    except AdapterError as exc:
        raise HTTPException(404, str(exc)) from None


@router.post('/api/models/downloads/{job_id}/retry', status_code=202)
async def retry_model_download(job_id: str):
    from ..runtime import AdapterError

    try:
        return await studio()._get_model_downloader().retry(job_id)
    except AdapterError as exc:
        raise HTTPException(400, str(exc)) from None


@router.delete('/api/models/downloads/{job_id}')
async def delete_model_download(job_id: str):
    from ..runtime import AdapterError

    try:
        return studio()._get_model_downloader().delete_job(job_id)
    except AdapterError as exc:
        code = 409 if '运行中' in str(exc) else 404
        raise HTTPException(code, str(exc)) from None


@router.patch('/api/models/{model_id}')
async def update_model(model_id: str, request: Request):
    m = studio()
    if not m.db.get('models', model_id):
        raise HTTPException(404, '模型不存在')
    patch = await request.json()
    patch['id'] = model_id
    return m.db.save('models', patch)


@router.post('/api/models/{model_id}/sync')
async def sync_model_route(model_id: str, wait: bool = False):
    m = studio()
    row = m.db.get('models', model_id)
    if not row:
        raise HTTPException(404, '模型不存在')
    if row.get('kind') == 'llm':
        raise HTTPException(400, 'LLM 模型无需同步到 ComfyUI，请在「大模型」页直接启动以自动加载')
    if m.runtime is None or (await m.runtime.status()).get('state') != 'ready':
        raise HTTPException(503, 'GPU/ComfyUI 未就绪，请先开机后再同步模型')
    if wait:
        return await m.sync_model(model_id, use_semaphore=True)
    return JSONResponse(_start_background_sync(model_id), status_code=202)


@router.post('/api/models/sync-batch')
async def sync_models_batch(request: Request):
    m = studio()
    body = await request.json()
    ids = [str(x) for x in (body.get('ids') or []) if x]
    if not ids:
        raise HTTPException(400, '请选择至少 1 个模型进行同步')
    if m.runtime is None or (await m.runtime.status()).get('state') != 'ready':
        raise HTTPException(503, 'GPU/ComfyUI 未就绪，请先开机后再同步模型')
    started, skipped, rows = [], [], []
    seen = set()
    for model_id in ids:
        if model_id in seen:
            continue
        seen.add(model_id)
        row = m.db.get('models', model_id)
        if not row or row.get('kind') == 'llm':
            skipped.append(model_id)
            continue
        rows.append(_start_background_sync(model_id))
        started.append(model_id)
    return JSONResponse({'started': started, 'skipped': skipped, 'concurrency': MODEL_SYNC_CONCURRENCY, 'models': rows}, status_code=202)


@router.post('/api/models/{model_id}/sync/cancel')
async def cancel_model_sync(model_id: str):
    m = studio()
    row = m.db.get('models', model_id)
    if not row:
        raise HTTPException(404, '模型不存在')
    task = m.sync_tasks.get(model_id)
    if task and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=3)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass
    cur = m.db.get('models', model_id) or row
    if cur.get('status') in {'queued_sync', 'downloading', 'verifying'}:
        cur = m.db.save('models', {
            'id': model_id, 'status': 'cancelled', 'stage': 'cancelled',
            'error': '模型同步已取消，保留.part；远端job结束前不会重复下载',
        })
        m.emit('models', cur)
    return cur


@router.delete('/api/models/{model_id}/cache')
async def remove_cache(model_id: str):
    m = studio()
    model = m.db.get('models', model_id)
    if not model:
        raise HTTPException(404, '模型不存在')
    await m.comfy.remove_model(model)
    m._invalidate_task_caches()
    return m.db.save('models', {'id': model_id, 'status': 'drive', 'gpu_path': None})


@router.delete('/api/models/{model_id}')
async def remove_model(model_id: str):
    studio().db.delete('models', model_id)
    return {'ok': True}
