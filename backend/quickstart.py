"""Day-0 5-Minute QuickStart recipes, OAuth 7-day expiry guard, and preflight checks."""
from __future__ import annotations

import json
import time
from pathlib import Path, PurePosixPath
from typing import Any

from .cu_accounting import DEFAULT_GPU_CU_RATES
from .llm_presets import LLM_PRESETS
from .model_catalog import lookup_catalog_model, resolve_workflow_downloads
from .runtime import parse_expires_at

DEFAULT_OAUTH_WARN_DAYS = 5.0
DEFAULT_OAUTH_EXPIRE_DAYS = 7.0
OAUTH_SETUP_DOC_URL = 'https://github.com/zzoling/drawing-studio-release/blob/main/docs/OAUTH_SETUP.md'

RECOMMENDED_SAFE_BUDGET = {
    'enabled': True,
    'session_limit_cu': 5.0,
    'daily_limit_cu': 15.0,
    'warn_ratio': 0.8,
    'action': 'block_new_jobs',
}

_LLM_PRESET_MAP = {p['id']: p for p in LLM_PRESETS}


def _model_req_from_catalog(
    catalog_id: str,
    *,
    role: str = '',
    alt_filenames: list[str] | None = None,
    match_keywords: list[str] | None = None,
    notes_override: str | None = None,
) -> dict[str, Any]:
    item = lookup_catalog_model(catalog_id)
    if not item:
        raise RuntimeError(f'QuickStart recipe references unknown catalog model: {catalog_id}')
    filename = item['filename']
    stem = PurePosixPath(filename).stem
    keywords = list(dict.fromkeys([
        k for k in [
            filename,
            stem,
            item['id'],
            *(alt_filenames or []),
            *(match_keywords or []),
        ] if k
    ]))
    return {
        'catalog_id': item['id'],
        'role': role or item['kind'],
        'name': item['name'],
        'filename': filename,
        'alt_filenames': list(alt_filenames or []),
        'match_keywords': keywords,
        'kind': item['kind'],
        'approx_gb': float(item.get('approx_gb') or 0.0),
        'source_type': item.get('source_type') or 'huggingface',
        'repo_id': item.get('repo_id') or '',
        'url': item.get('url') or '',
        'notes': notes_override if notes_override is not None else (item.get('notes') or ''),
        'manual': False,
        'download_payload': {
            'catalog_ids': [item['id']],
            'mode': 'auto',
            'also_cache_gpu': True,
        },
    }


