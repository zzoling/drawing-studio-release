"""Drawing Studio: independent, single-user ComfyUI & LLM control plane (app assembly shell)."""
from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .auth import Auth, password_hash, password_hash_async
from .database import Database
from .gallery import Gallery, normalize_project_name, record_project
from .gpu_lease import GpuLeaseManager, ImageWorkload, LeaseConflictError, LlmWorkload
from .routes import register_routes
from .routes.auth import PRIVATE_FIELDS, WRITABLE_SETTINGS_FIELDS, events
from .routes.gallery import MEDIA_CACHE_HEADERS, image_path
from .routes.models import MODEL_SYNC_CONCURRENCY, _start_background_sync, _sync_semaphore, sync_model
from .routes.openai_compat import (
    _enrich_llm_model_item,
    _llm_api_error,
    _normalize_llm_proxy_payload,
    _sanitize_reasoning_input_item,
    api_error,
)

mimetypes.add_type('image/webp', '.webp')
mimetypes.add_type('video/webm', '.webm')
mimetypes.add_type('application/manifest+json', '.webmanifest')

ROOT = Path(os.environ.get('DRAWING_ROOT', str(Path(__file__).resolve().parent.parent)))
DATA = Path(os.environ.get('DRAWING_DATA', str(ROOT / 'data')))
DATA.mkdir(parents=True, exist_ok=True)
db = Database(DATA / 'studio.sqlite3')
initial = db.get('settings', 'main')
if not initial:
    private = DATA / 'admin-password'
    password = os.environ.get('DRAWING_PASSWORD') or secrets.token_urlsafe(18)
    private.write_text(password, encoding='utf-8')
    private.chmod(0o600)
    db.save('settings', {
        'id': 'main',
        'password_hash': password_hash(password),
        'theme': 'system',
        'mode': 'temporary',
        'comfy_workers': 1,
        'idle_minutes': 60,
        'drive_root_name': 'DrawingStudio',
        'prune_local_after_archive': True,
    })
    if os.environ.get('DRAWING_PRINT_INITIAL_PASSWORD') == '1':
        print(f'[Drawing Studio] 初始管理员密码 (data/admin-password): {password}', flush=True)

auth = Auth(db)
listeners = set()
runtime = llm_runtime = cu_ledger = drive = comfy = workflows = tasks = gallery = oauth_flows = model_downloader = None
gpu_lease_manager: GpuLeaseManager | None = None
background = set()
sync_locks = {}
sync_tasks = {}
log = logging.getLogger(__name__)
last_sync_activity = 0.0

_GPU_MODEL_ACTIVE_STATUSES = {'ready', 'cached'}
_GPU_MODEL_SYNC_STATUSES = {'downloading', 'queued_sync', 'verifying', 'cancelled', 'error'}


def _active_runtimes_snapshot():
    rows = []
    active_states = {
        'allocating', 'waiting_for_capacity', 'bootstrapping',
        'downloading_binary', 'downloading_model', 'starting_llm',
        'syncing', 'starting', 'starting_comfy', 'ready',
    }
    for sc, rt in (('image', runtime), ('llm', llm_runtime)):
        if rt is None:
            continue
        h = getattr(rt, 'handle', None) or {}
        ep = h.get('endpoint')
        if ep or h.get('state') in active_states:
            aid = rt._effective_account_id() if hasattr(rt, '_effective_account_id') else (h.get('colab_account') or 'default')
            rows.append({
                'scope': sc,
                'account_id': aid,
                'gpu': h.get('actual_gpu') or h.get('gpu'),
                'model': h.get('model_alias'),
                'endpoint': ep,
                'active': bool(ep),
            })
    return rows


def _get_gpu_lease_manager() -> GpuLeaseManager:
    global gpu_lease_manager
    if gpu_lease_manager is None:
        gpu_lease_manager = GpuLeaseManager({
            'image': ImageWorkload(lambda: runtime),
            'llm': LlmWorkload(lambda: llm_runtime),
        })
    return gpu_lease_manager


def _protected_for_image():
    return _get_gpu_lease_manager().protected_endpoints_for('image')


def _protected_for_llm():
    return _get_gpu_lease_manager().protected_endpoints_for('llm')


def _touch_runtime_activity(at=None, *, sync=False):
    global last_sync_activity
    ts = float(at if at is not None else time.time())
    if sync:
        last_sync_activity = ts if at is not None else max(last_sync_activity, ts)
    if runtime is not None and hasattr(runtime, 'touch_activity'):
        return runtime.touch_activity(at)
    return ts


