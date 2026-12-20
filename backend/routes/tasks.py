"""Generation task queue and upload file routes."""
from __future__ import annotations

import io
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from . import studio
from .runtime import cu_budget_guard_response

router = APIRouter()


@router.get('/api/tasks')
async def task_list(
    status: str = '',
    kind: str = '',
    model: str = '',
    date: str = '',
    page: int | None = None,
    limit: int | None = None,
    paginated: bool = False,
    include_active: bool = False,
):
    m = studio()
    if hasattr(m.db, 'query_tasks'):
        return m.db.query_tasks(
            status=status,
            kind=kind,
            model=model,
            date=date,
            page=page,
            limit=limit,
            paginated=paginated,
            include_active=include_active,
        )
    rows = m.db.list('tasks')
    images = m.db.ids('gallery') if hasattr(m.db, 'ids') else {r['id'] for r in m.db.list('gallery')}
    visible = []
    for row in rows:
        results = [r for r in row.get('results', []) if (r if isinstance(r, str) else r.get('id')) in images]
        if row.get('status') == 'completed' and not results:
            continue
        visible.append({**row, 'results': results})
    return visible


@router.post('/api/tasks', status_code=202)
async def submit_task(request: Request):
    m = studio()
    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked
    payload = await request.json()
    blocked = cu_budget_guard_response(m)
    if blocked is not None:
        return blocked
    return await m.tasks.submit(payload)


@router.get('/api/tasks/{task_id}')
async def task_status(task_id: str):
    row = studio().db.get('tasks', task_id)
    if not row:
        raise HTTPException(404, '任务不存在')
    return row


@router.post('/api/tasks/{task_id}/cancel')
async def cancel_task(task_id: str):
    return await studio().tasks.cancel(task_id)


@router.post('/api/uploads')
async def upload_image(file: UploadFile = File(...)):
    m = studio()
    content = await file.read()
    suffix = Path(file.filename or '').suffix.lower()
    is_video_file = suffix in {'.mp4', '.webm', '.mov', '.mkv'} or (file.content_type or '').startswith('video/')
    if is_video_file:
        if not content:
            raise HTTPException(400, '视频文件为空')
        if suffix not in {'.mp4', '.webm', '.mov', '.mkv'}:
            suffix = '.mp4'
    else:
        from PIL import Image

        try:
            Image.open(io.BytesIO(content)).verify()
        except Exception:
            raise HTTPException(400, '无法读取图片')
        if not suffix:
            suffix = '.png'
    folder = m.DATA / 'uploads'
    folder.mkdir(exist_ok=True)
    filename = uuid.uuid4().hex + suffix
    path = folder / filename
    path.write_bytes(content)
    return {'id': filename, 'path': filename, 'url': '/api/uploads/' + filename, 'media_type': 'video' if is_video_file else 'image'}


@router.get('/api/uploads/{filename}')
async def uploaded_file(filename: str):
    path = studio().DATA / 'uploads' / Path(filename).name
    if not path.is_file():
        raise HTTPException(404, '图片不存在')
    return FileResponse(path)
