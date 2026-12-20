import { createInitialDemoState, makeDemoArtworkSvg } from './demoData.js';
import { UNASSIGNED_PROJECT } from './galleryPagination.js';
import { isVideoTask, taskTypeBadge } from './taskData.js';
import { normalizeBudgetInput, RECOMMENDED_BUDGET_DEFAULTS } from './quickstartState.js';

const DEMO_QUICKSTART_RECIPES = [
  {
    id: 'fast-first-image',
    title: '轻量快速入门图',
    tagline: '低显存 T4 即可畅跑，仅 5.55 GB 依赖，5 分钟内跑出第一张高清二次元图',
    category: 'image',
    workflow_id: 'anima-base',
    llm_preset_id: null,
    recommended_gpu: 'T4',
    estimated_minutes: 4,
    estimated_cu_per_run: 0.15,
    total_model_gb: 5.55,
    required_models: [
      {
        catalog_id: 'anima-base-v1.0',
        role: '底模',
        name: 'Anima Base v1.0',
        filename: 'anima-base-v1.0.safetensors',
        kind: 'diffusion_models',
        approx_gb: 4.1,
        source_type: 'huggingface',
        repo_id: 'circlestone-labs/Anima',
        url: 'https://huggingface.co/circlestone-labs/Anima/resolve/main/split_files/diffusion_models/anima-base-v1.0.safetensors',
        notes: 'Anima Base 轻量动漫文生图底模',
        manual: false,
        download_payload: { catalog_ids: ['anima-base-v1.0'], mode: 'auto', also_cache_gpu: true },
      },
      {
        catalog_id: 'qwen-3-06b-base',
        role: '文本编码器',
        name: 'Qwen3-0.6B Text Encoder (Anima)',
        filename: 'qwen_3_06b_base.safetensors',
        kind: 'text_encoders',
        approx_gb: 1.2,
        source_type: 'huggingface',
        repo_id: 'circlestone-labs/Anima',
        url: 'https://huggingface.co/circlestone-labs/Anima/resolve/main/split_files/text_encoders/qwen_3_06b_base.safetensors',
        notes: 'Anima / AnimaYume 必需轻量文本编码器',
        manual: false,
        download_payload: { catalog_ids: ['qwen-3-06b-base'], mode: 'auto', also_cache_gpu: true },
      },
      {
        catalog_id: 'qwen-image-vae',
        role: 'VAE',
        name: 'Qwen Image VAE',
        filename: 'qwen_image_vae.safetensors',
        kind: 'vae',
        approx_gb: 0.25,
        source_type: 'huggingface',
        repo_id: 'circlestone-labs/Anima',
        url: 'https://huggingface.co/circlestone-labs/Anima/resolve/main/split_files/vae/qwen_image_vae.safetensors',
        notes: 'Anima / Krea-2 共用 VAE',
        manual: false,
        download_payload: { catalog_ids: ['qwen-image-vae'], mode: 'auto', also_cache_gpu: true },
      },
    ],
    default_params: {
      workflow: 'anima-base',
      workflow_id: 'anima-base',
      mode: 'custom',
      prompt: 'masterpiece, best quality, 1girl, sunlit cozy atelier, warm rim light, detailed eyes, clean anime illustration',
      negative_prompt: 'lowres, blurry, bad anatomy, extra fingers, watermark',
      width: 832,
      height: 1216,
      steps: 24,
      cfg: 4.0,
      sampler: 'er_sde',
      scheduler: 'simple',
      seed: -1,
      n: 1,
    },
  },
  {
    id: 'hq-moss-image',
    title: '高画质主力生图',
    tagline: 'L4 24GB 黄金主力方案，MOSS SFT INT8 中英提示词直出电影感构图与细腻光影',
    category: 'image',
    workflow_id: 'moss-sft',
    llm_preset_id: null,
    recommended_gpu: 'L4',
    estimated_minutes: 5,
    estimated_cu_per_run: 0.4,
    total_model_gb: 14.43,
    required_models: [
      {
        catalog_id: 'moss-image-sft-int8',
        role: '底模',
        name: 'MOSS Image SFT (INT8 ConvRot)',
        filename: 'moss_image_sft_int8_convrot.safetensors',
        kind: 'diffusion_models',
        approx_gb: 5.04,
        source_type: 'huggingface',
        repo_id: 'Comfy-Org/MOSS-Image',
        url: 'https://huggingface.co/Comfy-Org/MOSS-Image/resolve/main/diffusion_models/moss_image_sft_int8_convrot.safetensors',
        notes: 'MOSS 默认主力底模（L4 24GB 友好）',
        manual: false,
        download_payload: { catalog_ids: ['moss-image-sft-int8'], mode: 'auto', also_cache_gpu: true },
      },
      {
        catalog_id: 'qwen3.5-9b-int8-convrot',
        role: '文本编码器',
        name: 'Qwen3.5-9B Text Encoder (INT8 ConvRot)',
        filename: 'qwen3.5_9b_int8_convrot.safetensors',
        kind: 'text_encoders',
        approx_gb: 9.08,
        source_type: 'huggingface',
        repo_id: 'Comfy-Org/MOSS-Image',
        url: 'https://huggingface.co/Comfy-Org/MOSS-Image/resolve/main/text_encoders/qwen3.5_9b_int8_convrot.safetensors',
        notes: 'MOSS Image 必需文本编码器',
        manual: false,
        download_payload: { catalog_ids: ['qwen3.5-9b-int8-convrot'], mode: 'auto', also_cache_gpu: true },
      },
      {
        catalog_id: 'flux2-vae',
        role: 'VAE',
        name: 'FLUX.2 / MOSS VAE',
        filename: 'flux2-vae.safetensors',
        kind: 'vae',
        approx_gb: 0.31,
        source_type: 'huggingface',
        repo_id: 'Comfy-Org/MOSS-Image',
        url: 'https://huggingface.co/Comfy-Org/MOSS-Image/resolve/main/vae/flux2-vae.safetensors',
        notes: 'MOSS Image 必需 VAE',
        manual: false,
        download_payload: { catalog_ids: ['flux2-vae'], mode: 'auto', also_cache_gpu: true },
      },
    ],
    default_params: {
      workflow: 'moss-sft',
      workflow_id: 'moss-sft',
      mode: 'custom',
      prompt: '1girl, ink wash anime editorial illustration, lantern courtyard at twilight, warm golden rim light, crisp lineart, cinematic depth of field',
      negative_prompt: 'lowres, blurry, bad anatomy, extra fingers, text watermark',
      width: 896,
      height: 1280,
      steps: 28,
      cfg: 3.5,
      shift: 3.5,
      sampler: 'er_sde',
      scheduler: 'simple',
      seed: -1,
      n: 1,
    },
  },
  {
    id: 'h3-turbo-video',
    title: '短视频快速体验',
    tagline: 'MiniMax H3 INT8 + 8 步 Turbo 加速，上传关键帧即可生成带原生音效的 544×960 短视频',
    category: 'video',
    workflow_id: 'h3-fl2va-keyframes-8step-int8',
    llm_preset_id: null,
    recommended_gpu: 'G4',
    estimated_minutes: 6,
    estimated_cu_per_run: 1.2,
    total_model_gb: 40.8,
    required_models: [
      {
        catalog_id: 'minimax-h3-fl2va-int8',
        role: '视频底模',
        name: 'MiniMax H3 FL2VA (INT8)',
        filename: 'minimax_h3_fl2va_pruned_int8_convrot.safetensors',
        kind: 'diffusion_models',
        approx_gb: 20.0,
        source_type: 'huggingface',
        repo_id: 'Comfy-Org/MiniMax-H3',
        url: 'https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors',
        notes: 'MiniMax H3 FL2VA INT8 剪枝底模',
        manual: false,
        download_payload: { catalog_ids: ['minimax-h3-fl2va-int8'], mode: 'auto', also_cache_gpu: true },
      },
      {
        catalog_id: 'qwen3vl-32b-minimax-h3-awq',
        role: '视觉语言编码器',
        name: 'Qwen3-VL 32B MiniMax H3 AWQ',
        filename: 'qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors',
        kind: 'text_encoders',
        approx_gb: 19.0,
        source_type: 'huggingface',
        repo_id: 'Comfy-Org/MiniMax-H3',
        url: 'https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors',
        notes: 'H3 视频必备编码器',
        manual: false,
        download_payload: { catalog_ids: ['qwen3vl-32b-minimax-h3-awq'], mode: 'auto', also_cache_gpu: true },
      },
      {
        catalog_id: 'minimax-h3-audio-vae',
        role: '音频 VAE',
        name: 'MiniMax H3 Audio VAE',
        filename: 'minimax_h3_audio_vae_fp32.safetensors',
        kind: 'vae',
        approx_gb: 0.6,
        source_type: 'huggingface',
        repo_id: 'Comfy-Org/MiniMax-H3',
        url: 'https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_audio_vae_fp32.safetensors',
        notes: 'H3 原生音效 VAE',
        manual: false,
        download_payload: { catalog_ids: ['minimax-h3-audio-vae'], mode: 'auto', also_cache_gpu: true },
      },
      {
        catalog_id: 'minimax-h3-video-vae-int8',
        role: '视频 VAE（官方替代版）',
        name: 'MiniMax H3 Video VAE (INT8)',
        filename: 'minimax_h3_video_vae_int8_convrot.safetensors',
        alt_filenames: [],
        kind: 'vae',
        approx_gb: 0.5,
        source_type: 'huggingface',
        repo_id: 'Comfy-Org/MiniMax-H3',
        url: 'https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_video_vae_int8_convrot.safetensors',
        notes: '官方替代版：预填参数已自动将 video_vae 切换为官方 INT8 视频 VAE，替代原工作流中的第三方 dully_seamless 文件',
        manual: false,
        download_payload: { catalog_ids: ['minimax-h3-video-vae-int8'], mode: 'auto', also_cache_gpu: true },
      },
      {
        catalog_id: 'minimax-h3-fl2v-turbo-v12',
        role: '8步 Turbo LoRA',
        name: 'MiniMax H3 FL2V 8-Step Turbo',
        filename: 'minimax_h3_fl2v_turbo_8step_v1.2_768p_comfyui_bf16.safetensors',
        kind: 'loras',
        approx_gb: 0.7,
        source_type: 'huggingface',
        repo_id: 'Comfy-Org/MiniMax-H3',
        url: 'https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/loras/minimax_h3_fl2v_turbo_8step_v1.2_768p_comfyui_bf16.safetensors',
        notes: '8 步视频加速 LoRA',
        manual: false,
        download_payload: { catalog_ids: ['minimax-h3-fl2v-turbo-v12'], mode: 'auto', also_cache_gpu: true },
      },
    ],
    default_params: {
      workflow: 'h3-fl2va-keyframes-8step-int8',
      workflow_id: 'h3-fl2va-keyframes-8step-int8',
      mode: 'img2img',
      video_vae: 'minimax_h3_video_vae_int8_convrot.safetensors',
      prompt: 'Smooth cinematic camera push-in, gentle breeze moving hair and warm lantern glow, atmospheric ambient sound',
      steps: 8,
      duration_seconds: 5,
      fps: 24,
      seed: -1,
      n: 1,
    },
  },
  {
    id: 'private-llm-chat',
    title: '私有大模型对话体验',
    tagline: 'L4 24GB 高性价比私有对话与 OpenAI 兼容 API（支持思考模式，亦可在大模型页选 T4 4.6GB 轻量版）',
    category: 'llm',
    workflow_id: null,
    llm_preset_id: 'huihui-qwen3.8-27b-ud-q4-k-xl',
    recommended_gpu: 'L4',
    estimated_minutes: 5,
    estimated_cu_per_run: 0.4,
    total_model_gb: 16.2,
    required_models: [
      {
        catalog_id: 'huihui-qwen3.8-27b-ud-q4-k-xl',
        role: 'LLM 权重',
        name: 'Qwen3.8-27B 无审核 Huihui UD-Q4_K_XL',
        filename: 'Huihui-Qwen3.8-27B-abliterated-UD-Q4_K_XL.gguf',
        kind: 'llm',
        approx_gb: 16.2,
        source_type: 'huggingface',
        repo_id: 'huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF',
        url: 'https://huggingface.co/huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF/resolve/main/Huihui-Qwen3.8-27B-abliterated-UD-Q4_K_XL.gguf',
        notes: 'L4 24GB 通用无审核 Qwen3.8 GGUF',
        manual: false,
        download_payload: { catalog_ids: ['huihui-qwen3.8-27b-ud-q4-k-xl'], mode: 'auto', also_cache_gpu: true },
      },
    ],
    default_params: {
      preset_id: 'huihui-qwen3.8-27b-ud-q4-k-xl',
      gpu: 'L4',
      mode: 'temporary',
      ctx_size: 32768,
      enable_thinking: true,
      enable_vision: false,
    },
  },
];