def _oauth_manager():
    global oauth_flows
    if oauth_flows is None:
        from .oauth_flow import OAuthFlowManager

        oauth_flows = OAuthFlowManager(runtime, drive)
    return oauth_flows


def settings():
    return db.get('settings', 'main') or {}


def _invalidate_task_caches():
    if tasks and hasattr(tasks, 'invalidate_object_info'):
        tasks.invalidate_object_info()


def _is_runtime_active_for_account_switch():
    if runtime is None:
        return False
    h = getattr(runtime, 'handle', None) or {}
    return bool(h.get('endpoint') or h.get('state') in {
        'allocating', 'waiting_for_capacity', 'bootstrapping', 'syncing',
        'starting', 'starting_comfy', 'ready', 'stopping', 'allocation_unknown',
    })


def _is_llm_runtime_active_for_account_switch():
    if llm_runtime is None:
        return False
    h = getattr(llm_runtime, 'handle', None) or {}
    return bool(h.get('endpoint') or h.get('state') in {
        'allocating', 'waiting_for_capacity', 'bootstrapping',
        'downloading_binary', 'downloading_model', 'starting_llm',
        'ready', 'stopping', 'allocation_unknown',
    })


def _reset_gpu_model_states(*, reason=None, new_endpoint=None, include_syncing=True):
    """Reset ephemeral GPU model statuses back to Drive on shutdown/reset/new instance."""
    if db is None:
        return 0
    targets = _GPU_MODEL_ACTIVE_STATUSES | (_GPU_MODEL_SYNC_STATUSES if include_syncing else set())
    updated = []
    for row in db.list('models'):
        if row.get('status') in targets or row.get('gpu_path'):
            saved = db.save('models', {
                'id': row['id'],
                'status': 'drive',
                'stage': 'drive',
                'gpu_path': None,
                'downloaded_bytes': 0,
                'download_progress': None,
                'error': None,
            })
            updated.append(saved)
    if new_endpoint is not None:
        db.save('settings', {'id': 'main', 'last_gpu_endpoint': str(new_endpoint)})
    if updated:
        log.info('Reset %d GPU model statuses (%s)', len(updated), reason or 'runtime_change')
        emit('models', updated)
    return len(updated)


def emit(event, payload=None):
    if event == 'runtime' and isinstance(payload, dict) and db is not None:
        st = payload.get('state') or payload.get('status')
        ep = payload.get('endpoint') or ''
        if st == 'off':
            _reset_gpu_model_states(reason='runtime_off', new_endpoint='')
        elif st == 'ready' and ep:
            prev_ep = (db.get('settings', 'main') or {}).get('last_gpu_endpoint') or ''
            if prev_ep and prev_ep != ep:
                _reset_gpu_model_states(reason='endpoint_changed', new_endpoint=ep)
            elif prev_ep != ep:
                db.save('settings', {'id': 'main', 'last_gpu_endpoint': ep})
    message = {'event': event, 'data': payload}
    for queue in tuple(listeners):
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(message)
        except asyncio.QueueFull:
            pass


def spawn(coroutine):
    task = asyncio.create_task(coroutine)
    background.add(task)

    def finished(done):
        background.discard(done)
        if not done.cancelled():
            exc = done.exception()
            if exc is not None:
                log.error('Background task failed: %r', exc, exc_info=exc)
                emit('error', {'message': str(exc)})

    task.add_done_callback(finished)
    return task


def _get_cu_ledger():
    global cu_ledger
    if cu_ledger is None:
        from .cu_accounting import CuLedger

        cu_ledger = CuLedger(DATA / 'cu_ledger.json')
    return cu_ledger


def _get_llm_runtime():
    global llm_runtime
    if llm_runtime is None:
        from .llm_runtime import LlmRuntime

        llm_runtime = LlmRuntime(
            settings,
            emit,
            cu_ledger=_get_cu_ledger(),
            protected_endpoints=_protected_for_llm,
            scope='llm',
            active_runtimes_provider=_active_runtimes_snapshot,
            data_dir=DATA,
            drive=lambda: drive,
            models_provider=lambda: db.list('models'),
        )
    return llm_runtime


def _get_model_downloader():
    global model_downloader
    if model_downloader is None:
        from .model_downloader import DriveModelDownloader

        model_downloader = DriveModelDownloader(
            db,
            drive,
            lambda: runtime,
            lambda: llm_runtime,
            emit,
            DATA,
            allow_private_urls=os.environ.get('DRAWING_DOWNLOAD_ALLOW_PRIVATE', '').strip().lower() in {'1', 'true', 'yes'},
        )
    return model_downloader


