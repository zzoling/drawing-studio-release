"""Gallery, projects, video concat/frame extraction, and media delivery routes."""
from __future__ import annotations

import asyncio
import io
import json
import mimetypes
import uuid
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from ..gallery import normalize_project_name, record_project
from . import studio

router = APIRouter()

MEDIA_CACHE_HEADERS = {'Cache-Control': 'private, max-age=31536000, immutable'}


def _require_gallery_row(image_id: str):
    row = studio().db.get('gallery', image_id)
    if not row:
        raise HTTPException(404, '作品不存在')
    return row


async def image_path(row, *, trim=True):
    m = studio()
    if m.gallery and hasattr(m.gallery, 'ensure_local_file'):
        try:
            return await m.gallery.ensure_local_file(row, trim=trim)
        except FileNotFoundError:
            raise HTTPException(404, '原图不可用') from None
    path = Path(row['local_path'])
    if not path.is_file() and row.get('drive_file_id'):
        await m.drive.download(row['drive_file_id'], path)
    if not path.is_file():
        raise HTTPException(404, '原图不可用')
    return path


@router.get('/api/gallery')
async def list_gallery(
    q: str = '',
    favorite: bool = False,
    album: str = '',
    project: str = '',
    model: str = '',
    lora: str = '',
    media_type: str = '',
    date: str = '',
    tag: str = '',
    order: str = 'desc',
    page: int | None = None,
    limit: int | None = None,
    paginated: bool = False,
    include_workflow: bool = False,
):
    m = studio()
    models = m.db.list('models')
    return m.gallery.filtered(
        q, favorite, album, model, date, tag,
        order=order, models=models, project=project, media_type=media_type,
        lora=lora, page=page, limit=limit, paginated=paginated, include_workflow=include_workflow,
    )


@router.get('/api/gallery/projects')
async def list_gallery_projects():
    return studio().gallery.list_projects()


@router.post('/api/gallery/projects', status_code=201)
async def create_gallery_project(request: Request):
    body = await request.json()
    return await studio().gallery.create_project((body or {}).get('name', ''))


@router.patch('/api/gallery/projects/{project_name}')
async def rename_gallery_project(project_name: str, request: Request):
    body = await request.json()
    try:
        return await studio().gallery.rename_project(project_name, (body or {}).get('name', ''))
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]) if exc.args else '项目不存在') from None


@router.delete('/api/gallery/projects/{project_name}')
async def delete_gallery_project(project_name: str, unassign: bool = False):
    try:
        return await studio().gallery.delete_project(project_name, unassign=unassign)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]) if exc.args else '项目不存在') from None