function demoBudgetStatus() {
  const b = state.cuBudget || {
    enabled: false,
    session_limit_cu: 5.0,
    daily_limit_cu: 15.0,
    warn_ratio: 0.8,
    action: 'block_new_jobs',
    session_used_cu: 0.86,
    daily_used_cu: 2.34,
  };
  const sUsed = Number(b.session_used_cu || 0);
  const dUsed = Number(b.daily_used_cu || 0);
  const sLim = b.session_limit_cu ?? null;
  const dLim = b.daily_limit_cu ?? null;
  const warnRatio = Number(b.warn_ratio ?? 0.8);
  const sRatio = sLim ? Number((sUsed / sLim).toFixed(4)) : null;
  const dRatio = dLim ? Number((dUsed / dLim).toFixed(4)) : null;
  let status = 'ok';
  let exceededReason = null;
  let exceededBy = null;
  if (b.enabled) {
    const sExc = sLim !== null && sUsed >= sLim;
    const dExc = dLim !== null && dUsed >= dLim;
    if (sExc || dExc) {
      status = 'exceeded';
      const parts = [];
      if (sExc) parts.push(`单次会话已用 ${sUsed.toFixed(2)} / ${sLim.toFixed(2)} CU`);
      if (dExc) parts.push(`今日累计已用 ${dUsed.toFixed(2)} / ${dLim.toFixed(2)} CU`);
      exceededReason = parts.join('；');
      exceededBy = sExc && dExc ? 'both' : sExc ? 'session' : 'daily';
    } else if ((sRatio !== null && sRatio >= warnRatio) || (dRatio !== null && dRatio >= warnRatio)) {
      status = 'warning';
    }
  }
  return {
    enabled: Boolean(b.enabled),
    session_used_cu: Number(sUsed.toFixed(3)),
    session_limit_cu: sLim,
    daily_used_cu: Number(dUsed.toFixed(3)),
    daily_limit_cu: dLim,
    session_ratio: sRatio,
    daily_ratio: dRatio,
    session_remaining_cu: sLim !== null ? Number(Math.max(0, sLim - sUsed).toFixed(3)) : null,
    daily_remaining_cu: dLim !== null ? Number(Math.max(0, dLim - dUsed).toFixed(3)) : null,
    warn_ratio: warnRatio,
    status,
    action: b.action || 'block_new_jobs',
    exceeded_reason: exceededReason,
    exceeded_by: exceededBy,
    day: new Date().toISOString().slice(0, 10),
  };
}

function demoOAuthExpiryWarning() {
  const nowSec = Math.floor(Date.now() / 1000);
  const items = [];
  const colabList = Array.isArray(state.oauth?.colab_accounts) && state.oauth.colab_accounts.length
    ? state.oauth.colab_accounts
    : [state.oauth?.colab].filter(Boolean);
  for (const acc of colabList) {
    if (!acc?.configured || !acc.updated_at) continue;
    const days = Math.max(0, (nowSec - Number(acc.updated_at)) / 86400);
    if (days >= 5) {
      items.push({ purpose: 'colab', label: `Colab (${acc.label || acc.id || 'default'})`, days_since_auth: Number(days.toFixed(1)), level: days >= 7 ? 'expired' : 'warning' });
    }
  }
  if (state.oauth?.drive?.configured && state.oauth.drive.updated_at) {
    const days = Math.max(0, (nowSec - Number(state.oauth.drive.updated_at)) / 86400);
    if (days >= 5) {
      items.push({ purpose: 'drive', label: 'Google Drive', days_since_auth: Number(days.toFixed(1)), level: days >= 7 ? 'expired' : 'warning' });
    }
  }
  if (!items.length) return null;
  const worst = Math.max(...items.map(i => i.days_since_auth));
  const level = worst >= 7 ? 'expired' : 'warning';
  return {
    level,
    days_since_auth: worst,
    warn_days: 5,
    expire_days: 7,
    affected: items,
    message: level === 'expired'
      ? `OAuth 凭据距上次授权已满 ${worst} 天（≥ 7 天），建议立即在「设置 → 账号授权」重新授权续签。`
      : `OAuth 凭据距上次授权已 ${worst} 天，接近 GCP Testing 模式 7 天过期阈值，建议提前续签。`,
    setup_doc_url: 'https://github.com/zzoling/drawing-studio-release/blob/main/docs/OAUTH_SETUP.md',
  };
}

const getDefaultBaseUrl = () => {
  try {
    return import.meta?.env?.BASE_URL || '/';
  } catch {
    return '/';
  }
};

let state = createInitialDemoState(getDefaultBaseUrl());
const timers = new Set();

function clearTimers() {
  for (const id of timers) clearTimeout(id);
  timers.clear();
}

export function resetDemoState(baseUrl = getDefaultBaseUrl()) {
  clearTimers();
  state = createInitialDemoState(baseUrl);
  return state;
}

export function getDemoState() {
  return state;
}

const clone = value => structuredClone(value);

const dispatchBrowserEvent = (name, detail) => {
  if (typeof window !== 'undefined' && typeof CustomEvent !== 'undefined') {
    window.dispatchEvent(detail !== undefined ? new CustomEvent(name, { detail }) : new Event(name));
  }
};

function parseBody(options) {
  if (!options?.body) return {};
  if (typeof options.body === 'string') {
    try {
      return JSON.parse(options.body);
    } catch {
      return {};
    }
  }
  return options.body;
}

function projectSummaries() {
  const counts = new Map();
  let unassigned = 0;
  for (const name of state.customProjects) counts.set(name, 0);
  for (const item of state.gallery) {
    const p = (item.project || '').trim();
    if (!p) unassigned += 1;
    else counts.set(p, (counts.get(p) || 0) + 1);
  }
  const projects = Array.from(counts.entries())
    .sort((a, b) => a[0].localeCompare(b[0], 'zh-CN'))
    .map(([name, count]) => ({ name, count }));
  return { projects, total: state.gallery.length, unassigned_count: unassigned };
}

function buildTasksPage(searchParams) {
  const page = Math.max(1, Number(searchParams.get('page')) || 1);
  const limit = Math.max(1, Math.min(100, Number(searchParams.get('limit')) || 20));
  const statusFilter = searchParams.get('status') || '';
  const kindFilter = searchParams.get('kind') || '';
  const modelFilter = searchParams.get('model') || '';
  const dateFilter = searchParams.get('date') || '';
  const includeActive = searchParams.get('include_active') === 'true';

  const activeItems = state.tasks.filter(t => !['completed', 'failed', 'cancelled', 'interrupted', 'error'].includes(t.status));
  const filtered = state.tasks.filter(t => {
    if (statusFilter === 'active' && ['completed', 'failed', 'cancelled', 'interrupted', 'error'].includes(t.status)) return false;
    if (statusFilter && statusFilter !== 'active' && t.status !== statusFilter) return false;
    if (kindFilter) {
      const b = taskTypeBadge(t);
      if (kindFilter === 'video' && b.kind !== 'video') return false;
      if (kindFilter === 'image' && !['image', 'img2img', 'inpaint', 'hires'].includes(b.kind)) return false;
      if (kindFilter === 'refine' && !['video_refine', 'image_refine'].includes(b.kind)) return false;
    }
    if (modelFilter && t.params?.model !== modelFilter) return false;
    if (dateFilter && !(t.finished_at || t.created_at || '').startsWith(dateFilter)) return false;
    return true;
  });

  const total = filtered.length;
  const totalPages = Math.max(1, Math.ceil(total / limit));
  const clampedPage = Math.min(page, totalPages);
  const offset = (clampedPage - 1) * limit;
  const completedCount = state.tasks.filter(t => t.status === 'completed').length;
  const failedCount = state.tasks.filter(t => ['failed', 'error', 'interrupted'].includes(t.status)).length;
  const totalCu = state.tasks.reduce((sum, t) => sum + (Number(t.cu_cost) || 0), 0);
  const models = Array.from(new Set(state.tasks.map(t => t.params?.model).filter(Boolean)));

  return {
    items: clone(filtered.slice(offset, offset + limit)),
    ...(includeActive ? { active_items: clone(activeItems) } : {}),
    total,
    page: clampedPage,
    limit,
    total_pages: totalPages,
    has_more: clampedPage < totalPages,
    stats: {
      active: activeItems.length,
      completed: completedCount,
      failed: failedCount,
      total_cu: Number(totalCu.toFixed(2)),
      has_cu: true,
    },
    models,
  };
}