_ACTIVE_DOWNLOAD_STATUSES = {'queued', 'probing', 'downloading', 'uploading'}


def _has_active_colab_downloads(*, scope: str | None = None) -> bool:
    if model_downloader is None or not hasattr(model_downloader, 'list_jobs'):
        return False
    try:
        jobs = model_downloader.list_jobs() or []
    except Exception:
        return False
    for job in jobs:
        if not isinstance(job, dict):
            continue
        if job.get('status') not in _ACTIVE_DOWNLOAD_STATUSES:
            continue
        mode = str(job.get('mode') or '').strip().lower()
        job_scope = str(job.get('colab_scope') or '').strip().lower()
        if mode != 'colab' and not job_scope:
            continue
        if scope is None:
            return True
        if scope == 'image' and job_scope in {'draw', 'image', ''}:
            return True
        if scope == 'llm' and job_scope == 'llm':
            return True
    return False


def _has_active_gpu_work():
    has_active = db.active_task_count() > 0 if hasattr(db, 'active_task_count') else any(t['status'] in {'queued', 'running'} for t in db.list('tasks'))
    return (
        has_active
        or any(lock.locked() for lock in sync_locks.values())
        or any(not t.done() for t in sync_tasks.values())
        or _has_active_colab_downloads(scope='image')
    )


def _effective_runtime_mode(state, config):
    mode = (state or {}).get('mode') or (config or {}).get('mode') or 'temporary'
    return str(mode).strip().lower()


def _compute_idle_anchor(state, *, now=None):
    cur = float(now if now is not None else time.time())
    ready_at = (state or {}).get('ready_at')
    floor = float(ready_at) if ready_at is not None else float((state or {}).get('last_activity') or (state or {}).get('started_at') or cur)
    candidates = [floor]
    for raw in (
        (state or {}).get('last_activity'),
        getattr(runtime, 'last_activity', None),
        getattr(tasks, 'last_activity', None),
        last_sync_activity,
    ):
        if raw is None:
            continue
        val = float(raw)
        if floor <= val <= cur + 5.0:
            candidates.append(val)
    return max(candidates)


async def idle_watchdog_tick(*, now=None):
    if runtime is None:
        return False
    if _get_gpu_lease_manager().is_switching:
        return False
    state = await runtime.status()
    config = settings()
    if state.get('state') != 'ready' or _effective_runtime_mode(state, config) == 'persistent':
        return False
    if _has_active_gpu_work():
        return False
    try:
        idle_minutes = float(config.get('idle_minutes', 60))
    except (TypeError, ValueError):
        idle_minutes = 60.0
    threshold_s = max(1.0, idle_minutes) * 60.0
    cur = float(now if now is not None else time.time())
    last = _compute_idle_anchor(state, now=cur)
    idle_s = cur - last
    if idle_s <= threshold_s:
        return False
    latest_handle = runtime.handle if isinstance(getattr(runtime, 'handle', None), dict) else {}
    latest_state = {**state, **latest_handle}
    if 'last_activity' in state and state.get('last_activity') is not None:
        h_act = latest_handle.get('last_activity')
        s_act = float(state['last_activity'])
        latest_state['last_activity'] = max(s_act, float(h_act)) if h_act is not None else s_act
    latest_config = settings()
    if latest_state.get('state') != 'ready' or _effective_runtime_mode(latest_state, latest_config) == 'persistent':
        return False
    if _has_active_gpu_work() or _get_gpu_lease_manager().is_switching:
        return False
    if now is None:
        cur = time.time()
    latest_last = _compute_idle_anchor(latest_state, now=cur)
    idle_s = cur - latest_last
    if idle_s <= threshold_s:
        return False
    idle_min = idle_s / 60.0
    reason = f'空闲超时自动关机（已空闲 {idle_min:.1f} 分钟 > 阈值 {idle_minutes:g} 分钟）'
    log.info(
        'Idle watchdog stopping runtime: %s (mode=%s, ready_at=%s, anchor=%s)',
        reason, _effective_runtime_mode(latest_state, latest_config), latest_state.get('ready_at'), latest_last,
    )
    await runtime.stop(reason=reason, trigger='idle_watchdog', require_ready=True)
    _reset_gpu_model_states(reason='idle_watchdog', new_endpoint='')
    _invalidate_task_caches()
    return True