@router.post('/api/gallery/sync')
async def sync_gallery_drive(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    return await studio().gallery.sync_from_drive(project=(body or {}).get('project'))


@router.post('/api/gallery/prune-local')
async def prune_gallery_local():
    return await studio().gallery.prune_local_originals()


@router.post('/api/gallery/import')
async def import_image(request: Request):
    form = await request.form()
    file = form.get('file') or form.get('image')
    if not file:
        raise HTTPException(400, '请选择图片或视频')
    params = json.loads(str(form.get('metadata', '{}')))
    raw_project = form.get('project') if form.get('project') is not None else form.get('album')
    project_name = normalize_project_name(str(raw_project)) if raw_project is not None else None
    if project_name is not None:
        if project_name:
            params['project'] = project_name
        else:
            params.pop('project', None)
    return await studio().gallery.archive('import', await file.read(), file.filename, params, project=project_name)


@router.post('/api/gallery/batch')
async def gallery_batch(request: Request):
    m = studio()
    body = await request.json()
    ids = body.get('ids', [])
    action = body.get('action')
    if action == 'download':
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w', zipfile.ZIP_STORED) as z:
            for image_id in ids:
                row = m.db.get('gallery', image_id)
                if row:
                    path = await image_path(row)
                    z.write(path, row['filename'])
                    z.writestr(image_id + '.json', json.dumps(row.get('params') or {}, ensure_ascii=False))
        return Response(output.getvalue(), media_type='application/zip', headers={'Content-Disposition': 'attachment; filename="drawing-studio.zip"'})
    if action in {'project', 'album'}:
        target_project = normalize_project_name(body.get('value', ''))
        for image_id in ids:
            try:
                await m.gallery.move_to_project(image_id, target_project)
            except KeyError:
                continue
        return {'ok': True, 'project': target_project}
    for image_id in ids:
        if action == 'delete':
            await delete_image(image_id)
        elif action in {'tag', 'favorite'}:
            row = m.db.get('gallery', image_id)
            if row:
                field = 'tags' if action == 'tag' else action
                m.db.save('gallery', {'id': image_id, field: body.get('value')})
    return {'ok': True}


@router.post('/api/gallery/concat')
async def concat_gallery_videos(request: Request):
    from ..workflows import parse_video_crf

    m = studio()
    body = await request.json()
    ids = body.get('ids') or []
    if not isinstance(ids, list) or len(ids) < 2:
        raise HTTPException(400, '请按顺序选择至少 2 段视频进行拼接')
    trim = int(body.get('trim_overlap_frames') or 0)
    crf = parse_video_crf(body.get('video_crf'), default=15)
    rows, paths = [], []
    for video_id in ids:
        row = await image_info(video_id)
        if row.get('media_type') != 'video':
            raise HTTPException(400, f'作品 {video_id} 不是视频，无法拼接')
        rows.append(row)
        paths.append(await image_path(row))
    tmp_dir = m.DATA / 'uploads'
    tmp_dir.mkdir(exist_ok=True)
    tmp_out = tmp_dir / f'concat-{uuid.uuid4().hex}.mp4'
    try:
        await asyncio.to_thread(m.gallery.concat_videos, paths, tmp_out, trim, crf)
        content = await asyncio.to_thread(tmp_out.read_bytes)
    finally:
        tmp_out.unlink(missing_ok=True)
    first_params = rows[0].get('params') or {}
    if 'project' in body or 'album' in body:
        project_name = normalize_project_name(body.get('project') if 'project' in body else body.get('album'))
    else:
        project_name = record_project(rows[0])
    metadata = {
        'mode': 'concat',
        'workflow': 'h3-concat',
        'workflow_id': 'h3-concat',
        'prompt': body.get('title') or f"拼接视频（{len(rows)} 段 · 裁剪重叠 {trim} 帧）",
        'concat_source_ids': ids,
        'trim_overlap_frames': trim,
        'video_crf': crf,
        'model': first_params.get('model'),
    }
    if project_name:
        metadata['project'] = project_name
    return await m.gallery.archive('concat', content, f'concat-{len(rows)}clips.mp4', metadata, parent_id=ids[0], project=project_name)


@router.get('/api/gallery/{image_id}')
async def image_info(image_id: str):
    m = studio()
    row = _require_gallery_row(image_id)
    project = record_project(row)
    related = m.db.gallery_related(image_id, row.get('parent_id')) if hasattr(m.db, 'gallery_related') else []
    preview_url = row.get('preview_url') or ('/api/gallery/' + image_id + '/preview')
    return {**row, 'project': project, 'album': project, 'preview_url': preview_url, 'related': related}


@router.patch('/api/gallery/{image_id}')
async def update_image(image_id: str, request: Request):
    m = studio()
    _require_gallery_row(image_id)
    body = await request.json()
    if 'project' in body or 'album' in body:
        target_project = body['project'] if 'project' in body else body['album']
        try:
            await m.gallery.move_to_project(image_id, target_project)
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0]) if exc.args else '作品不存在') from None
    updates = {k: v for k, v in body.items() if k in {'favorite', 'tags'}}
    saved = m.db.save('gallery', {'id': image_id, **updates}) if updates else m.db.get('gallery', image_id)
    project = record_project(saved)
    return {**saved, 'project': project, 'album': project}


@router.get('/api/gallery/{image_id}/download')
async def download_image(image_id: str):
    row = _require_gallery_row(image_id)
    return FileResponse(
        await image_path(row),
        filename=row['filename'],
        media_type=row.get('mime_type') or mimetypes.guess_type(row['filename'])[0],
        headers=MEDIA_CACHE_HEADERS,
    )