def _build_quickstart_recipes() -> list[dict[str, Any]]:
    llm_preset = _LLM_PRESET_MAP['huihui-qwen3.8-27b-ud-q4-k-xl']
    recipes = [
        {
            'id': 'fast-first-image',
            'title': '轻量快速入门图',
            'tagline': '低显存 T4 即可畅跑，仅 5.55 GB 依赖，5 分钟内跑出第一张高清二次元图',
            'category': 'image',
            'workflow_id': 'anima-base',
            'llm_preset_id': None,
            'recommended_gpu': 'T4',
            'estimated_minutes': 4,
            'estimated_cu_per_run': 0.15,
            'required_models': [
                _model_req_from_catalog('anima-base-v1.0', role='底模', match_keywords=['anima-base']),
                _model_req_from_catalog('qwen-3-06b-base', role='文本编码器', match_keywords=['qwen_3_06b']),
                _model_req_from_catalog('qwen-image-vae', role='VAE', match_keywords=['qwen_image_vae']),
            ],
            'default_params': {
                'workflow': 'anima-base',
                'workflow_id': 'anima-base',
                'mode': 'custom',
                'prompt': 'masterpiece, best quality, 1girl, sunlit cozy atelier, warm rim light, detailed eyes, clean anime illustration',
                'negative_prompt': 'lowres, blurry, bad anatomy, extra fingers, watermark',
                'width': 832,
                'height': 1216,
                'steps': 24,
                'cfg': 4.0,
                'sampler': 'er_sde',
                'scheduler': 'simple',
                'seed': -1,
                'n': 1,
            },
        },
        {
            'id': 'hq-moss-image',
            'title': '高画质主力生图',
            'tagline': 'L4 24GB 黄金主力方案，MOSS SFT INT8 中英提示词直出电影感构图与细腻光影',
            'category': 'image',
            'workflow_id': 'moss-sft',
            'llm_preset_id': None,
            'recommended_gpu': 'L4',
            'estimated_minutes': 5,
            'estimated_cu_per_run': 0.4,
            'required_models': [
                _model_req_from_catalog('moss-image-sft-int8', role='底模', match_keywords=['moss_image_sft']),
                _model_req_from_catalog('qwen3.5-9b-int8-convrot', role='文本编码器', match_keywords=['qwen3.5_9b']),
                _model_req_from_catalog('flux2-vae', role='VAE', match_keywords=['flux2-vae']),
            ],
            'default_params': {
                'workflow': 'moss-sft',
                'workflow_id': 'moss-sft',
                'mode': 'custom',
                'prompt': '1girl, ink wash anime editorial illustration, lantern courtyard at twilight, warm golden rim light, crisp lineart, cinematic depth of field',
                'negative_prompt': 'lowres, blurry, bad anatomy, extra fingers, text watermark',
                'width': 896,
                'height': 1280,
                'steps': 28,
                'cfg': 3.5,
                'shift': 3.5,
                'sampler': 'er_sde',
                'scheduler': 'simple',
                'seed': -1,
                'n': 1,
            },
        },
        {
            'id': 'h3-turbo-video',
            'title': '短视频快速体验',
            'tagline': 'MiniMax H3 INT8 + 8 步 Turbo 加速，上传关键帧即可生成带原生音效的 544×960 短视频',
            'category': 'video',
            'workflow_id': 'h3-fl2va-keyframes-8step-int8',
            'llm_preset_id': None,
            'recommended_gpu': 'G4',
            'estimated_minutes': 6,
            'estimated_cu_per_run': 1.2,
            'required_models': [
                _model_req_from_catalog('minimax-h3-fl2va-int8', role='视频底模', match_keywords=['minimax_h3_fl2va']),
                _model_req_from_catalog('qwen3vl-32b-minimax-h3-awq', role='视觉语言编码器', match_keywords=['qwen3vl_32b_minimax']),
                _model_req_from_catalog('minimax-h3-audio-vae', role='音频 VAE', match_keywords=['minimax_h3_audio_vae']),
                _model_req_from_catalog(
                    'minimax-h3-video-vae-int8',
                    role='视频 VAE（官方替代版）',
                    alt_filenames=['minimax_h3_video_vae_dully_seamless_v1_int8convrot.safetensors', 'minimax_h3_video_vae_fp16.safetensors'],
                    match_keywords=['minimax_h3_video_vae'],
                    notes_override='官方替代版：预填参数已自动将 video_vae 切换为官方 INT8 视频 VAE，替代原工作流中的第三方 dully_seamless 文件',
                ),
                _model_req_from_catalog('minimax-h3-fl2v-turbo-v12', role='8步 Turbo LoRA', match_keywords=['minimax_h3_fl2v_turbo']),
            ],
            'default_params': {
                'workflow': 'h3-fl2va-keyframes-8step-int8',
                'workflow_id': 'h3-fl2va-keyframes-8step-int8',
                'mode': 'img2img',
                'video_vae': 'minimax_h3_video_vae_int8_convrot.safetensors',
                'prompt': 'Smooth cinematic camera push-in, gentle breeze moving hair and warm lantern glow, atmospheric ambient sound',
                'steps': 8,
                'duration_seconds': 5,
                'fps': 24,
                'seed': -1,
                'n': 1,
            },
        },
        {
            'id': 'private-llm-chat',
            'title': '私有大模型对话体验',
            'tagline': 'L4 24GB 高性价比私有对话与 OpenAI 兼容 API（支持思考模式，亦可在大模型页选 T4 4.6GB 轻量版）',
            'category': 'llm',
            'workflow_id': None,
            'llm_preset_id': llm_preset['id'],
            'recommended_gpu': llm_preset.get('recommended_gpu') or 'L4',
            'estimated_minutes': 5,
            'estimated_cu_per_run': 0.4,
            'required_models': [
                _model_req_from_catalog('huihui-qwen3.8-27b-ud-q4-k-xl', role='LLM 权重', match_keywords=['Huihui-Qwen3.8-27B']),
            ],
            'default_params': {
                'preset_id': llm_preset['id'],
                'gpu': llm_preset.get('recommended_gpu') or 'L4',
                'mode': 'temporary',
                'ctx_size': int(llm_preset.get('default_ctx_size') or 32768),
                'enable_thinking': True,
                'enable_vision': False,
            },
        },
    ]

    for recipe in recipes:
        recipe['total_model_gb'] = round(sum(float(m.get('approx_gb') or 0.0) for m in recipe['required_models']), 2)
    return recipes