def _compute_llm_idle_anchor(state, *, now=None):
    cur = float(now if now is not None else time.time())
    ready_at = (state or {}).get('ready_at')
    floor = float(ready_at) if ready_at is not None else float((state or {}).get('last_activity') or (state or {}).get('started_at') or cur)
    candidates = [floor]
    for raw in (
        (state or {}).get('last_activity'),
        getattr(llm_runtime, 'last_activity', None),
    ):
        if raw is None:
            continue
        val = float(raw)
        if floor <= val <= cur + 5.0:
            candidates.append(val)
    return max(candidates)


async def llm_idle_watchdog_tick(*, now=None):
    if llm_runtime is None:
        return False
    if _get_gpu_lease_manager().is_switching:
        return False
    state = await llm_runtime.status()
    cfg = (
        llm_runtime._active_config()
        if callable(getattr(llm_runtime, '_active_config', None))
        else (llm_runtime.get_config() if hasattr(llm_runtime, 'get_config') else {})
    )
    if state.get('state') != 'ready' or _effective_runtime_mode(state, cfg) == 'persistent':
        return False
    if int(getattr(llm_runtime, '_active_requests', 0) or 0) > 0:
        return False
    try:
        idle_minutes = float(cfg.get('idle_minutes', 60))
    except (TypeError, ValueError):
        idle_minutes = 60.0
    threshold_s = max(1.0, idle_minutes) * 60.0
    cur = float(now if now is not None else time.time())
    last = _compute_llm_idle_anchor(state, now=cur)
    idle_s = cur - last
    if idle_s <= threshold_s:
        return False
    latest_handle = llm_runtime.handle if isinstance(getattr(llm_runtime, 'handle', None), dict) else {}
    latest_state = {**state, **latest_handle}
    if 'last_activity' in state and state.get('last_activity') is not None:
        h_act = latest_handle.get('last_activity')
        s_act = float(state['last_activity'])
        latest_state['last_activity'] = max(s_act, float(h_act)) if h_act is not None else s_act
    latest_cfg = (
        llm_runtime._active_config()
        if callable(getattr(llm_runtime, '_active_config', None))
        else (llm_runtime.get_config() if hasattr(llm_runtime, 'get_config') else {})
    )
    if latest_state.get('state') != 'ready' or _effective_runtime_mode(latest_state, latest_cfg) == 'persistent':
        return False
    if int(getattr(llm_runtime, '_active_requests', 0) or 0) > 0 or _get_gpu_lease_manager().is_switching:
        return False
    if now is None:
        cur = time.time()
    latest_last = _compute_llm_idle_anchor(latest_state, now=cur)
    idle_s = cur - latest_last
    if idle_s <= threshold_s:
        return False
    idle_min = idle_s / 60.0
    reason = f'大模型空闲超时自动关机（已空闲 {idle_min:.1f} 分钟 > 阈值 {idle_minutes:g} 分钟）'
    log.info('Idle watchdog stopping LLM runtime: %s', reason)
    await llm_runtime.stop(reason=reason, trigger='idle_watchdog', require_ready=True)
    return True


_BUDGET_ACTIVE_STATES = frozenset({
    'allocating', 'waiting_for_capacity', 'bootstrapping',
    'downloading_binary', 'downloading_model', 'starting_llm',
    'syncing', 'starting', 'starting_comfy', 'ready',
})
BUDGET_MAX_DEFER_SECONDS = 900.0
_budget_defer_since: dict[str, float] = {}