function buildGalleryPage(searchParams) {
  const page = Math.max(1, Number(searchParams.get('page')) || 1);
  const limit = Math.max(1, Math.min(200, Number(searchParams.get('limit')) || 36));
  const q = (searchParams.get('q') || '').trim().toLowerCase();
  const favorite = searchParams.get('favorite') === 'true';
  const project = searchParams.get('project') || '';
  const mediaType = searchParams.get('media_type') || '';
  const model = (searchParams.get('model') || '').trim().toLowerCase();
  const lora = (searchParams.get('lora') || '').trim().toLowerCase();
  const date = searchParams.get('date') || '';
  const tag = (searchParams.get('tag') || '').trim().toLowerCase();
  const order = searchParams.get('order') === 'asc' ? 'asc' : 'desc';

  const filtered = state.gallery.filter(item => {
    if (favorite && !item.favorite) return false;
    if (project === UNASSIGNED_PROJECT && (item.project || '').trim() !== '') return false;
    if (project && project !== UNASSIGNED_PROJECT && item.project !== project) return false;
    if (mediaType && item.media_type !== mediaType) return false;
    if (model && !String(item.params?.model || '').toLowerCase().includes(model)) return false;
    if (lora && !(item.params?.loras || []).some(l => JSON.stringify(l).toLowerCase().includes(lora))) return false;
    if (date && !String(item.created_at || '').startsWith(date)) return false;
    if (tag && !(item.tags || []).some(t => String(t).toLowerCase().includes(tag))) return false;
    if (q && !JSON.stringify(item).toLowerCase().includes(q)) return false;
    return true;
  });

  filtered.sort((a, b) => {
    const cmp = String(a.created_at || '').localeCompare(String(b.created_at || ''));
    return order === 'asc' ? cmp : -cmp;
  });

  const total = filtered.length;
  const totalPages = Math.max(1, Math.ceil(total / limit));
  const clampedPage = Math.min(page, totalPages);
  const offset = (clampedPage - 1) * limit;

  return {
    items: clone(filtered.slice(offset, offset + limit)),
    total,
    page: clampedPage,
    limit,
    total_pages: totalPages,
    has_more: clampedPage < totalPages,
  };
}

function scheduleTaskProgress(taskId) {
  const stepMs = [450, 950, 1550, 2200];
  const schedule = (delay, fn) => {
    const id = setTimeout(() => {
      timers.delete(id);
      fn();
    }, delay);
    timers.add(id);
  };

  schedule(stepMs[0], () => {
    const t = state.tasks.find(x => x.id === taskId);
    if (!t || t.status === 'cancelled') return;
    t.status = 'running';
    t.stage = 'running';
    const maxSteps = Number(t.params?.steps) || 28;
    t.progress = { value: Math.max(1, Math.round(maxSteps * 0.25)), max: maxSteps };
    dispatchBrowserEvent('studio:task-event', clone(t));
  });

  schedule(stepMs[1], () => {
    const t = state.tasks.find(x => x.id === taskId);
    if (!t || t.status === 'cancelled') return;
    const maxSteps = Number(t.params?.steps) || 28;
    t.progress = { value: Math.max(1, Math.round(maxSteps * 0.68)), max: maxSteps };
    dispatchBrowserEvent('studio:task-event', clone(t));
  });

  schedule(stepMs[2], () => {
    const t = state.tasks.find(x => x.id === taskId);
    if (!t || t.status === 'cancelled') return;
    t.stage = 'archiving';
    const maxSteps = Number(t.params?.steps) || 28;
    t.progress = { value: maxSteps, max: maxSteps };
    dispatchBrowserEvent('studio:task-event', clone(t));
  });

  schedule(stepMs[3], () => {
    const t = state.tasks.find(x => x.id === taskId);
    if (!t || t.status === 'cancelled') return;
    const n = ++state.seq;
    const isVid = isVideoTask(t);
    const w = Number(t.params?.width) || (isVid ? 1280 : 896);
    const h = Number(t.params?.height) || (isVid ? 736 : 1280);
    const proj = (t.params?.project || '').trim();
    if (proj && !state.customProjects.includes(proj)) state.customProjects.push(proj);

    const gid = `demo-gal-${n}`;
    const thumb = makeDemoArtworkSvg({
      title: String(t.params?.prompt || 'Demo 生成作品').slice(0, 26) || 'Demo 生成作品',
      subtitle: `${t.params?.workflow_id || t.params?.model || 'Drawing Studio'} · ${w}×${h}`,
      badge: isVid ? 'DEMO VIDEO' : 'DEMO OUTPUT',
      width: w,
      height: h,
      palette: isVid ? 'arctic' : n % 2 === 0 ? 'emerald' : 'courtyard',
      style: isVid ? 'video' : 'poster',
    });

    const newItem = {
      id: gid,
      filename: `demo_${n}.${isVid ? 'mp4' : 'png'}`,
      project: proj,
      album: proj,
      media_type: isVid ? 'video' : 'image',
      width: w,
      height: h,
      duration: isVid ? 3.0 : null,
      favorite: false,
      parent_id: null,
      tags: ['Demo生成', isVid ? '视频' : '图片'],
      archive_status: 'saved',
      local_cached: true,
      created_at: new Date().toISOString(),
      url: isVid ? `${state.baseUrl}demo/h3-sample.mp4` : thumb,
      preview_url: thumb,
      thumbnail_url: thumb,
      ...(isVid ? { media_url: `${state.baseUrl}demo/h3-sample.mp4` } : {}),
      params: clone(t.params),
    };

    state.gallery.unshift(newItem);
    state.runtime.queue_count = Math.max(0, state.runtime.queue_count - 1);
    t.status = 'completed';
    t.stage = 'completed';
    t.finished_at = new Date().toISOString();
    t.sync_seconds = 0;
    t.gen_seconds = isVid ? 18.6 : 12.4;
    t.duration_seconds = t.gen_seconds;
    t.cu_cost = isVid ? 0.05 : 0.02;
    state.runtime.quota.balance = Number(Math.max(0, state.runtime.quota.balance - t.cu_cost).toFixed(2));
    t.cu_balance_end = state.runtime.quota.balance;
    t.results = [clone(newItem)];

    dispatchBrowserEvent('studio:task-event', clone(t));
    dispatchBrowserEvent('studio:gallery-dirty');
    dispatchBrowserEvent('studio:gallery-changed');
  });
}

function submitTask(body) {
  const n = ++state.seq;
  const id = `demo-task-${n}`;
  const isVid = isVideoTask({ params: body });
  const task = {
    id,
    status: 'queued',
    stage: 'queued',
    gpu: state.runtime.gpu || 'G4',
    actual_gpu: state.runtime.actual_gpu || 'NVIDIA G4 (96 GB)',
    created_at: new Date().toISOString(),
    finished_at: null,
    sync_seconds: 0,
    gen_seconds: null,
    duration_seconds: null,
    cu_cost: isVid ? 0.05 : 0.02,
    progress: { value: 0, max: Number(body.steps) || 28 },
    params: clone({ ...body, seed: body.seed === -1 || body.seed == null ? 100000 + n : body.seed }),
    results: [],
  };
  state.tasks.unshift(task);
  state.runtime.queue_count += 1;
  scheduleTaskProgress(id);
  return clone(task);
}