QUICKSTART_RECIPES: list[dict[str, Any]] = _build_quickstart_recipes()
_RECIPE_BY_ID: dict[str, dict[str, Any]] = {r['id']: r for r in QUICKSTART_RECIPES}
_RECIPE_BY_WORKFLOW: dict[str, dict[str, Any]] = {
    r['workflow_id']: r for r in QUICKSTART_RECIPES if r.get('workflow_id')
}


def get_quickstart_recipes() -> list[dict[str, Any]]:
    return [json.loads(json.dumps(r)) for r in QUICKSTART_RECIPES]


def _extract_auth_timestamp(record: dict | None, cred_path: Path | None = None) -> float | None:
    if isinstance(record, dict):
        for field in ('authorized_at', 'updated_at', 'created_at'):
            raw = record.get(field)
            if raw is None or raw == '':
                continue
            parsed = parse_expires_at(raw, default=None)
            if parsed is not None and parsed > 0:
                return float(parsed)
    if cred_path is not None:
        try:
            st = cred_path.stat()
            if st.st_mtime > 0:
                return float(st.st_mtime)
        except OSError:
            pass
    return None


def evaluate_oauth_expiry(
    credential_entries: list[dict[str, Any]],
    *,
    now: float | None = None,
    warn_days: float = DEFAULT_OAUTH_WARN_DAYS,
    expire_days: float = DEFAULT_OAUTH_EXPIRE_DAYS,
    setup_doc_url: str = OAUTH_SETUP_DOC_URL,
) -> dict[str, Any] | None:
    """Inspect configured OAuth credentials and warn when approaching GCP Testing 7-day expiry."""
    cur = float(now if now is not None else time.time())
    warn_d = max(0.5, float(warn_days))
    exp_d = max(warn_d, float(expire_days))

    worst_days = -1.0
    affected: list[dict[str, Any]] = []

    for entry in credential_entries or []:
        if not isinstance(entry, dict) or not entry.get('configured'):
            continue
        ts = _extract_auth_timestamp(entry.get('record'), entry.get('path'))
        if ts is None:
            continue
        days = max(0.0, (cur - ts) / 86400.0)
        if days >= warn_d:
            level = 'expired' if days >= exp_d else 'warning'
            affected.append({
                'purpose': entry.get('purpose') or 'oauth',
                'label': entry.get('label') or entry.get('purpose') or 'OAuth',
                'account_id': entry.get('account_id'),
                'account_email': entry.get('account_email') or '',
                'days_since_auth': round(days, 1),
                'level': level,
            })
            if days > worst_days:
                worst_days = days

    if not affected:
        return None

    worst_days_r = round(worst_days, 1)
    level = 'expired' if worst_days >= exp_d else 'warning'
    names = '、'.join(dict.fromkeys(str(item['label']) for item in affected))
    if level == 'expired':
        message = (
            f'{names} 距上次授权已满 {worst_days_r} 天（≥ {int(exp_d)} 天）。'
            '若你的 GCP OAuth 应用仍处于 Testing（测试）模式，Refresh Token 可能已过期并导致全站 401；'
            '请立即在「设置 → 账号授权」重新授权续签，或在 GCP 控制台将应用发布为 Production。'
        )
    else:
        remain = max(0.0, round(exp_d - worst_days, 1))
        message = (
            f'{names} 距上次授权已 {worst_days_r} 天（距 GCP Testing 7 天失效约剩 {remain} 天）。'
            '建议提前重新授权续签，或在 GCP 将 OAuth 应用发布为 Production 以免第 7 天突发断连。'
        )

    return {
        'level': level,
        'days_since_auth': worst_days_r,
        'warn_days': warn_d,
        'expire_days': exp_d,
        'affected': affected,
        'message': message,
        'setup_doc_url': setup_doc_url,
    }