async def cu_budget_watchdog_tick(*, now=None, max_defer_seconds: float | None = None):
    """Evaluate CU budget guard and safely auto-stop idle/exceeded runtimes when action == 'auto_stop'."""
    ledger = _get_cu_ledger()
    if ledger is None or not hasattr(ledger, 'should_auto_stop'):
        _budget_defer_since.clear()
        return {'triggered': False, 'stopped': [], 'deferred': [], 'forced': [], 'budget': None}
    should_stop, budget = ledger.should_auto_stop(now=now)
    if not should_stop:
        _budget_defer_since.clear()
        return {'triggered': False, 'stopped': [], 'deferred': [], 'forced': [], 'budget': budget}

    manager = _get_gpu_lease_manager()
    if manager.is_switching:
        return {'triggered': True, 'stopped': [], 'deferred': ['switching'], 'forced': [], 'budget': budget}

    cur = float(now if now is not None else time.time())
    defer_limit = max(0.0, float(BUDGET_MAX_DEFER_SECONDS if max_defer_seconds is None else max_defer_seconds))
    active_leases = manager.active_leases()
    reason_detail = budget.get('exceeded_reason') or 'CU 消耗已达预设上限'
    stop_reason = f'CU 预算硬熔断自动关机（{reason_detail}）'
    stopped: list[str] = []
    deferred: list[str] = []
    forced: list[str] = []

    if runtime is not None:
        img_handle = getattr(runtime, 'handle', None) or {}
        img_active = bool('image' in active_leases or img_handle.get('endpoint') or img_handle.get('state') in _BUDGET_ACTIVE_STATES)
        if img_active:
            busy_img = _has_active_gpu_work()
            force_img = False
            if busy_img:
                since = _budget_defer_since.setdefault('image', cur)
                if cur - since < defer_limit:
                    log.warning(
                        'CU budget guard exceeded; deferring image runtime stop until in-flight tasks/syncs finish (%s, deferred %.0fs/%.0fs)',
                        reason_detail, cur - since, defer_limit,
                    )
                    deferred.append('image')
                else:
                    force_img = True
                    log.error(
                        'CU budget guard grace period exceeded (%.0fs >= %.0fs) for image runtime; forcing stop (%s)',
                        cur - since, defer_limit, reason_detail,
                    )
            if not busy_img or force_img:
                eff_reason = f'CU 预算硬熔断超时强制关机（{reason_detail}，等待收尾超时）' if force_img else stop_reason
                log.warning('CU budget guard stopping image runtime: %s', eff_reason)
                try:
                    await runtime.stop(reason=eff_reason, trigger='cu_budget_guard', require_ready=False)
                finally:
                    _budget_defer_since.pop('image', None)
                    _reset_gpu_model_states(reason='cu_budget_guard', new_endpoint='')
                    _invalidate_task_caches()
                stopped.append('image')
                if force_img:
                    forced.append('image')
        else:
            _budget_defer_since.pop('image', None)

    if llm_runtime is not None:
        llm_handle = getattr(llm_runtime, 'handle', None) or {}
        llm_active = bool('llm' in active_leases or llm_handle.get('endpoint') or llm_handle.get('state') in _BUDGET_ACTIVE_STATES)
        if llm_active:
            busy_llm = int(getattr(llm_runtime, '_active_requests', 0) or 0) > 0
            force_llm = False
            if busy_llm:
                since = _budget_defer_since.setdefault('llm', cur)
                if cur - since < defer_limit:
                    log.warning(
                        'CU budget guard exceeded; deferring LLM runtime stop until active requests finish (%s, deferred %.0fs/%.0fs)',
                        reason_detail, cur - since, defer_limit,
                    )
                    deferred.append('llm')
                else:
                    force_llm = True
                    log.error(
                        'CU budget guard grace period exceeded (%.0fs >= %.0fs) for LLM runtime; forcing stop (%s)',
                        cur - since, defer_limit, reason_detail,
                    )
            if not busy_llm or force_llm:
                eff_reason = f'CU 预算硬熔断超时强制关机（{reason_detail}，等待收尾超时）' if force_llm else stop_reason
                log.warning('CU budget guard stopping LLM runtime: %s', eff_reason)
                try:
                    await llm_runtime.stop(reason=eff_reason, trigger='cu_budget_guard', require_ready=False)
                finally:
                    _budget_defer_since.pop('llm', None)
                stopped.append('llm')
                if force_llm:
                    forced.append('llm')
        else:
            _budget_defer_since.pop('llm', None)

    if stopped or deferred:
        emit('cu_budget', budget)
    return {'triggered': True, 'stopped': stopped, 'deferred': deferred, 'forced': forced, 'budget': budget}


async def idle_watchdog():
    while True:
        try:
            await asyncio.sleep(30)
            await idle_watchdog_tick()
            await llm_idle_watchdog_tick()
            await cu_budget_watchdog_tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('Idle watchdog tick failed')