@router.get('/api/gallery/{image_id}/media')
async def preview_media(image_id: str):
    row = _require_gallery_row(image_id)
    return FileResponse(
        await image_path(row),
        media_type=row.get('mime_type') or mimetypes.guess_type(row['filename'])[0],
        headers=MEDIA_CACHE_HEADERS,
    )


@router.get('/api/gallery/{image_id}/preview')
async def image_hd_preview(image_id: str):
    m = studio()
    row = _require_gallery_row(image_id)
    if row.get('media_type') == 'video':
        return FileResponse(
            await image_path(row),
            media_type=row.get('mime_type') or mimetypes.guess_type(row['filename'])[0],
            headers=MEDIA_CACHE_HEADERS,
        )
    path = m.DATA / 'previews' / (image_id + '.webp')
    if path.is_file():
        return FileResponse(path, media_type='image/webp', headers=MEDIA_CACHE_HEADERS)
    if m.gallery and hasattr(m.gallery, 'ensure_preview'):
        try:
            built = await m.gallery.ensure_preview(row)
        except FileNotFoundError:
            raise HTTPException(404, '原图不可用') from None
        if built and built.is_file():
            return FileResponse(built, media_type='image/webp', headers=MEDIA_CACHE_HEADERS)
    return FileResponse(await image_path(row), headers=MEDIA_CACHE_HEADERS)


@router.get('/api/gallery/{image_id}/thumbnail')
async def image_thumbnail(image_id: str):
    m = studio()
    row = _require_gallery_row(image_id)
    path = m.DATA / 'thumbnails' / (image_id + '.webp')
    if path.is_file():
        return FileResponse(path, media_type='image/webp', headers=MEDIA_CACHE_HEADERS)
    if m.gallery and hasattr(m.gallery, 'ensure_thumbnail'):
        try:
            built = await m.gallery.ensure_thumbnail(row)
        except FileNotFoundError:
            raise HTTPException(404, '原图不可用') from None
        if built and built.is_file():
            return FileResponse(built, media_type='image/webp', headers=MEDIA_CACHE_HEADERS)
    elif row.get('media_type') == 'video':
        source = await image_path(row, trim=False)
        await asyncio.to_thread(m.gallery.video_preview, source, path)
        if path.is_file():
            return FileResponse(path, media_type='image/webp', headers=MEDIA_CACHE_HEADERS)
    return FileResponse(await image_path(row), headers=MEDIA_CACHE_HEADERS)


@router.post('/api/gallery/{image_id}/extract-frame')
async def extract_gallery_frame(image_id: str, request: Request):
    m = studio()
    row = _require_gallery_row(image_id)
    if row.get('media_type') != 'video':
        raise HTTPException(400, '只有视频作品支持抽帧')
    try:
        body = await request.json()
    except Exception:
        body = {}
    position = (body or {}).get('position', 'last')
    source = await image_path(row)
    folder = m.DATA / 'uploads'
    folder.mkdir(exist_ok=True)
    filename = f'frame-{image_id[:8]}-{position}-{uuid.uuid4().hex[:8]}.png'
    dest = folder / filename
    await asyncio.to_thread(m.gallery.extract_frame, source, dest, position)
    return {'id': filename, 'path': filename, 'url': '/api/uploads/' + filename, 'position': position, 'source_video_id': image_id}


@router.post('/api/gallery/{image_id}/archive')
async def retry_archive(image_id: str):
    return await studio().gallery.retry_archive(_require_gallery_row(image_id))


@router.delete('/api/gallery/{image_id}')
async def delete_image(image_id: str):
    m = studio()
    row = _require_gallery_row(image_id)
    if row.get('drive_file_id') and m.drive:
        await m.drive.trash(row['drive_file_id'])
    if row.get('metadata_file_id') and m.drive:
        await m.drive.trash(row['metadata_file_id'])
    if row.get('local_path'):
        Path(row['local_path']).unlink(missing_ok=True)
    (m.DATA / 'images' / (image_id + '.json')).unlink(missing_ok=True)
    (m.DATA / 'thumbnails' / (image_id + '.webp')).unlink(missing_ok=True)
    (m.DATA / 'previews' / (image_id + '.webp')).unlink(missing_ok=True)
    m.db.delete('gallery', image_id)
    m.gallery.detach_output(row)
    return {'ok': True}