def collect_oauth_credential_entries(oauth_manager) -> list[dict[str, Any]]:
    """Collect configured Colab (all accounts) and Drive credential metadata for expiry checks."""
    entries: list[dict[str, Any]] = []
    if oauth_manager is None:
        return entries

    try:
        colab_accounts = oauth_manager.colab_accounts()
    except Exception:
        colab_accounts = []

    for acc in colab_accounts:
        aid = acc.get('id') or acc.get('account_id') or 'default'
        try:
            rec = oauth_manager._read_record('colab', account_id=aid)
            cred_path = oauth_manager._oauth('colab', account_id=aid).path
        except Exception:
            rec, cred_path = None, None
        entries.append({
            'purpose': 'colab',
            'account_id': aid,
            'label': f"Colab ({acc.get('label') or aid})",
            'account_email': acc.get('account_email') or '',
            'configured': bool(acc.get('configured')),
            'record': rec,
            'path': cred_path,
        })

    try:
        drive_st = oauth_manager.status('drive')
        drive_rec = oauth_manager._read_record('drive')
        drive_path = oauth_manager._oauth('drive').path
        entries.append({
            'purpose': 'drive',
            'account_id': None,
            'label': 'Google Drive',
            'account_email': drive_st.get('account_email') or '',
            'configured': bool(drive_st.get('configured')),
            'record': drive_rec,
            'path': drive_path,
        })
    except Exception:
        pass

    return entries


def build_quickstart_status(
    *,
    oauth_manager=None,
    db=None,
    cu_ledger=None,
    runtime=None,
    llm_runtime=None,
    settings_dict: dict | None = None,
    now: float | None = None,
    warn_days: float | None = None,
) -> dict[str, Any]:
    """Aggregate Day-0 QuickStart readiness status across OAuth, models, CU budget, and history."""
    cfg = settings_dict if isinstance(settings_dict, dict) else {}
    effective_warn_days = warn_days
    if effective_warn_days is None:
        try:
            effective_warn_days = float(cfg.get('oauth_expiry_warn_days', DEFAULT_OAUTH_WARN_DAYS))
        except (TypeError, ValueError):
            effective_warn_days = DEFAULT_OAUTH_WARN_DAYS

    colab_accounts = []
    drive_status = {}
    active_colab_account = cfg.get('active_colab_account') or 'default'
    if oauth_manager is not None:
        try:
            colab_accounts = oauth_manager.colab_accounts()
            drive_status = oauth_manager.status('drive')
            active_colab_account = oauth_manager._adapter('colab').oauth.active_account_id
        except Exception:
            pass

    configured_colabs = [a for a in colab_accounts if a.get('configured')]
    active_colab = next((a for a in colab_accounts if a.get('id') == active_colab_account), None) or (configured_colabs[0] if configured_colabs else {})
    colab_ready = len(configured_colabs) > 0
    drive_ready = bool(drive_status.get('configured'))

    cred_entries = collect_oauth_credential_entries(oauth_manager)
    oauth_expiry_warning = evaluate_oauth_expiry(
        cred_entries,
        now=now,
        warn_days=effective_warn_days,
    )

    models = db.list('models') if db is not None else []
    indexed_models = [
        m for m in models
        if isinstance(m, dict) and (m.get('drive_file_id') or m.get('file_id') or m.get('status') in {'ready', 'cached', 'drive'})
    ]
    ready_models = [m for m in indexed_models if m.get('status') in {'ready', 'cached'}]
    has_base_model = any(
        m.get('kind') in {'checkpoint', 'checkpoints', 'diffusion_models', 'unet', 'llm'}
        for m in indexed_models
    )

    gallery_rows = db.list('gallery') if db is not None else []
    task_rows = db.list('tasks') if db is not None else []
    has_generated_before = bool(
        len(gallery_rows) > 0
        or any(isinstance(t, dict) and t.get('status') == 'completed' for t in task_rows)
    )

    budget = cu_ledger.budget_status(now=now) if cu_ledger is not None else {
        'enabled': False,
        'status': 'ok',
        'session_used_cu': 0.0,
        'session_limit_cu': 5.0,
        'daily_used_cu': 0.0,
        'daily_limit_cu': 15.0,
        'action': 'block_new_jobs',
    }

    image_state = (getattr(runtime, 'handle', None) or {}).get('state', 'off') if runtime is not None else 'off'
    llm_state = (getattr(llm_runtime, 'handle', None) or {}).get('state', 'off') if llm_runtime is not None else 'off'

    return {
        'oauth': {
            'colab_account_count': len(configured_colabs),
            'total_colab_slots': len(colab_accounts),
            'colab_ready': colab_ready,
            'drive_ready': drive_ready,
            'ready': colab_ready and drive_ready,
            'active_colab_account': active_colab_account,
            'colab_email': str(active_colab.get('account_email') or ''),
            'drive_email': str(drive_status.get('account_email') or ''),
        },
        'oauth_expiry_warning': oauth_expiry_warning,
        'models': {
            'total_count': len(indexed_models),
            'ready_count': len(ready_models),
            'has_base_model': has_base_model,
        },
        'cu_budget': budget,
        'cu_budget_enabled': bool(budget.get('enabled')),
        'has_generated_before': has_generated_before,
        'should_expand_default': not has_generated_before,
        'runtime': {
            'image_state': image_state,
            'llm_state': llm_state,
        },
        'recommended_budget': dict(RECOMMENDED_SAFE_BUDGET),
    }