export async function demoApi(rawPath, options = {}) {
  const method = String(options.method || 'GET').toUpperCase();
  const parsedUrl = new URL(rawPath, 'https://demo.local');
  const path = parsedUrl.pathname;
  const search = parsedUrl.searchParams;
  const body = parseBody(options);

  if (path === '/api/auth/login') return { ok: true };
  if (path === '/api/auth/status') return { authenticated: true };

  if (path === '/api/runtime' && method === 'GET') {
    if (state.runtime.state === 'ready') {
      state.runtime.uptime = (state.runtime.uptime || 0) + 1;
    }
    return clone(state.runtime);
  }
  if (path === '/api/runtime/gpus') return clone(state.gpus);
  if (path === '/api/runtime/logs') return clone(state.runtime.logs);

  if (!state.llmConfig) {
    state.llmConfig = {
      preset_id: 'qwen4-35b-a3b-l4-ninfer',
      engine: 'ninfer',
      ninfer_profile: 'l4_sm89',
      repo_id: 'SPK1337/Qwen4-35B-A3B-Uncensored-Unsloth-NInfer-v3',
      revision: '',
      filename: 'Qwen4-35B-A3B-Heretic-V2-UD-IQ4_XS-MTP1207-Q5_K-DFlash2-Q8_0-Vision.ninfer',
      aux_filename: 'Qwen4-Engram-IQ4_NL.ninfer',
      mmproj_filename: '',
      model_alias: 'qwen4-35b-a3b-uncensored',
      gpu: 'L4',
      mode: 'temporary',
      idle_minutes: 60,
      ctx_size: 262144,
      kv_cache_type: 'int8',
      parallel: 2,
      gpu_layers: 999,
      enable_thinking: true,
      enable_vision: true,
      high_ram: false,
      use_drive_cache: true,
      hf_endpoint: '',
      frp_enabled: false,
      frp_server_addr: '',
      frp_server_port: 7000,
      frp_remote_port: 7029,
      has_frp_token: false,
      has_hf_token: false,
      account_id: '',
      gpu_strategy: 'single',
      fallback_gpus: ['L4', 'A100', 'H100', 'G4'],
      min_vram_gb: 24,
      auto_retry: false,
      max_retries: 20,
      retry_interval: 30,
    };
  }
  if (!state.modelDownloads) {
    state.modelDownloads = [];
  }
  if (!state.llmRuntime) {
    state.llmRuntime = {
      state: 'off',
      gpu: 'L4',
      mode: 'temporary',
      engine: 'ninfer',
      model_alias: 'qwen4-35b-a3b-uncensored',
      colab_account: state.settings.active_colab_account || 'default',
      active_colab_account: state.settings.active_colab_account || 'default',
      uptime: 0,
      request_count: 0,
      active_requests: 0,
      quota: clone(state.runtime.quota),
      session_cu_used: null,
      rate_hourly: 0,
      total_cu_used: 0,
      shared_account: false,
      logs: [{ time: Math.floor(Date.now() / 1000), state: 'off', message: '[Demo] 大模型运行时待机中' }],
      config: clone(state.llmConfig),
      cu_breakdown: {
        image: { scope: 'image', label: '生图', active: state.runtime.state === 'ready', session_cu_used: null, rate_hourly: 0, total_cu_used: 0, history: [] },
        llm: { scope: 'llm', label: '大模型', active: false, session_cu_used: null, rate_hourly: 0, total_cu_used: 0, history: [] },
      },
    };
  }

  if (path === '/api/llm/presets') {
    return {
      presets: [
        {
          id: 'qwen4-35b-a3b-l4-ninfer',
          group: 'qwen4-ninfer',
          engine: 'ninfer',
          ninfer_profile: 'l4_sm89',
          label: 'Qwen4-35B-A3B 无审核 · L4 256K 性价比版（NInfer Heretic V2 IQ4_XS · ~147 tok/s）',
          repo_id: 'SPK1337/Qwen4-35B-A3B-Uncensored-Unsloth-NInfer-v3',
          filename: 'Qwen4-35B-A3B-Heretic-V2-UD-IQ4_XS-MTP1207-Q5_K-DFlash2-Q8_0-Vision.ninfer',
          aux_filename: 'Qwen4-Engram-IQ4_NL.ninfer',
          model_alias: 'qwen4-35b-a3b-uncensored',
          size_gb: 21.96,
          aux_gb: 11.52,
          vram_estimate_gb: 19.3,
          recommended_gpu: 'L4',
          default_ctx_size: 262144,
          default_kv_cache_type: 'int8',
          default_parallel: 2,
          default_enable_vision: true,
          uncensored: true,
          notes: 'dsh 线上 L4 验证方案（2.73 CU/h）：~147 tok/s，2×256K 上下文',
        },
        {
          id: 'qwen4-35b-a3b-g4-ninfer',
          group: 'qwen4-ninfer',
          engine: 'ninfer',
          ninfer_profile: 'g4_sm120a',
          label: 'Qwen4-35B-A3B 无审核 · G4 96GB 满血 512K 版（NInfer AllowA4 · ~432 tok/s）',
          repo_id: 'Gabt123/Qwen4-35B-A3B-Heretic-NVFP4-NInfer-V3',
          revision: 'AllowA4',
          filename: 'qwen4_35b_a3b_heretic_allowA4.ninfer',
          model_alias: 'qwen4-35b-a3b-uncensored',
          size_gb: 33.7,
          vram_estimate_gb: 45.0,
          recommended_gpu: 'G4',
          default_ctx_size: 524288,
          default_kv_cache_type: 'nvfp4',
          default_parallel: 12,
          default_enable_vision: true,
          uncensored: true,
          notes: 'dsh 96GB G4 满血方案：sm_120a + AllowA4 NVFP4，单路 ~432 tok/s，12×512K',
        },
        {
          id: 'essay-humanizer-v2-4b-grpo-q8',
          group: 'essay-humanizer',
          engine: 'llama_cpp',
          label: 'Essay Humanizer v2.0 · 4B GRPO Q8_0（论文/工科摘要去 AI 味 · 52/52 人工 · T4 可跑）',
          repo_id: 'HiggsQi/essay-humanizer',
          filename: 'v2.0/qwen3.5-4b-base-gguf/Qwen3.5-4B-Base.Q8_0.gguf',
          model_alias: 'essay-humanizer-v2-4b',
          size_gb: 4.61,
          mmproj_gb: 0.0,
          recommended_gpu: 'T4',
          default_ctx_size: 16384,
          default_kv_cache_type: 'q8_0',
          default_parallel: 4,
          default_enable_thinking: false,
          default_enable_vision: false,
          uncensored: false,
          notes: 'HiggsQi 开源 v2.0 满贯版，仅 4.61 GB，免费 T4 16GB / L4 秒起',
        },
        {
          id: 'essay-humanizer-v2-9b-grpo-q4',
          group: 'essay-humanizer',
          engine: 'llama_cpp',
          label: 'Essay Humanizer v2.0 · 9B GRPO Q4_K_M（深度论文去 AI 味 · T4/L4 可跑）',
          repo_id: 'HiggsQi/essay-humanizer',
          filename: 'v2.0/qwen3.5-9b-base-gguf/Qwen3.5-9B-Base.Q4_K_M.gguf',
          model_alias: 'essay-humanizer-v2-9b',
          size_gb: 5.83,
          mmproj_gb: 0.0,
          recommended_gpu: 'T4',
          default_ctx_size: 16384,
          default_kv_cache_type: 'q8_0',
          default_parallel: 4,
          default_enable_thinking: false,
          default_enable_vision: false,
          uncensored: false,
          notes: 'HiggsQi 开源 v2.0 9B GRPO 版本，5.83 GB',
        },
        {
          id: 'huihui-qwen3.8-27b-ud-q4-k-xl',
          group: 'qwen3.8-gguf',
          engine: 'llama_cpp',
          label: 'Qwen3.8-27B 无审核 · Huihui UD-Q4_K_XL（推荐 L4）',
          repo_id: 'huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF',
          filename: 'Huihui-Qwen3.8-27B-abliterated-UD-Q4_K_XL.gguf',
          mmproj_filename: 'mmproj-model-bf16.gguf',
          model_alias: 'qwen3.8-27b-uncensored',
          size_gb: 16.2,
          mmproj_gb: 0.87,
          recommended_gpu: 'L4',
          default_ctx_size: 32768,
          uncensored: true,
          notes: 'Demo 预设：16.2 GB 适配 24 GB L4',
        },
      ],
      default_config: clone(state.llmConfig),
    };
  }
  if (path === '/api/llm/deploy-script') {
    const pid = search.get('preset_id') || state.llmConfig.preset_id || 'qwen4-35b-a3b-l4-ninfer';
    return {
      cli_command: `python3 ops/deploy_llm.py --base-url "https://demo.drawing-studio.local" --preset ${pid} --gpu ${state.llmConfig.gpu || 'L4'} --mode persistent --auto-retry --smoke-test`,
      colab_script: `# Demo 预设 ${pid}\nfrom colab.llm_bootstrap import bootstrap_llm\nbootstrap_llm({"preset_id": "${pid}"})\n`,
      config: clone(state.llmConfig),
    };
  }
  if (path === '/api/llm/runtime' && method === 'GET') {
    state.llmRuntime.config = clone(state.llmConfig);
    state.llmRuntime.quota = clone(state.runtime.quota);
    return clone(state.llmRuntime);
  }
  if (path === '/api/llm/runtime/gpus') return clone(state.gpus);
  if (path === '/api/llm/runtime/logs') return { logs: clone(state.llmRuntime.logs), server_log: '[Demo] llama-server ready on 127.0.0.1:8080' };
  if (path === '/api/llm/config' && method === 'PATCH') {
    state.llmConfig = { ...state.llmConfig, ...body };
    delete state.llmConfig.hf_token;
    state.llmRuntime.config = clone(state.llmConfig);
    state.llmRuntime.model_alias = state.llmConfig.model_alias;
    return { ok: true, config: clone(state.llmConfig) };
  }
  if (path === '/api/gpu/lease' && method === 'GET') {
    const leases = {};
    if (state.runtime?.endpoint) {
      leases.image = {
        endpoint: state.runtime.endpoint,
        gpu: state.runtime.gpu || 'G4',
        actual_gpu: state.runtime.actual_gpu || state.runtime.gpu || 'G4',
        owner_scope: 'image',
      };
    }
    if (state.llmRuntime?.endpoint) {
      leases.llm = {
        endpoint: state.llmRuntime.endpoint,
        gpu: state.llmRuntime.gpu || 'L4',
        actual_gpu: state.llmRuntime.actual_gpu || state.llmRuntime.gpu || 'L4',
        owner_scope: 'llm',
      };
    }
    return { switching: null, leases, workloads: ['image', 'llm'] };
  }
  if (
    (path === '/api/gpu/switch' || path === '/api/llm/runtime/adopt-image' || path === '/api/runtime/adopt-llm') &&
    method === 'POST'
  ) {
    const budget = demoBudgetStatus();
    if (budget.enabled && budget.status === 'exceeded' && budget.action !== 'warn_only') {
      throw new Error(`CU 预算硬熔断已拦截同卡切换：${budget.exceeded_reason}。请前往「机器与额度 → CU 预算硬熔断」调高上限或关闭熔断后重试。`);
    }
    const target = path === '/api/llm/runtime/adopt-image'
      ? 'llm'
      : path === '/api/runtime/adopt-llm'
        ? 'image'
        : String(body?.target || '').trim().toLowerCase();
    const nowSec = Math.floor(Date.now() / 1000);
    if (target === 'llm') {
      if (state.runtime.state !== 'ready') throw new Error('绘图侧没有处于就绪状态的 GPU 实例');
      if (state.llmRuntime.state === 'ready' || state.llmRuntime.endpoint) throw new Error('大模型侧已持有活跃 GPU 实例');
      const gpuId = state.runtime.gpu || 'G4';
      const actualGpu = state.runtime.actual_gpu || `NVIDIA ${gpuId}`;
      const ep = state.runtime.endpoint || `demo-ep-${nowSec}`;
      const memTotal = state.runtime.memory_total || 96 * 1073741824;
      state.runtime = {
        ...state.runtime,
        state: 'off',
        endpoint: null,
        runtime_id: null,
        memory_used: 0,
        queue_count: 0,
        logs: [...state.runtime.logs, { time: nowSec, state: 'off', message: '[Demo] 同卡切换至 LLM（未退卡）' }],
      };
      state.llmRuntime = {
        ...state.llmRuntime,
        state: 'ready',
        endpoint: ep,
        runtime_id: ep,
        gpu: gpuId,
        actual_gpu: actualGpu,
        model_alias: body?.model_alias || state.llmConfig.model_alias || 'qwen3.8-27b-uncensored',
        memory_used: Math.round(Math.min(memTotal * 0.65, 19.8 * 1073741824)),
        memory_total: memTotal,
        uptime: 12,
        rate_hourly: 4.82,
        session_cu_used: 0.01,
        config: clone(state.llmConfig),
        logs: [...state.llmRuntime.logs, { time: nowSec, state: 'ready', message: `[Demo] 同卡接管绘图 ${gpuId} 就绪` }],
      };
      return { ...clone(state.llmRuntime), switched_from: 'image', switched_to: 'llm' };
    }
    if (target === 'image') {
      if (state.llmRuntime.state !== 'ready') throw new Error('大模型侧没有处于就绪状态的 GPU 实例');
      if (state.runtime.state === 'ready' || state.runtime.endpoint) throw new Error('绘图侧已持有活跃 GPU 实例');
      const gpuId = state.llmRuntime.gpu || 'L4';
      const actualGpu = state.llmRuntime.actual_gpu || `NVIDIA ${gpuId}`;
      const ep = state.llmRuntime.endpoint || `demo-ep-${nowSec}`;
      const memTotal = state.llmRuntime.memory_total || 24 * 1073741824;
      state.llmRuntime = {
        ...state.llmRuntime,
        state: 'off',
        endpoint: null,
        runtime_id: null,
        memory_used: 0,
        rate_hourly: 0,
        logs: [...state.llmRuntime.logs, { time: nowSec, state: 'off', message: '[Demo] 同卡切换至绘图（未退卡）' }],
      };
      state.runtime = {
        ...state.runtime,
        state: 'ready',
        endpoint: ep,
        runtime_id: ep,
        gpu: gpuId,
        actual_gpu: actualGpu,
        mode: body?.mode || state.runtime.mode || 'temporary',
        memory_used: Math.round(memTotal * 0.28),
        memory_total: memTotal,
        uptime: 12,
        error: '',
        logs: [...state.runtime.logs, { time: nowSec, state: 'ready', message: `[Demo] 同卡接管 LLM ${gpuId} 就绪` }],
      };
      return { ...clone(state.runtime), switched_from: 'llm', switched_to: 'image' };
    }
    throw new Error('target 仅支持 "llm" 或 "image"');
  }
  if (path.startsWith('/api/llm/runtime/') && method === 'POST') {
    const action = path.split('/').pop();
    const nowSec = Math.floor(Date.now() / 1000);
    if (action === 'stop' || action === 'reset') {
      state.llmRuntime = {
        ...state.llmRuntime,
        state: 'off',
        memory_used: 0,
        rate_hourly: 0,
        logs: [...state.llmRuntime.logs, { time: nowSec, state: 'off', message: `[Demo] LLM ${action}` }],
      };
    } else {
      if (action === 'start' || action === 'restart') {
        const budget = demoBudgetStatus();
        if (budget.enabled && budget.status === 'exceeded' && budget.action !== 'warn_only') {
          throw new Error(`CU 预算硬熔断已拦截操作：${budget.exceeded_reason}。请前往「机器与额度 → CU 预算硬熔断」调高上限或关闭熔断后重试。`);
        }
      }
      state.llmConfig = { ...state.llmConfig, ...body };
      delete state.llmConfig.hf_token;
      state.llmRuntime = {
        ...state.llmRuntime,
        state: 'ready',
        gpu: state.llmConfig.gpu || 'L4',
        actual_gpu: `NVIDIA ${state.llmConfig.gpu || 'L4'}`,
        model_alias: state.llmConfig.model_alias || 'qwen3.8-27b-uncensored',
        memory_used: Math.round(19.8 * 1073741824),
        memory_total: 24 * 1073741824,
        uptime: 18,
        rate_hourly: 4.82,
        session_cu_used: 0.02,
        config: clone(state.llmConfig),
        logs: [...state.llmRuntime.logs, { time: nowSec, state: 'ready', message: `[Demo] LLM ${action} ready` }],
      };
    }
    return clone(state.llmRuntime);
  }
  if (path === '/api/cu/summary') {
    return {
      scopes: clone(state.llmRuntime.cu_breakdown),
      learned_gpu_rates: { L4: 4.82, G4: 12.0 },
      combined_total_cu_used: 0,
      budget: demoBudgetStatus(),
    };
  }
  if (path === '/api/cu/budget') {
    if (method === 'PUT') {
      const check = normalizeBudgetInput(body);
      if (!check.ok) throw new Error(check.error);
      state.cuBudget = {
        ...state.cuBudget,
        ...check.value,
      };
      return demoBudgetStatus();
    }
    return demoBudgetStatus();
  }
  if (path === '/api/cu/reset-totals' && method === 'POST') {
    return { scopes: clone(state.llmRuntime.cu_breakdown), combined_total_cu_used: 0, budget: demoBudgetStatus() };
  }
  if (path === '/api/quickstart/status' && method === 'GET') {
    const colabAccounts = Array.isArray(state.oauth?.colab_accounts) && state.oauth.colab_accounts.length
      ? state.oauth.colab_accounts
      : [state.oauth?.colab].filter(Boolean);
    const configuredColabs = colabAccounts.filter(a => a?.configured);
    const driveReady = Boolean(state.oauth?.drive?.configured);
    const budget = demoBudgetStatus();
    const hasGeneratedBefore = (state.gallery?.length || 0) > 0 || (state.tasks || []).some(t => t.status === 'completed');
    return {
      oauth: {
        colab_account_count: configuredColabs.length,
        total_colab_slots: colabAccounts.length,
        colab_ready: configuredColabs.length > 0,
        drive_ready: driveReady,
        ready: configuredColabs.length > 0 && driveReady,
        active_colab_account: state.settings?.active_colab_account || 'default',
        colab_email: state.oauth?.colab?.account_email || '',
        drive_email: state.oauth?.drive?.account_email || '',
      },
      oauth_expiry_warning: demoOAuthExpiryWarning(),
      models: {
        total_count: state.models.length,
        ready_count: state.models.filter(m => m.status === 'ready').length,
        has_base_model: state.models.some(m => ['checkpoint', 'checkpoints', 'diffusion_models', 'unet', 'llm'].includes(m.kind)),
      },
      cu_budget: budget,
      cu_budget_enabled: budget.enabled,
      has_generated_before: hasGeneratedBefore,
      should_expand_default: !hasGeneratedBefore,
      runtime: {
        image_state: state.runtime?.state || 'off',
        llm_state: state.llmRuntime?.state || 'off',
      },
      recommended_budget: { ...RECOMMENDED_BUDGET_DEFAULTS },
    };
  }
  if (path === '/api/quickstart/recipes' && method === 'GET') {
    return {
      recipes: clone(DEMO_QUICKSTART_RECIPES),
      recommended_budget: { ...RECOMMENDED_BUDGET_DEFAULTS },
    };
  }
  if (path === '/api/quickstart/preflight' && method === 'POST') {
    const recipe = DEMO_QUICKSTART_RECIPES.find(r => r.id === body.recipe_id || (body.workflow_id && r.workflow_id === body.workflow_id));
    if (!recipe) throw new Error(`未找到入门配方：${body.recipe_id || body.workflow_id || ''}`);
    const installedNames = new Set();
    for (const m of state.models) {
      if (m.filename) installedNames.add(String(m.filename).toLowerCase());
      if (m.id) installedNames.add(String(m.id).toLowerCase());
    }
    const present = [];
    const missing = [];
    for (const req of recipe.required_models) {
      const cands = [req.filename, req.catalog_id, ...(req.alt_filenames || [])].filter(Boolean).map(s => String(s).toLowerCase());
      const matched = state.models.find(m => cands.includes(String(m.filename || '').toLowerCase()) || cands.includes(String(m.id || '').toLowerCase()));
      if (matched) {
        present.push({
          catalog_id: req.catalog_id,
          role: req.role,
          name: req.name,
          filename: matched.filename || req.filename,
          kind: matched.kind || req.kind,
          approx_gb: req.approx_gb,
          status: matched.status || 'drive',
          model_id: matched.id,
        });
      } else {
        missing.push(clone(req));
      }
    }
    const missingGb = Number(missing.reduce((acc, m) => acc + (Number(m.approx_gb) || 0), 0).toFixed(2));
    const downloadableIds = missing.filter(m => m.catalog_id && !m.manual).map(m => m.catalog_id);
    const budget = demoBudgetStatus();
    const est = Number(recipe.estimated_cu_per_run || 0);
    let budgetOk = true;
    let budgetWarning = null;
    if (budget.enabled) {
      if (budget.status === 'exceeded') {
        budgetOk = budget.action === 'warn_only';
        budgetWarning = `当前 CU 预算已超限（${budget.exceeded_reason}）`;
      } else if (
        (budget.session_remaining_cu !== null && est > budget.session_remaining_cu) ||
        (budget.daily_remaining_cu !== null && est > budget.daily_remaining_cu)
      ) {
        budgetOk = budget.action === 'warn_only';
        budgetWarning = `预计本次消耗约 ${est.toFixed(2)} CU，超出当前预算余量。`;
      } else if (budget.status === 'warning') {
        budgetWarning = `预算已接近预警线，预计本次消耗约 ${est.toFixed(2)} CU。`;
      }
    }
    const modelsReady = missing.length === 0;
    return {
      recipe_id: recipe.id,
      workflow_id: recipe.workflow_id,
      llm_preset_id: recipe.llm_preset_id,
      title: recipe.title,
      category: recipe.category,
      recommended_gpu: recipe.recommended_gpu,
      estimated_minutes: recipe.estimated_minutes,
      ready: modelsReady && budgetOk,
      models_ready: modelsReady,
      present_models: present,
      missing_models: missing,
      missing_total_gb: missingGb,
      batch_download_payload: downloadableIds.length ? { catalog_ids: downloadableIds, mode: 'auto', also_cache_gpu: true } : null,
      estimated_cu: est,
      budget_ok: budgetOk,
      budget_warning: budgetWarning,
      budget,
      recommended_params: clone(recipe.default_params),
    };
  }
  if (path.startsWith('/api/runtime/') && method === 'POST') {
    const action = path.split('/').pop();
    const nowSec = Math.floor(Date.now() / 1000);
    if (action === 'stop') {
      state.runtime = {
        ...state.runtime,
        state: 'off',
        memory_used: 0,
        queue_count: 0,
        logs: [...state.runtime.logs, { time: nowSec, message: '[Demo] Runtime stopped cleanly' }],
      };
    } else if (action === 'start' || action === 'restart' || action === 'reset') {
      if (action === 'start' || action === 'restart') {
        const budget = demoBudgetStatus();
        if (budget.enabled && budget.status === 'exceeded' && budget.action !== 'warn_only') {
          throw new Error(`CU 预算硬熔断已拦截操作：${budget.exceeded_reason}。请前往「机器与额度 → CU 预算硬熔断」调高上限或关闭熔断后重试。`);
        }
      }
      const nextGpu = body.gpu || state.runtime.gpu || 'G4';
      const gpuMeta = state.gpus.gpus.find(g => g.id === nextGpu);
      const memGb = gpuMeta?.memory || 96;
      const candidateGpus = Array.isArray(body.fallback_gpus) && body.fallback_gpus.length
        ? body.fallback_gpus
        : [nextGpu];
      const nextAccount = body.account_id || state.settings.active_colab_account || 'default';
      const nextHighRam = body.high_ram !== undefined ? Boolean(body.high_ram) : Boolean(state.settings.high_ram);
      state.settings = { ...state.settings, active_colab_account: nextAccount, high_ram: nextHighRam };
      state.runtime = {
        ...state.runtime,
        state: 'ready',
        gpu: nextGpu,
        actual_gpu: gpuMeta?.name || `NVIDIA ${nextGpu}`,
        mode: body.mode || state.runtime.mode || 'temporary',
        high_ram: nextHighRam,
        colab_account: nextAccount,
        active_colab_account: nextAccount,
        gpu_strategy: body.gpu_strategy || 'single',
        candidate_gpus: candidateGpus,
        min_vram_gb: Number(body.min_vram_gb) || 0,
        retry_attempt: 0,
        retry_max: body.auto_retry ? Number(body.max_retries || 20) : 0,
        retry_interval: Number(body.retry_interval || 30),
        next_retry_at: null,
        current_target_gpu: nextGpu,
        memory_used: Math.round(memGb * 0.28 * 1073741824),
        memory_total: memGb * 1073741824,
        uptime: action === 'start' ? 12 : state.runtime.uptime || 120,
        error: '',
        logs: [...state.runtime.logs, { time: nowSec, message: `[Demo] Runtime ${action} (${body.gpu_strategy || 'single'}) -> ${gpuMeta?.name || nextGpu} ready` }],
      };
    }
    return clone(state.runtime);
  }

  if (path === '/api/settings') {
    if (method === 'PATCH') {
      const next = { ...body };
      delete next.password;
      state.settings = { ...state.settings, ...next };
    }
    return clone(state.settings);
  }

  if (path === '/api/keys') {
    if (method === 'POST') {
      const id = `key-demo-${++state.seq}`;
      const token = `ds-demo_${Math.random().toString(36).slice(2, 14)}`;
      const row = { id, name: body.name || '未命名密钥', prefix: token.slice(0, 10), revoked: false };
      state.keys.unshift(row);
      return { ...row, key: token };
    }
    return clone(state.keys);
  }
  if (path.startsWith('/api/keys/') && method === 'DELETE') {
    const id = decodeURIComponent(path.split('/').pop());
    state.keys = state.keys.filter(k => k.id !== id);
    return { ok: true };
  }
  if (path === '/api/requests') return clone(state.requests);

  if (path === '/api/models') return clone(state.models);
  if (path === '/api/models/catalog') {
    const installedSet = new Set(state.models.map(m => m.filename || m.name));
    const demoCat = [
      { id: 'moss-image-sft-int8', name: 'MOSS Image SFT (INT8)', filename: 'moss_image_sft_int8_convrot.safetensors', kind: 'diffusion_models', category: 'image', approx_gb: 5.04, notes: 'MOSS 主力底模' },
      { id: 'qwen3.5-9b-int8-convrot', name: 'Qwen3.5-9B Encoder (INT8)', filename: 'qwen3.5_9b_int8_convrot.safetensors', kind: 'text_encoders', category: 'image', approx_gb: 9.08, notes: 'MOSS 文本编码器' },
      { id: 'flux2-vae', name: 'FLUX.2 VAE', filename: 'flux2-vae.safetensors', kind: 'vae', category: 'image', approx_gb: 0.31, notes: 'MOSS VAE' },
      { id: 'minimax-h3-fl2va-int8', name: 'MiniMax H3 FL2VA INT8', filename: 'minimax_h3_fl2va_pruned_int8_convrot.safetensors', kind: 'diffusion_models', category: 'video', approx_gb: 20.0, notes: 'H3 视频底模' },
      { id: 'rife49', name: 'RIFE 4.9 补帧权重', filename: 'rife49.pth', kind: 'vfi_models', category: 'video', approx_gb: 0.04, notes: '24fps 补帧' },
      { id: 'qwen4-heretic-v2-iq4xs-ninfer', name: 'Qwen4-35B-A3B Heretic V2 IQ4_XS', filename: 'Qwen4-35B-A3B-Heretic-V2-UD-IQ4_XS-MTP1207-Q5_K-DFlash2-Q8_0-Vision.ninfer', kind: 'llm', category: 'llm', approx_gb: 21.96, notes: 'L4 256K NInfer 主模型' },
      { id: 'qwen4-engram-iq4nl-ninfer', name: 'Qwen4 Engram IQ4_NL', filename: 'Qwen4-Engram-IQ4_NL.ninfer', kind: 'llm', category: 'llm', approx_gb: 11.52, notes: 'L4 RAM 词表' },
      { id: 'essay-humanizer-v2-4b-q8', name: 'Essay Humanizer v2.0 4B Q8_0', filename: 'Qwen3.5-4B-Base.Q8_0.gguf', kind: 'llm', category: 'llm', approx_gb: 4.61, notes: '52/52 去 AI 味满贯版' },
      { id: 'essay-humanizer-v2-9b-q4', name: 'Essay Humanizer v2.0 9B Q4_K_M', filename: 'Qwen3.5-9B-Base.Q4_K_M.gguf', kind: 'llm', category: 'llm', approx_gb: 5.83, notes: '9B 去 AI 味版本' },
    ].map(m => ({ ...m, installed: installedSet.has(m.filename) }));
    const packs = [
      { id: 'moss-sft', name: 'MOSS SFT 入门套装', category: 'image', description: 'MOSS SFT INT8 + Qwen3.5-9B + FLUX.2 VAE', model_ids: ['moss-image-sft-int8', 'qwen3.5-9b-int8-convrot', 'flux2-vae'], total_gb: 14.43, missing_count: 0 },
      { id: 'qwen4-l4-ninfer', name: 'Qwen4-35B-A3B L4 256K NInfer', category: 'llm', description: 'Heretic V2 IQ4_XS + Engram IQ4_NL (~147 tok/s)', model_ids: ['qwen4-heretic-v2-iq4xs-ninfer', 'qwen4-engram-iq4nl-ninfer'], total_gb: 33.48, missing_count: 2 },
      { id: 'essay-humanizer-v2', name: 'Essay Humanizer v2.0 论文去 AI 味', category: 'llm', description: '4B Q8_0 (52/52 人工) + 9B Q4_K_M', model_ids: ['essay-humanizer-v2-4b-q8', 'essay-humanizer-v2-9b-q4'], total_gb: 10.44, missing_count: 2 },
    ];
    return {
      models: demoCat,
      packs,
      active_colab_ready: { draw_ready: state.runtime.state === 'ready', llm_ready: state.llmRuntime.state === 'ready' },
    };
  }
  if (path.startsWith('/api/models/workflow-missing/')) {
    return { already_installed: [{ filename: 'moss_image_sft_int8_convrot.safetensors', kind: 'diffusion_models' }], downloadable: [], manual: [] };
  }
  if (path === '/api/models/downloads' && method === 'GET') {
    return { jobs: clone(state.modelDownloads || []) };
  }
  if (path === '/api/models/downloads' && method === 'POST') {
    const catalogIds = Array.isArray(body.catalog_ids) ? body.catalog_ids : [];
    const reqMap = new Map();
    for (const r of DEMO_QUICKSTART_RECIPES) {
      for (const rm of r.required_models) reqMap.set(rm.catalog_id, rm);
    }
    const jobs = [];
    const targets = catalogIds.length ? catalogIds : [body.filename || body.pack_id || 'demo_model.safetensors'];
    for (const target of targets) {
      const meta = reqMap.get(target);
      const id = `dl_demo_${++state.seq}`;
      const filename = meta?.filename || target;
      const kind = meta?.kind || body.kind || 'llm';
      const job = {
        id,
        name: meta?.name || filename,
        filename,
        kind,
        mode: body.mode === 'colab' ? 'colab' : 'server',
        status: 'completed',
        downloaded_bytes: Math.round((meta?.approx_gb || 0.1) * 1024 * 1024 * 1024),
        total_bytes: Math.round((meta?.approx_gb || 0.1) * 1024 * 1024 * 1024),
        progress: 100.0,
        speed_bps: 0,
        eta_seconds: 0,
        skipped: false,
        created_at: Math.floor(Date.now() / 1000),
      };
      jobs.push(job);
      if (meta && !state.models.some(m => m.id === meta.catalog_id || m.filename === meta.filename)) {
        state.models.push({
          id: meta.catalog_id,
          name: meta.name,
          filename: meta.filename,
          kind: meta.kind,
          family: meta.role || 'QuickStart',
          size: job.total_bytes,
          status: body.also_cache_gpu ? 'ready' : 'drive',
          installed_in_comfy: Boolean(body.also_cache_gpu),
          favorite: false,
          tags: ['QuickStart'],
          description: meta.notes || '',
        });
      }
    }
    state.modelDownloads = [...jobs, ...(state.modelDownloads || [])];
    return { jobs: clone(jobs), skipped: [], manual: [] };
  }
  if (path.startsWith('/api/models/downloads/')) {
    const parts = path.split('/').filter(Boolean);
    const id = decodeURIComponent(parts[3] || '');
    if (method === 'DELETE') {
      state.modelDownloads = (state.modelDownloads || []).filter(j => (id === 'completed' ? ['queued', 'downloading'].includes(j.status) : j.id !== id));
      return { ok: true };
    }
    const job = (state.modelDownloads || []).find(j => j.id === id);
    if (!job) throw new Error(`找不到下载任务 ${id}`);
    if (parts[4] === 'cancel') job.status = 'cancelled';
    if (parts[4] === 'retry') job.status = 'completed';
    return clone(job);
  }
  if (path === '/api/models/scan' && method === 'POST') return { ok: true, added: 0, total: state.models.length };
  if (path === '/api/models/sync-batch' && method === 'POST') {
    const ids = Array.isArray(body.ids) ? body.ids : [];
    for (const m of state.models) {
      if (ids.includes(m.id)) {
        m.status = 'ready';
        m.installed_in_comfy = true;
      }
    }
    return { ok: true, started: ids };
  }
  if (path.startsWith('/api/models/')) {
    const parts = path.split('/').filter(Boolean);
    const id = decodeURIComponent(parts[2] || '');
    const model = state.models.find(m => m.id === id);
    if (!model) throw new Error(`找不到模型 ${id}`);
    if (parts[3] === 'sync' && parts[4] === 'cancel' && method === 'POST') {
      model.status = model.installed_in_comfy ? 'ready' : 'drive';
      return clone(model);
    }
    if (parts[3] === 'sync' && method === 'POST') {
      model.status = 'ready';
      model.installed_in_comfy = true;
      return clone(model);
    }
    if (parts[3] === 'cache' && method === 'DELETE') {
      model.status = 'drive';
      model.installed_in_comfy = false;
      return { ok: true };
    }
    if (parts.length === 3 && method === 'PATCH') {
      Object.assign(model, body);
      return clone(model);
    }
    if (parts.length === 3 && method === 'DELETE') {
      state.models = state.models.filter(m => m.id !== id);
      return { ok: true };
    }
  }

  if (path === '/api/workflows') {
    if (method === 'POST') {
      const next = { ...body, id: body.id || `custom-${++state.seq}`, builtin: false, version: (body.version || 0) + 1 };
      const idx = state.workflows.findIndex(w => w.id === next.id);
      if (idx === -1) state.workflows.push(next);
      else state.workflows[idx] = next;
      return clone(next);
    }
    return clone(state.workflows);
  }
  if (path === '/api/workflows/sync-defaults' && method === 'POST') {
    return {
      added: [],
      skipped: state.workflows.map(w => w.id),
      errors: [],
      total: state.workflows.length,
    };
  }
  if (path.startsWith('/api/workflows/')) {
    const id = decodeURIComponent(path.split('/').pop());
    const found = state.workflows.find(w => w.id === id);
    if (!found) throw new Error(`找不到工作流 ${id}`);
    return clone(found);
  }

  if (path === '/api/presets') {
    if (method === 'POST') {
      const next = { id: `preset-${++state.seq}`, name: body.name || '自定义预设', params: clone(body.params || {}) };
      state.presets.unshift(next);
      return clone(next);
    }
    return clone(state.presets);
  }

  if (path === '/api/tasks') {
    if (method === 'POST') {
      const budget = demoBudgetStatus();
      if (budget.enabled && budget.status === 'exceeded' && budget.action !== 'warn_only') {
        throw new Error(`CU 预算硬熔断已拦截新任务：${budget.exceeded_reason}。请前往「机器与额度 → CU 预算硬熔断」调高上限或关闭熔断后重试。`);
      }
      return submitTask(body);
    }
    return buildTasksPage(search);
  }
  if (path.startsWith('/api/tasks/')) {
    const parts = path.split('/').filter(Boolean);
    const id = decodeURIComponent(parts[2] || '');
    const task = state.tasks.find(t => t.id === id);
    if (!task) throw new Error(`找不到任务 ${id}`);
    if (parts[3] === 'cancel' && method === 'POST') {
      task.status = 'cancelled';
      task.stage = 'cancelled';
      task.finished_at = new Date().toISOString();
      state.runtime.queue_count = Math.max(0, state.runtime.queue_count - 1);
      dispatchBrowserEvent('studio:task-event', clone(task));
      return clone(task);
    }
    return clone(task);
  }

  if (path === '/api/gallery/projects') {
    if (method === 'POST') {
      const clean = String(body.name || '').trim();
      if (clean && !state.customProjects.includes(clean)) state.customProjects.push(clean);
      return projectSummaries();
    }
    return projectSummaries();
  }
  if (path.startsWith('/api/gallery/projects/')) {
    const proj = decodeURIComponent(path.split('/').pop());
    if (method === 'PATCH') {
      const nextName = String(body.name || '').trim();
      if (!nextName) throw new Error('项目名称不能为空');
      state.customProjects = state.customProjects.map(p => (p === proj ? nextName : p));
      if (!state.customProjects.includes(nextName)) state.customProjects.push(nextName);
      for (const item of state.gallery) {
        if (item.project === proj) {
          item.project = nextName;
          item.album = nextName;
        }
      }
      return projectSummaries();
    }
    if (method === 'DELETE') {
      state.customProjects = state.customProjects.filter(p => p !== proj);
      for (const item of state.gallery) {
        if (item.project === proj) {
          item.project = '';
          item.album = '';
        }
      }
      return { ok: true };
    }
  }

  if (path === '/api/gallery') return buildGalleryPage(search);
  if (path === '/api/gallery/prune-local' && method === 'POST') return { ok: true, pruned: 2, freed_bytes: 18432000 };
  if (path === '/api/gallery/sync' && method === 'POST') return { ok: true, projects_found: state.customProjects.length, added: 0, moved: 0 };
  if (path === '/api/gallery/batch' && method === 'POST') {
    const ids = Array.isArray(body.ids) ? body.ids : [];
    if (body.action === 'delete') {
      state.gallery = state.gallery.filter(i => !ids.includes(i.id));
    } else if (body.action === 'favorite') {
      for (const i of state.gallery) if (ids.includes(i.id)) i.favorite = Boolean(body.value);
    } else if (body.action === 'project' || body.action === 'album') {
      const p = String(body.value || '').trim();
      if (p && !state.customProjects.includes(p)) state.customProjects.push(p);
      for (const i of state.gallery) if (ids.includes(i.id)) { i.project = p; i.album = p; }
    } else if (body.action === 'tags') {
      const tags = Array.isArray(body.value) ? body.value : [];
      for (const i of state.gallery) if (ids.includes(i.id)) i.tags = Array.from(new Set([...(i.tags || []), ...tags]));
    }
    return { ok: true, updated: ids.length };
  }
  if (path === '/api/gallery/concat' && method === 'POST') {
    const proj = String(body.project || '视频镜头').trim();
    const created = makeGalleryItem({
      id: `demo-gal-${++state.seq}`,
      filename: `h3_concat_${state.seq}.mp4`,
      project: proj,
      media_type: 'video',
      width: 720,
      height: 400,
      duration: 3.0,
      media_url: `${state.baseUrl}demo/h3-sample.mp4`,
      tags: ['MiniMax-H3', '无痕拼接'],
      svgOpts: { title: 'MiniMax H3 无痕拼接成片', subtitle: 'Demo 视频合成样片 · 720×400', badge: 'CONCAT MP4', palette: 'arctic', style: 'video' },
      params: { workflow_id: 'h3-fl2va-continue-8step-int8', width: 720, height: 400, steps: 8 },
      offsetMinutes: 0,
    });
    state.gallery.unshift(created);
    return clone(created);
  }
  if (path === '/api/gallery/import' && method === 'POST') {
    const id = `demo-gal-${++state.seq}`;
    const imported = makeGalleryItem({
      id,
      filename: options?.body?.get?.('file')?.name || `imported_${state.seq}.png`,
      project: String(options?.body?.get?.('project') || ''),
      tags: ['导入作品'],
      svgOpts: { title: '用户导入参考作品', subtitle: 'Demo 本地上传模拟归档', badge: 'IMPORTED', palette: 'emerald', style: 'poster' },
      offsetMinutes: 0,
    });
    state.gallery.unshift(imported);
    return clone(imported);
  }

  if (path.startsWith('/api/gallery/')) {
    const parts = path.split('/').filter(Boolean);
    const id = decodeURIComponent(parts[2] || '');
    const item = state.gallery.find(i => i.id === id);
    if (!item) throw new Error(`找不到作品 ${id}`);
    if (parts[3] === 'archive' && method === 'POST') {
      item.archive_status = 'saved';
      return clone(item);
    }
    if (parts[3] === 'extract-frame' && method === 'POST') {
      const thumb = makeDemoArtworkSvg({ title: '提取尾帧 · 路线 A 首帧', subtitle: `源视频 ${item.filename}`, badge: 'LAST FRAME', width: item.width, height: item.height, palette: 'twilight', style: 'courtyard' });
      return { path: thumb, url: thumb };
    }
    if (parts.length === 3 && method === 'PATCH') {
      Object.assign(item, body);
      if ('project' in body) {
        const clean = String(body.project || '').trim();
        item.project = clean;
        item.album = clean;
        if (clean && !state.customProjects.includes(clean)) state.customProjects.push(clean);
      }
      return clone(item);
    }
    if (parts.length === 3 && method === 'DELETE') {
      state.gallery = state.gallery.filter(i => i.id !== id);
      return { ok: true };
    }
    return {
      ...clone(item),
      related: clone(state.gallery.filter(r => r.id !== item.id && (r.parent_id === item.id || r.id === item.parent_id || (item.parent_id && r.parent_id === item.parent_id)))),
    };
  }

  if (path === '/api/uploads' && method === 'POST') {
    const name = options?.body?.get?.('file')?.name || `upload_${++state.seq}.png`;
    const thumb = makeDemoArtworkSvg({ title: name, subtitle: 'Demo 参考图 / 蒙版输入', badge: 'UPLOAD', width: 896, height: 1152, palette: 'amber', style: 'poster' });
    return { path: thumb, filename: name, url: thumb };
  }

  const syncDemoColabState = () => {
    const activeId = state.settings.active_colab_account || 'default';
    if (!Array.isArray(state.oauth.colab_accounts) || !state.oauth.colab_accounts.length) {
      state.oauth.colab_accounts = [{ ...clone(state.oauth.colab), id: 'default', label: '主账号 (default)', active: true }];
    }
    state.oauth.colab_accounts = state.oauth.colab_accounts.map(acc => ({
      ...acc,
      active: acc.id === activeId,
    }));
    const activeRec = state.oauth.colab_accounts.find(a => a.id === activeId) || state.oauth.colab_accounts[0];
    state.oauth.active_colab_account = activeRec.id;
    state.oauth.colab = clone(activeRec);
    state.settings = {
      ...state.settings,
      active_colab_account: activeRec.id,
      colab_configured: !!activeRec.configured,
      colab_account_email: activeRec.account_email || '',
      colab_accounts: state.oauth.colab_accounts.map(({ id, label, configured, account_email, active }) => ({
        id,
        label,
        configured: !!configured,
        account_email: account_email || '',
        active: !!active,
      })),
    };
  };

  if (path === '/api/oauth/status' && method === 'GET') {
    syncDemoColabState();
    return clone(state.oauth);
  }
  if (path === '/api/oauth/colab/accounts' && method === 'GET') {
    syncDemoColabState();
    return { active_colab_account: state.oauth.active_colab_account, accounts: clone(state.oauth.colab_accounts) };
  }
  if (path === '/api/oauth/colab/accounts' && method === 'POST') {
    syncDemoColabState();
    let aid = String(body.account_id || '').trim().toLowerCase();
    if (!aid) {
      let idx = 2;
      const used = new Set(state.oauth.colab_accounts.map(a => a.id));
      while (used.has(`account${idx}`)) idx += 1;
      aid = `account${idx}`;
    } else if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(aid)) {
      throw new Error('账号槽位 ID 仅支持小写字母、数字、- 和 _');
    }
    const existing = state.oauth.colab_accounts.find(a => a.id === aid);
    const label = String(body.label || '').trim() || existing?.label || `账号 ${aid}`;
    if (existing) {
      existing.label = label;
    } else {
      state.oauth.colab_accounts.push({
        id: aid,
        label,
        active: false,
        configured: false,
        has_client_id: false,
        has_refresh_token: false,
        token_valid: false,
        account_email: '',
        client_id_masked: '',
        client_id_preview: '',
        client_secret_configured: false,
        default_manual_redirect_uri: state.oauth.colab?.default_manual_redirect_uri || 'http://127.0.0.1:8790/api/oauth/colab/callback',
        scopes: [...(state.oauth.colab?.scopes || [])],
        callback_url: state.oauth.colab?.callback_url || '',
        updated_at: Math.floor(Date.now() / 1000),
      });
    }
    syncDemoColabState();
    const acc = state.oauth.colab_accounts.find(a => a.id === aid);
    return { ok: true, created: !existing, account: clone(acc), colab_accounts: clone(state.oauth.colab_accounts) };
  }
  if (path === '/api/oauth/colab/active' && method === 'POST') {
    syncDemoColabState();
    const activeStates = new Set(['waiting_for_capacity', 'allocating', 'bootstrapping', 'syncing', 'starting', 'starting_comfy', 'ready', 'unknown', 'disconnected']);
    if (activeStates.has(state.runtime?.state)) {
      throw new Error('机器运行中不可切换 Colab 账号，请先关机');
    }
    const aid = String(body.account_id || 'default').trim();
    if (!state.oauth.colab_accounts.some(a => a.id === aid)) {
      throw new Error(`未找到 Colab 账号槽位：${aid}`);
    }
    state.settings.active_colab_account = aid;
    syncDemoColabState();
    return { ok: true, active_colab_account: aid };
  }
  if (path.startsWith('/api/oauth/colab/accounts/') && method === 'DELETE') {
    syncDemoColabState();
    const aid = decodeURIComponent(path.slice('/api/oauth/colab/accounts/'.length));
    if (aid === 'default') throw new Error('主账号 (default) 不可删除');
    state.oauth.colab_accounts = state.oauth.colab_accounts.filter(a => a.id !== aid);
    if (state.settings.active_colab_account === aid) {
      state.settings.active_colab_account = 'default';
    }
    syncDemoColabState();
    return { ok: true, deleted_account_id: aid, active_colab_account: state.settings.active_colab_account, colab_accounts: clone(state.oauth.colab_accounts) };
  }
  if (path.startsWith('/api/oauth/')) {
    const parts = path.split('/').filter(Boolean);
    const purpose = decodeURIComponent(parts[2] || '');
    if (!['colab', 'drive'].includes(purpose)) throw new Error(`不支持的授权目标：${purpose}`);
    const action = parts[3] || '';
    if (purpose === 'colab') syncDemoColabState();
    const aid = purpose === 'colab'
      ? (search.get('account_id') || body.account_id || state.oauth.active_colab_account || 'default')
      : '';
    const record = purpose === 'colab'
      ? (state.oauth.colab_accounts.find(a => a.id === aid) || state.oauth.colab_accounts[0])
      : state.oauth[purpose];

    if (method === 'DELETE' && !action) {
      record.configured = false;
      record.has_refresh_token = false;
      record.token_valid = false;
      record.account_email = '';
      if (purpose === 'colab') {
        syncDemoColabState();
      } else {
        state.settings[`${purpose}_configured`] = false;
        state.settings[`${purpose}_account_email`] = '';
      }
      return { ok: true, purpose, status: clone(record) };
    }

    if (action === 'start' && method === 'POST') {
      const cid = String(body.client_id || '').trim() || (record.has_client_id ? 'demo-client-existing.apps.googleusercontent.com' : '');
      if (!cid) throw new Error(`请先填写 ${purpose.toUpperCase()} Client ID`);
      const flowId = `demo-flow-${++state.seq}`;
      const flowState = `demo-state-${state.seq}`;
      const redirectUri = body.redirect_uri || record.default_manual_redirect_uri;
      state.oauthFlows[flowId] = { purpose, accountId: aid, flowMode: body.flow_mode || 'manual', clientId: cid, redirectUri, state: flowState };
      const authUrl = `https://accounts.google.com/o/oauth2/v2/auth?client_id=${encodeURIComponent(cid)}&redirect_uri=${encodeURIComponent(redirectUri)}&response_type=code&scope=${encodeURIComponent(record.scopes.join(' '))}&code_challenge_method=S256&state=${encodeURIComponent(flowState)}`;
      return {
        flow_id: flowId,
        purpose,
        flow_mode: body.flow_mode || 'manual',
        auth_url: authUrl,
        redirect_uri: redirectUri,
        state: flowState,
        scopes: clone(record.scopes),
        expires_in: 900,
      };
    }

    if (action === 'exchange' && method === 'POST') {
      const flow = state.oauthFlows[body.flow_id];
      if (!flow || flow.purpose !== purpose) throw new Error('Demo 授权会话不存在或已过期');
      if (!String(body.code_or_url || '').trim()) throw new Error('请粘贴授权码或回调 URL');
      delete state.oauthFlows[body.flow_id];
      const targetRecord = purpose === 'colab'
        ? (state.oauth.colab_accounts.find(a => a.id === (flow.accountId || aid)) || record)
        : record;
      targetRecord.configured = true;
      targetRecord.has_client_id = true;
      targetRecord.has_refresh_token = true;
      targetRecord.token_valid = true;
      targetRecord.account_email = purpose === 'colab'
        ? (targetRecord.id && targetRecord.id !== 'default' ? `colab-${targetRecord.id}@example.com` : 'colab-demo@example.com')
        : 'drive-demo@example.com';
      if (purpose === 'colab') {
        syncDemoColabState();
      } else {
        state.settings[`${purpose}_configured`] = true;
        state.settings[`${purpose}_account_email`] = targetRecord.account_email;
      }
      return { ok: true, purpose, account_email: targetRecord.account_email, status: clone(targetRecord) };
    }

    if (action === 'import' && method === 'POST') {
      const cred = typeof body.credential_json === 'string' ? JSON.parse(body.credential_json) : (body.credential_json || body);
      if (!cred?.client_id || !cred?.refresh_token) throw new Error('凭据 JSON 必须包含 client_id 与 refresh_token');
      record.configured = true;
      record.has_client_id = true;
      record.has_refresh_token = true;
      record.token_valid = true;
      record.account_email = cred.account_email || (purpose === 'colab'
        ? (record.id && record.id !== 'default' ? `colab-${record.id}@example.com` : 'colab-imported@example.com')
        : 'drive-imported@example.com');
      record.client_id_preview = `${String(cred.client_id).slice(0, 8)}...`;
      if (purpose === 'colab') {
        syncDemoColabState();
      } else {
        state.settings[`${purpose}_configured`] = true;
        state.settings[`${purpose}_account_email`] = record.account_email;
      }
      return { ok: true, purpose, verified: body.verify !== false, account_email: record.account_email, status: clone(record) };
    }

    if (action === 'test' && method === 'POST') {
      if (!record.configured) throw new Error(`${purpose} 尚未配置凭据`);
      return purpose === 'colab'
        ? {
            ok: true,
            purpose: 'colab',
            account_email: record.account_email,
            balance: state.runtime.quota.balance,
            gpus: state.gpus.gpus.map(g => g.id),
            message: `[Demo] Colab 连通正常（可用 GPU：G4 / H100 / A100 / L4 / T4 · 余额 ${state.runtime.quota.balance} CU）`,
            status: clone(record),
          }
        : {
            ok: true,
            purpose: 'drive',
            account_email: record.account_email,
            message: `[Demo] Drive 连通正常（${record.account_email}）`,
            status: clone(record),
          };
    }
  }

  throw new Error(`Demo 模式暂未模拟接口：${method} ${path}`);
}

export async function demoUpload(file) {
  let url = '';
  if (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function' && typeof Blob !== 'undefined' && file instanceof Blob) {
    url = URL.createObjectURL(file);
  }
  if (!url) {
    url = makeDemoArtworkSvg({
      title: file?.name || 'uploaded.png',
      subtitle: 'Demo 本地参考素材',
      badge: 'UPLOAD',
      width: 896,
      height: 1152,
      palette: 'amber',
      style: 'poster',
    });
  }
  return { path: url, filename: file?.name || 'upload.png', url };
}

export async function demoDownload(path, name) {
  const m = String(path).match(/^\/api\/gallery\/([^/]+)\/download/);
  const item = m ? state.gallery.find(i => i.id === decodeURIComponent(m[1])) : null;
  const href = item?.media_url || item?.url || makeDemoArtworkSvg({ title: name || 'drawing-studio-demo' });
  if (typeof document === 'undefined') return;
  const a = document.createElement('a');
  a.href = href;
  a.download = name || item?.filename || 'drawing-studio-demo.svg';
  a.click();
}