@asynccontextmanager
async def lifespan(app):
    global runtime, llm_runtime, gpu_lease_manager, cu_ledger, drive, comfy, workflows, tasks, gallery, oauth_flows, model_downloader
    from .comfy import Comfy
    from .cu_accounting import CuLedger
    from .drive import Drive
    from .llm_runtime import LlmRuntime
    from .model_downloader import DriveModelDownloader
    from .oauth_flow import OAuthFlowManager
    from .runtime import Runtime
    from .tasks import Tasks
    from .workflows import WorkflowStore

    cu_ledger = CuLedger(DATA / 'cu_ledger.json')
    gpu_lease_manager = GpuLeaseManager({
        'image': ImageWorkload(lambda: runtime),
        'llm': LlmWorkload(lambda: llm_runtime),
    })
    runtime = Runtime(
        settings,
        emit,
        cu_ledger=cu_ledger,
        protected_endpoints=_protected_for_image,
        scope='image',
        active_runtimes_provider=_active_runtimes_snapshot,
    )
    drive = Drive(settings)
    llm_runtime = LlmRuntime(
        settings,
        emit,
        cu_ledger=_get_cu_ledger(),
        protected_endpoints=_protected_for_llm,
        scope='llm',
        active_runtimes_provider=_active_runtimes_snapshot,
        data_dir=DATA,
        drive=lambda: drive,
        models_provider=lambda: db.list('models'),
    )
    comfy = Comfy(runtime)
    workflows = WorkflowStore(DATA)
    sync_res = workflows.sync_bundled(ROOT / 'workflows')
    if sync_res['added']:
        log.info('Synced %d bundled workflow preset(s): %s', len(sync_res['added']), ', '.join(sync_res['added']))
    gallery = Gallery(db, drive, DATA, settings=settings)
    oauth_flows = OAuthFlowManager(runtime, drive)
    model_downloader = DriveModelDownloader(
        db,
        drive,
        lambda: runtime,
        lambda: llm_runtime,
        emit,
        DATA,
        allow_private_urls=os.environ.get('DRAWING_DOWNLOAD_ALLOW_PRIVATE', '').strip().lower() in {'1', 'true', 'yes'},
    )
    tasks = Tasks(db, runtime, comfy, drive, workflows, emit, gallery=gallery, sync_model=sync_model)
    await tasks.start()
    watchdog = spawn(idle_watchdog())
    yield
    watchdog.cancel()
    if model_downloader is not None:
        await model_downloader.shutdown()
    for task in tuple(sync_tasks.values()):
        task.cancel()
    if sync_tasks:
        await asyncio.gather(*sync_tasks.values(), return_exceptions=True)
    await tasks.stop()
    if gallery and hasattr(gallery, 'close'):
        await gallery.close()
    if drive and hasattr(drive, 'aclose'):
        await drive.aclose()
    for task in background:
        task.cancel()


app = FastAPI(title='Drawing Studio', version='1.1.2', lifespan=lifespan)


@app.middleware('http')
async def authenticate(request: Request, call_next):
    protected = request.url.path.startswith(('/api/', '/v1/', '/comfy/'))
    public_paths = {
        '/api/auth/login',
        '/api/auth/status',
        '/api/health',
        '/api/oauth/colab/callback',
        '/api/oauth/drive/callback',
    }
    if protected and request.url.path not in public_paths:
        try:
            request.state.identity = auth.check(request)
        except HTTPException as exc:
            return JSONResponse({'detail': exc.detail}, status_code=exc.status_code, headers=getattr(exc, 'headers', None))
    started = time.monotonic()
    response = await call_next(request)
    if request.url.path.startswith(('/v1/', '/api/llm/v1/')):
        db.save('requests', {
            'path': request.url.path,
            'status': response.status_code,
            'duration': round(time.monotonic() - started, 3),
            'key_id': getattr(request.state, 'identity', ''),
        })
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@app.exception_handler(ValueError)
async def invalid_value(request, exc):
    return JSONResponse({'detail': str(exc)}, status_code=400)


@app.exception_handler(LeaseConflictError)
async def lease_conflict(request, exc):
    return JSONResponse({'detail': str(exc)}, status_code=409)


@app.exception_handler(RuntimeError)
async def runtime_error(request, exc):
    return JSONResponse({'detail': str(exc)}, status_code=503)


register_routes(app)

DIST = Path(os.environ.get('DRAWING_WEB_DIST', str(ROOT / 'web' / 'dist')))
if DIST.is_dir():
    from starlette.middleware.base import BaseHTTPMiddleware

    class NoCacheStaticMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            response = await call_next(request)
            if request.url.path.startswith('/assets/') or request.url.path in {'/', '/index.html'}:
                response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
                response.headers['Pragma'] = 'no-cache'
                response.headers['Expires'] = '0'
            return response

    app.add_middleware(NoCacheStaticMiddleware)
    app.mount('/', StaticFiles(directory=DIST, html=True), name='web')