def _build_installed_index(installed_models: list[dict] | None) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for row in installed_models or []:
        if not isinstance(row, dict):
            continue
        is_present = bool(row.get('drive_file_id') or row.get('file_id') or row.get('status') in {'ready', 'cached', 'drive'})
        if not is_present:
            continue
        for key in ('filename', 'name', 'id'):
            val = str(row.get(key) or '').strip()
            if not val:
                continue
            low = val.lower()
            index.setdefault(low, row)
            base = PurePosixPath(val.replace('\\', '/')).name.lower()
            index.setdefault(base, row)
    return index


def _match_required_model(req: dict[str, Any], installed_index: dict[str, dict]) -> dict | None:
    candidates = [
        req.get('filename'),
        req.get('catalog_id'),
        *(req.get('alt_filenames') or []),
    ]
    for cand in candidates:
        c = str(cand or '').strip()
        if not c:
            continue
        low = c.lower()
        if low in installed_index:
            return installed_index[low]
        base = PurePosixPath(c.replace('\\', '/')).name.lower()
        if base in installed_index:
            return installed_index[base]
    return None


def _evaluate_preflight_budget(budget: dict[str, Any], estimated_cu: float) -> tuple[bool, str | None]:
    est = round(max(0.0, float(estimated_cu or 0.0)), 3)
    if not budget or not budget.get('enabled'):
        return True, None

    action = budget.get('action') or 'block_new_jobs'
    status = budget.get('status') or 'ok'
    warn_ratio = float(budget.get('warn_ratio') or 0.8)

    if status == 'exceeded':
        reason = budget.get('exceeded_reason') or '已达到 CU 预算上限'
        if action in ('block_new_jobs', 'auto_stop'):
            return False, f'当前 CU 预算已触发熔断（{reason}），新任务将被拦截，请调高上限或关闭熔断后再运行。'
        return True, f'当前 CU 预算已超限（{reason}，当前策略为仅预警，仍可继续提交）。'

    s_lim = budget.get('session_limit_cu')
    d_lim = budget.get('daily_limit_cu')
    s_used = float(budget.get('session_used_cu') or 0.0)
    d_used = float(budget.get('daily_used_cu') or 0.0)

    over_parts = []
    warn_parts = []
    if s_lim is not None and s_lim > 0:
        s_rem = max(0.0, s_lim - s_used)
        if est > s_rem:
            over_parts.append(f'单次会话余量仅 {s_rem:.2f} CU')
        elif (s_used + est) / s_lim >= warn_ratio:
            warn_parts.append(f'运行后单次将达 {((s_used + est) / s_lim) * 100:.0f}%')

    if d_lim is not None and d_lim > 0:
        d_rem = max(0.0, d_lim - d_used)
        if est > d_rem:
            over_parts.append(f'今日余量仅 {d_rem:.2f} CU')
        elif (d_used + est) / d_lim >= warn_ratio:
            warn_parts.append(f'运行后今日将达 {((d_used + est) / d_lim) * 100:.0f}%')

    if over_parts:
        msg = f'预计本次消耗约 {est:.2f} CU，超出剩余预算（{"，".join(over_parts)}）。'
        if action in ('block_new_jobs', 'auto_stop'):
            return False, msg
        return True, msg

    if status == 'warning' or warn_parts:
        detail = '，'.join(warn_parts) if warn_parts else '已接近预算预警线'
        return True, f'预算余量偏紧（{detail}），预计本次消耗约 {est:.2f} CU。'

    return True, None


def run_quickstart_preflight(
    payload: dict[str, Any],
    *,
    installed_models: list[dict] | None = None,
    workflows_store=None,
    cu_ledger=None,
    now: float | None = None,
) -> dict[str, Any]:
    """Compare recipe or workflow requirements against installed models and CU budget."""
    body = payload if isinstance(payload, dict) else {}
    recipe_id = str(body.get('recipe_id') or '').strip()
    workflow_id = str(body.get('workflow_id') or '').strip()
    if not recipe_id and not workflow_id:
        raise ValueError('请提供 recipe_id 或 workflow_id')

    recipe = None
    if recipe_id:
        recipe = _RECIPE_BY_ID.get(recipe_id)
        if recipe is None:
            raise LookupError(f'未找到入门配方：{recipe_id}')
    elif workflow_id in _RECIPE_BY_WORKFLOW:
        recipe = _RECIPE_BY_WORKFLOW[workflow_id]

    installed_index = _build_installed_index(installed_models)
    present_models: list[dict[str, Any]] = []
    missing_models: list[dict[str, Any]] = []

    if recipe is not None:
        title = recipe['title']
        category = recipe['category']
        wf_id = recipe.get('workflow_id')
        llm_preset_id = recipe.get('llm_preset_id')
        recommended_gpu = recipe['recommended_gpu']
        estimated_minutes = recipe['estimated_minutes']
        estimated_cu = float(recipe['estimated_cu_per_run'])
        recommended_params = json.loads(json.dumps(recipe.get('default_params') or {}))

        for req in recipe['required_models']:
            matched = _match_required_model(req, installed_index)
            if matched is not None:
                present_models.append({
                    'catalog_id': req.get('catalog_id'),
                    'role': req.get('role') or req.get('kind'),
                    'name': req['name'],
                    'filename': matched.get('filename') or req['filename'],
                    'kind': matched.get('kind') or req['kind'],
                    'approx_gb': float(req.get('approx_gb') or 0.0),
                    'status': matched.get('status') or 'drive',
                    'model_id': matched.get('id'),
                })
            else:
                missing_models.append({
                    'catalog_id': req.get('catalog_id'),
                    'role': req.get('role') or req.get('kind'),
                    'name': req['name'],
                    'filename': req['filename'],
                    'kind': req['kind'],
                    'approx_gb': float(req.get('approx_gb') or 0.0),
                    'source_type': req.get('source_type') or 'huggingface',
                    'repo_id': req.get('repo_id') or '',
                    'url': req.get('url') or '',
                    'notes': req.get('notes') or '',
                    'manual': bool(req.get('manual')),
                    'download_payload': req.get('download_payload'),
                })
    else:
        if workflows_store is None:
            raise LookupError(f'工作流存储未就绪，无法检索工作流：{workflow_id}')
        wf = workflows_store.get(workflow_id)
        if not wf:
            raise LookupError(f'工作流不存在：{workflow_id}')

        resolved = resolve_workflow_downloads(wf, installed_models or [])
        title = wf.get('name') or workflow_id
        wf_id = workflow_id
        llm_preset_id = None
        is_video = 'h3' in workflow_id.lower() or 'video' in workflow_id.lower()
        category = 'video' if is_video else 'image'
        recommended_gpu = 'G4' if is_video else 'L4'
        estimated_minutes = 6 if is_video else 4
        hourly = DEFAULT_GPU_CU_RATES.get(recommended_gpu, 4.82)
        estimated_cu = round(hourly * (estimated_minutes / 60.0), 2)
        recommended_params = {
            'workflow': workflow_id,
            'workflow_id': workflow_id,
            'mode': wf.get('mode') or 'custom',
        }

        for row in resolved.get('already_installed') or []:
            present_models.append({
                'catalog_id': None,
                'role': row.get('kind') or 'model',
                'name': row.get('filename') or '',
                'filename': row.get('filename') or '',
                'kind': row.get('kind') or 'other',
                'approx_gb': 0.0,
                'status': 'drive',
                'model_id': row.get('drive_file_id'),
            })
        for item in resolved.get('downloadable') or []:
            missing_models.append({
                'catalog_id': item.get('id'),
                'role': item.get('kind') or 'model',
                'name': item.get('name') or item.get('filename'),
                'filename': item.get('filename') or '',
                'kind': item.get('kind') or 'other',
                'approx_gb': float(item.get('approx_gb') or 0.0),
                'source_type': item.get('source_type') or 'huggingface',
                'repo_id': item.get('repo_id') or '',
                'url': item.get('url') or '',
                'notes': item.get('notes') or '',
                'manual': False,
                'download_payload': {
                    'catalog_ids': [item['id']],
                    'mode': 'auto',
                    'also_cache_gpu': True,
                },
            })
        for item in resolved.get('manual') or []:
            missing_models.append({
                'catalog_id': None,
                'role': item.get('kind') or 'model',
                'name': item.get('filename') or '',
                'filename': item.get('filename') or '',
                'kind': item.get('kind') or 'other',
                'approx_gb': 0.0,
                'source_type': 'manual',
                'repo_id': '',
                'url': '',
                'notes': item.get('hint') or '',
                'manual': True,
                'download_payload': None,
            })

    missing_total_gb = round(sum(float(m.get('approx_gb') or 0.0) for m in missing_models), 2)
    downloadable_ids = [m['catalog_id'] for m in missing_models if m.get('catalog_id') and not m.get('manual')]
    batch_download_payload = (
        {
            'catalog_ids': downloadable_ids,
            'mode': 'auto',
            'also_cache_gpu': True,
        }
        if downloadable_ids
        else None
    )

    budget = cu_ledger.budget_status(now=now) if cu_ledger is not None else {
        'enabled': False,
        'status': 'ok',
        'session_used_cu': 0.0,
        'session_limit_cu': 5.0,
        'daily_used_cu': 0.0,
        'daily_limit_cu': 15.0,
        'action': 'block_new_jobs',
    }
    budget_ok, budget_warning = _evaluate_preflight_budget(budget, estimated_cu)
    models_ready = len(missing_models) == 0

    return {
        'recipe_id': recipe['id'] if recipe else None,
        'workflow_id': wf_id,
        'llm_preset_id': llm_preset_id,
        'title': title,
        'category': category,
        'recommended_gpu': recommended_gpu,
        'estimated_minutes': estimated_minutes,
        'ready': bool(models_ready and budget_ok),
        'models_ready': models_ready,
        'present_models': present_models,
        'missing_models': missing_models,
        'missing_total_gb': missing_total_gb,
        'batch_download_payload': batch_download_payload,
        'estimated_cu': estimated_cu,
        'budget_ok': budget_ok,
        'budget_warning': budget_warning,
        'budget': budget,
        'recommended_params': recommended_params,
    }
