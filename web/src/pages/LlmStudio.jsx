import React, { useState, useEffect, useRef } from 'react';
import {
  Sparkles, Power, RefreshCw, RotateCcw, Copy, Check, Terminal,
  Send, Square, Trash2, KeyRound, Coins, Cpu, AlertTriangle, ChevronDown, Download, Cloud, ArrowRightLeft,
} from 'lucide-react';
import { IS_DEMO, api, post, patch, enc, switchGpuWorkload } from '../api';
import { Button, ErrorBox, Field, Section, Status, Fold, isTaskActive } from '../ui';
import { formatCu } from '../taskData';
import {
  ESSAY_HUMANIZER_MODES,
  LLM_GPU_VRAM_GB,
  buildOpenAiSnippets,
  formatHumanizerPrompt,
  getLlmSwitchState,
  getLlmViewState,
  getLlmVramWarning,
  splitThinkContent,
} from '../llmState';

const GPU_HINTS = {
  L4: '24 GB · Qwen4 NInfer 256K / Qwen3.8 Q4 首推 (2.73 CU/h)',
  G4: '96 GB · Qwen4 512K 满血 AllowA4 (~432 tok/s)',
  A100: '40 GB · 可开 High-RAM (80 GB) / Q5 / Q8_0',
  A100_80GB: '80 GB · 超长上下文',
  H100: '80 GB · 旗舰吞吐',
  V100: '16 GB · Essay Humanizer / 小量化',
  T4: '16 GB · Essay Humanizer v2.0 4B/9B 秒起',
};

const CTX_OPTIONS = [8192, 16384, 32768, 49152, 65536, 131072, 262144, 524288];

const FALLBACK_DEFAULT_CONFIG = {
  preset_id: 'huihui-qwen3.8-27b-ud-q4-k-xl',
  engine: 'llama_cpp',
  ninfer_profile: 'l4_sm89',
  repo_id: 'huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF',
  revision: '',
  filename: 'Huihui-Qwen3.8-27B-abliterated-UD-Q4_K_XL.gguf',
  aux_filename: '',
  mmproj_filename: 'mmproj-model-bf16.gguf',
  model_alias: 'qwen3.8-27b-uncensored',
  gpu: 'L4',
  mode: 'temporary',
  idle_minutes: 60,
  ctx_size: 32768,
  kv_cache_type: 'q8_0',
  parallel: 2,
  gpu_layers: 999,
  enable_thinking: true,
  enable_vision: false,
  high_ram: false,
  use_drive_cache: true,
  hf_endpoint: '',
  frp_enabled: false,
  frp_server_addr: '',
  frp_server_port: 7000,
  frp_remote_port: 7029,
  frp_token: '',
  hf_token: '',
  account_id: '',
  gpu_strategy: 'single',
  fallback_gpus: ['L4', 'A100', 'H100', 'G4'],
  min_vram_gb: 24,
  auto_retry: false,
  max_retries: 20,
  retry_interval: 30,
};

function formatUptime(seconds) {
  if (!seconds || seconds <= 0) return '未运行';
  const s = Math.floor(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h > 0 ? `${h} 小时 ${m} 分钟` : `${m} 分钟 ${s % 60} 秒`;
}

function baseFile(p) {
  return String(p || '').split('/').pop() || '';
}

export default function LlmStudio({
  llmRuntime,
  llmError,
  llmPresets,
  cuSummary,
  settings,
  runtime,
  runtimeError,
  tasks = [],
  models = [],
  modelDownloads = [],
  openModelDownloader,
  refresh,
  setNotice,
  navigate,
  openSettings,
}) {
  const presets = llmPresets?.presets || [];
  const serverCfg = llmRuntime?.config || llmPresets?.default_config || FALLBACK_DEFAULT_CONFIG;

  const [form, setForm] = useState(() => ({ ...FALLBACK_DEFAULT_CONFIG, ...serverCfg, hf_token: '', frp_token: '' }));
  const [dirty, setDirty] = useState(false);
  const [showCustomFields, setShowCustomFields] = useState(false);
  const [showFrpFields, setShowFrpFields] = useState(false);

  const [gpus, setGpus] = useState([]);
  const [gpuInfo, setGpuInfo] = useState(null);
  const [gpuError, setGpuError] = useState('');
  const [busy, setBusy] = useState('');
  const [cachingDrive, setCachingDrive] = useState(false);
  const [error, setError] = useState('');
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));

  const [logs, setLogs] = useState(null);
  const [serverLog, setServerLog] = useState('');

  const [snippetTab, setSnippetTab] = useState('curl');
  const [deployScriptData, setDeployScriptData] = useState(null);
  const [copiedKey, setCopiedKey] = useState('');

  // Chat playground + Essay Humanizer v2.0 mode
  const [humanizerMode, setHumanizerMode] = useState('chat');
  const [systemPrompt, setSystemPrompt] = useState(ESSAY_HUMANIZER_MODES.chat.systemPrompt);
  const [temperature, setTemperature] = useState(0.7);
  const [topP, setTopP] = useState(0.95);
  const [repeatPenalty, setRepeatPenalty] = useState(1.0);
  const [maxTokens, setMaxTokens] = useState(2048);
  const [messages, setMessages] = useState([]);
  const [chatInput, setChatInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [chatError, setChatError] = useState('');
  const [chatStats, setChatStats] = useState(null);
  const abortRef = useRef(null);
  const chatBottomRef = useRef(null);

  useEffect(() => () => {
    abortRef.current?.abort();
  }, []);

  useEffect(() => {
    if (!dirty && llmRuntime?.config) {
      setForm(prev => ({
        ...FALLBACK_DEFAULT_CONFIG,
        ...llmRuntime.config,
        hf_token: prev.hf_token || '',
        frp_token: prev.frp_token || '',
      }));
    }
  }, [llmRuntime?.config, dirty]);

  useEffect(() => {
    if (snippetTab !== 'cli') return;
    const pid = form.preset_id && form.preset_id !== 'custom' ? `?preset_id=${enc(form.preset_id)}` : '';
    api('/api/llm/deploy-script' + pid)
      .then(d => setDeployScriptData(d))
      .catch(() => {});
  }, [snippetTab, form.preset_id]);

  const colabAccounts = Array.isArray(settings?.colab_accounts) && settings.colab_accounts.length
    ? settings.colab_accounts
    : [{ id: 'default', label: '主账号 (default)', configured: !!settings?.colab_configured, account_email: settings?.colab_account_email || '' }];

  const targetAccount = form.account_id || llmRuntime?.colab_account || settings?.active_colab_account || 'default';

  const loadGpus = async (accId = null) => {
    try {
      const target = accId || targetAccount || '';
      const q = target ? `?account_id=${enc(target)}` : '';
      const res = await api('/api/llm/runtime/gpus' + q);
      const list = Array.isArray(res) ? res : (res.gpus || []);
      setGpus(list);
      if (!Array.isArray(res) && res) setGpuInfo(res);
      setGpuError('');
    } catch (e) {
      setGpuError(e.message);
    }
  };

  useEffect(() => {
    loadGpus();
    const listener = () => loadGpus();
    window.addEventListener('studio:refresh', listener);
    return () => window.removeEventListener('studio:refresh', listener);
  }, []);

  const {
    uncertain,
    isUnknown,
    isDisconnected,
    isWaitingCapacity,
    active,
    ready,
    canStart,
    needsReset,
    statusSubtitle,
    showMemory,
    memoryPercent,
  } = getLlmViewState(llmRuntime, llmError);

  useEffect(() => {
    if (!isWaitingCapacity) return undefined;
    setNowSec(Math.floor(Date.now() / 1000));
    const timer = setInterval(() => setNowSec(Math.floor(Date.now() / 1000)), 1000);
    return () => clearInterval(timer);
  }, [isWaitingCapacity]);

  const selectedPreset = presets.find(p => p.id === form.preset_id) || null;
  const vramWarn = getLlmVramWarning({
    gpu: form.gpu,
    modelSizeGb: selectedPreset?.size_gb ?? 16.2,
    mmprojGb: selectedPreset?.mmproj_gb ?? 0.87,
    enableVision: form.enable_vision,
    ctxSize: form.ctx_size,
    kvCacheType: form.kv_cache_type,
    engine: form.engine || 'llama_cpp',
    ninferProfile: form.ninfer_profile || 'l4_sm89',
    presetVramEstimateGb: selectedPreset?.vram_estimate_gb ?? null,
    highRam: Boolean(form.high_ram),
  });

  const driveCachedMain = models.some(m => (m.drive_file_id || m.file_id) && baseFile(m.filename || m.name) === baseFile(form.filename));
  const driveCachedAux = !form.aux_filename || models.some(m => (m.drive_file_id || m.file_id) && baseFile(m.filename || m.name) === baseFile(form.aux_filename));
  const driveCachedAll = driveCachedMain && driveCachedAux;
  const activeDlCount = (modelDownloads || []).filter(d => d.kind === 'llm' && ['queued', 'probing', 'downloading', 'uploading'].includes(d.status)).length;

  const updateField = (key, val) => {
    setDirty(true);
    setForm(old => ({ ...old, [key]: val }));
  };

  const selectPreset = nextId => {
    setDirty(true);
    if (nextId === 'custom') {
      setForm(old => ({ ...old, preset_id: 'custom' }));
      setShowCustomFields(true);
      return;
    }
    const preset = presets.find(p => p.id === nextId);
    if (!preset) return;
    const nextEngine = preset.engine || 'llama_cpp';
    const nextKv = preset.default_kv_cache_type || (nextEngine === 'ninfer' ? 'int8' : 'q8_0');
    setForm(old => ({
      ...old,
      preset_id: preset.id,
      engine: nextEngine,
      ninfer_profile: preset.ninfer_profile || (preset.recommended_gpu === 'G4' ? 'g4_sm120a' : 'l4_sm89'),
      repo_id: preset.repo_id,
      revision: preset.revision || '',
      filename: preset.filename,
      aux_filename: preset.aux_filename || '',
      mmproj_filename: preset.mmproj_filename || '',
      model_alias: preset.model_alias,
      ctx_size: preset.default_ctx_size || old.ctx_size,
      kv_cache_type: nextKv,
      parallel: preset.default_parallel || old.parallel || 2,
      enable_thinking: preset.default_enable_thinking !== undefined ? Boolean(preset.default_enable_thinking) : old.enable_thinking,
      enable_vision: preset.default_enable_vision !== undefined ? Boolean(preset.default_enable_vision) : old.enable_vision,
      gpu: preset.recommended_gpu || old.gpu || 'L4',
    }));

    // Auto-select Essay Humanizer mode in chat playground when picking an Essay Humanizer model
    if (preset.group === 'essay-humanizer' && humanizerMode === 'chat') {
      applyHumanizerMode('essay');
    }
  };

  const applyHumanizerMode = modeId => {
    const modeCfg = ESSAY_HUMANIZER_MODES[modeId] || ESSAY_HUMANIZER_MODES.chat;
    setHumanizerMode(modeCfg.id);
    setSystemPrompt(modeCfg.systemPrompt);
    setTemperature(modeCfg.temperature);
    setTopP(modeCfg.top_p);
    setRepeatPenalty(modeCfg.repeat_penalty);
    setMaxTokens(modeCfg.max_tokens);
  };

  const buildConfigPayload = () => {
    const payload = {
      preset_id: form.preset_id,
      engine: form.engine || 'llama_cpp',
      ninfer_profile: form.ninfer_profile || 'l4_sm89',
      repo_id: form.repo_id,
      revision: form.revision || '',
      filename: form.filename,
      aux_filename: form.aux_filename || '',
      mmproj_filename: form.mmproj_filename || '',
      model_alias: form.model_alias,
      gpu: form.gpu || 'L4',
      mode: form.mode || 'temporary',
      idle_minutes: Number(form.idle_minutes) || 60,
      ctx_size: Number(form.ctx_size) || 32768,
      kv_cache_type: form.kv_cache_type || (form.engine === 'ninfer' ? 'int8' : 'q8_0'),
      parallel: Number(form.parallel) || 2,
      gpu_layers: form.gpu_layers === '' ? 999 : Number(form.gpu_layers),
      enable_thinking: Boolean(form.enable_thinking),
      enable_vision: Boolean(form.enable_vision),
      high_ram: Boolean(form.high_ram),
      use_drive_cache: Boolean(form.use_drive_cache),
      hf_endpoint: form.hf_endpoint || '',
      frp_enabled: Boolean(form.frp_enabled),
      frp_server_addr: form.frp_server_addr || '',
      frp_server_port: Number(form.frp_server_port) || 7000,
      frp_remote_port: Number(form.frp_remote_port) || 7029,
      account_id: form.account_id || '',
      gpu_strategy: form.gpu_strategy || 'single',
      fallback_gpus: form.gpu_strategy === 'fallback' ? effectiveFallbackGpus : (form.fallback_gpus || ['L4', 'A100', 'H100', 'G4']),
      min_vram_gb: form.gpu_strategy === 'fallback' ? (Number(form.min_vram_gb) || 0) : 0,
      auto_retry: Boolean(form.auto_retry),
      max_retries: form.auto_retry ? Math.max(1, Number(form.max_retries) || 20) : 0,
      retry_interval: Math.max(15, Number(form.retry_interval) || 30),
    };
    if (form.hf_token && form.hf_token.trim()) {
      payload.hf_token = form.hf_token.trim();
    }
    if (form.frp_token && form.frp_token.trim()) {
      payload.frp_token = form.frp_token.trim();
    }
    return payload;
  };

  const gpuVram = id => {
    const found = gpus.find(g => g.id === id);
    return LLM_GPU_VRAM_GB[id] ?? found?.memory ?? 0;
  };
  const allGpuIds = gpus.length ? gpus.map(g => g.id).filter(Boolean) : ['L4', 'G4', 'A100', 'H100', 'T4'];
  const effectiveFallbackGpus = [form.gpu, ...(form.fallback_gpus || []).filter(id => id && id !== form.gpu)]
    .filter(Boolean)
    .filter(id => id === form.gpu || !allGpuIds.length || allGpuIds.includes(id))
    .filter(id => !form.min_vram_gb || gpuVram(id) === 0 || gpuVram(id) >= Number(form.min_vram_gb));

  const toggleFallbackGpu = id => {
    if (!id || id === form.gpu) return;
    setDirty(true);
    setForm(old => {
      const cur = Array.isArray(old.fallback_gpus) ? old.fallback_gpus : [];
      return {
        ...old,
        fallback_gpus: cur.includes(id) ? cur.filter(x => x !== id) : [...cur, id],
      };
    });
  };

  const saveConfig = async () => {
    setBusy('save');
    setError('');
    try {
      const res = await patch('/api/llm/config', buildConfigPayload());
      if (res?.config) {
        setForm(prev => ({ ...FALLBACK_DEFAULT_CONFIG, ...res.config, hf_token: '', frp_token: '' }));
      }
      setDirty(false);
      setNotice?.('大模型配置已保存');
      await refresh(['llm_runtime']);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy('');
    }
  };

  const cacheCurrentModelToDrive = async () => {
    if (cachingDrive) return;
    setCachingDrive(true);
    setError('');
    try {
      const useMirror = form.hf_endpoint === 'https://hf-mirror.com';
      const baseOpt = {
        mode: 'auto',
        use_hf_mirror: useMirror,
        ...(form.hf_token?.trim() ? { hf_token: form.hf_token.trim() } : {}),
      };
      const items = [{ repo_path: form.filename, fn: baseFile(form.filename) }];
      if (form.aux_filename) items.push({ repo_path: form.aux_filename, fn: baseFile(form.aux_filename) });
      if (form.mmproj_filename && form.enable_vision) items.push({ repo_path: form.mmproj_filename, fn: baseFile(form.mmproj_filename) });

      let queued = 0;
      for (const it of items) {
        const res = await post('/api/models/downloads', {
          ...baseOpt,
          repo_id: form.repo_id,
          repo_path: it.repo_path,
          revision: form.revision || 'main',
          filename: it.fn,
          kind: 'llm',
        });
        queued += res?.jobs?.length || 0;
      }
      await refresh(['model_downloads', 'models']);
      setNotice?.(`已加入 Drive 缓存队列（${queued} 个权重文件），零本地磁盘直传 DrawingStudio/models/llm/`);
    } catch (e) {
      setError(e.message);
    } finally {
      setCachingDrive(false);
    }
  };

  const action = async (name, body = null) => {
    setBusy(name);
    setError('');
    try {
      await post('/api/llm/runtime/' + name, body ?? {});
      if (name === 'start') setDirty(false);
      await refresh(['llm_runtime', 'cu_summary', 'runtime']);
      loadGpus();
    } catch (e) {
      setError(e.message);
      await refresh(['llm_runtime']);
    } finally {
      setBusy('');
    }
  };

  const activeDrawTasksCount = (tasks || []).filter(isTaskActive).length;
  const activeDrawSyncCount = (models || []).filter(m => ['queued_sync', 'downloading', 'verifying'].includes(m?.status)).length;
  const switchVm = getLlmSwitchState({
    llmRuntime,
    llmError,
    runtime,
    runtimeError,
    activeTasksCount: activeDrawTasksCount,
    activeSyncCount: activeDrawSyncCount,
    busy,
    streaming,
  });

  const handleAdoptFromImage = async () => {
    if (switchVm.adoptFromImageDisabled) return;
    if (!confirm(`确定同卡接管绘画的 ${switchVm.imageGpuLabel} 吗？\n\n将优雅停止 ComfyUI 并校验显存清零，全程不退卡，直接在该实例上启动当前大模型配置（不会覆盖你保存的首选卡配置）。`)) {
      return;
    }
    setBusy('adopt-image');
    setError('');
    let switched = false;
    try {
      await switchGpuWorkload('llm', buildConfigPayload());
      switched = true;
    } catch (e) {
      setError(e.message);
    }
    try {
      await refresh(switched ? ['llm_runtime', 'runtime', 'cu_summary', 'models'] : ['llm_runtime', 'runtime', 'cu_summary']);
      if (switched) loadGpus();
    } catch {}
    setBusy('');
    if (switched) {
      setNotice?.(`已发起同卡接管：绘图（${switchVm.imageGpuLabel}）→ 大模型`);
    }
  };

  const handleSwitchToImage = async () => {
    if (switchVm.switchToImageDisabled) return;
    if (!confirm(`确定同卡切换至绘画（ComfyUI）吗？\n\n将优雅停止当前大模型服务并校验显存清零，全程不退卡，将 ${switchVm.llmGpuLabel} 实例移交给绘图工作台。`)) {
      return;
    }
    setBusy('switch-image');
    setError('');
    let switched = false;
    try {
      await switchGpuWorkload('image');
      switched = true;
    } catch (e) {
      setError(e.message);
    }
    try {
      await refresh(switched ? ['llm_runtime', 'runtime', 'cu_summary', 'models'] : ['llm_runtime', 'runtime', 'cu_summary']);
      if (switched) loadGpus();
    } catch {}
    setBusy('');
    if (switched) {
      setNotice?.(`已发起同卡切换：大模型（${switchVm.llmGpuLabel}）→ 绘图`);
      navigate?.('machine');
    }
  };

  const copyText = async (key, text) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(k => (k === key ? '' : k)), 1800);
      setNotice?.('已复制到剪贴板');
    } catch {
      setError('剪贴板写入失败，请手动选中复制');
    }
  };

  // Split CU metrics
  const breakdown = llmRuntime?.cu_breakdown || cuSummary?.scopes || {};
  const llmScope = breakdown.llm || {};
  const imgScope = breakdown.image || {};
  const balance = llmRuntime?.quota?.balance ?? gpuInfo?.balance ?? runtime?.quota?.balance;
  const llmSessionCu = llmRuntime?.session_cu_used ?? llmScope.session_cu_used;
  const llmRate = llmRuntime?.rate_hourly ?? llmScope.rate_hourly ?? 0;
  const llmTotalCu = llmRuntime?.total_cu_used ?? llmScope.total_cu_used ?? 0;
  const imgSessionCu = imgScope.session_cu_used ?? runtime?.session_cu_used;
  const imgRate = imgScope.rate_hourly ?? runtime?.rate_hourly ?? 0;
  const imgTotalCu = imgScope.total_cu_used ?? runtime?.total_cu_used ?? 0;
  const sharedAccount = Boolean(llmRuntime?.shared_account || llmScope.shared_account);

  const waitRemainSec = isWaitingCapacity && llmRuntime?.next_retry_at
    ? Math.max(0, Math.ceil(llmRuntime.next_retry_at - nowSec))
    : 0;

  const isNinfer = (form.engine || llmRuntime?.engine) === 'ninfer';
  const steps = isNinfer
    ? [`分配 ${form.gpu || 'L4'} / GPU`, '安装 NInfer CUDA 引擎', '拉取 NInfer / Engram 权重', '加载显存与 KV 池', 'OpenAI API 就绪']
    : ['分配 GPU', '安装 llama-server', '拉取 GGUF 权重', '加载模型至显存', 'OpenAI API 就绪'];
  const at = ({
    waiting_for_capacity: 0,
    allocating: 0,
    bootstrapping: 1,
    downloading_binary: 1,
    downloading_model: 2,
    starting_llm: 3,
    ready: 4,
  })[llmRuntime?.state] ?? -1;

  const origin = typeof window !== 'undefined' ? window.location.origin : 'https://drawing.tizenty.xyz';
  const activeModelAlias = llmRuntime?.model_alias || form.model_alias || 'qwen3.8-27b-uncensored';
  const snippets = buildOpenAiSnippets({ origin, basePath: '/api/llm/v1', modelAlias: activeModelAlias });
  const unifiedSnippets = buildOpenAiSnippets({ origin, basePath: '/v1', modelAlias: activeModelAlias });

  const qwen4Presets = presets.filter(p => p.group === 'qwen4-ninfer');
  const humanizerPresets = presets.filter(p => p.group === 'essay-humanizer');
  const qwen38Presets = presets.filter(p => !p.group || p.group === 'qwen3.8-gguf');

  const sendChat = async e => {
    e?.preventDefault();
    const rawPrompt = chatInput.trim();
    if (!rawPrompt || streaming) return;
    setChatError('');
    setChatStats(null);

    const formattedPrompt = formatHumanizerPrompt(humanizerMode, rawPrompt);
    const userMsg = { role: 'user', content: formattedPrompt, displayContent: rawPrompt };
    const nextHistory = [...messages, userMsg];
    setMessages([...nextHistory, { role: 'assistant', content: '', pending: true }]);
    setChatInput('');
    setStreaming(true);

    const reqMessages = [];
    if (systemPrompt.trim()) {
      reqMessages.push({ role: 'system', content: systemPrompt.trim() });
    }
    for (const m of nextHistory) {
      reqMessages.push({ role: m.role, content: m.content });
    }

    if (IS_DEMO) {
      const demoReply = humanizerMode !== 'chat'
        ? `在实验对比分析中，所提架构在复杂噪声环境下保持了较高的特征一致性，与基线模型相比降低了推理时延与计算复杂度。（Demo 模式：真实部署 Essay Humanizer v2.0 4B/9B 后将实时流式改写去 AI 味）`
        : `<think>在演示模式下模拟 ${activeModelAlias} 思考输出。</think>\n你好！我是部署在 Colab GPU 上的 \`${activeModelAlias}\` 模型，当前处于前端演示模式，真实部署后将通过 OpenAI 流式接口实时返回推理内容。`;
      setMessages([...nextHistory, { role: 'assistant', content: demoReply }]);
      setStreaming(false);
      return;
    }

    const controller = new AbortController();
    abortRef.current = controller;
    const t0 = performance.now();
    let tokenChunks = 0;
    let fullText = '';
    let inReasoningField = false;

    try {
      const resp = await fetch('/api/llm/v1/chat/completions', {
        method: 'POST',
        credentials: 'include',
        signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          model: activeModelAlias,
          messages: reqMessages,
          temperature: Number(temperature),
          top_p: Number(topP),
          repeat_penalty: Number(repeatPenalty),
          max_tokens: Number(maxTokens) || 2048,
          stream: true,
        }),
      });
      if (!resp.ok) {
        if (resp.status === 401) {
          window.dispatchEvent(new Event('studio:unauthorized'));
        }
        let msg = `请求失败（HTTP ${resp.status}）`;
        try {
          const j = await resp.json();
          msg = j?.error?.message || j?.detail || msg;
        } catch {}
        throw new Error(msg);
      }

      const reader = resp.body?.getReader();
      if (!reader) throw new Error('浏览器不支持流式读取响应');
      const decoder = new TextDecoder('utf-8');
      let buf = '';

      const processLine = rawLine => {
        const line = rawLine.trim();
        if (!line.startsWith('data:')) return;
        const payload = line.slice(5).trim();
        if (payload === '[DONE]') return;
        try {
          const parsed = JSON.parse(payload);
          const delta = parsed?.choices?.[0]?.delta;
          const reasoning = delta?.reasoning_content || '';
          const content = delta?.content || '';
          let changed = false;
          if (reasoning) {
            if (!inReasoningField) {
              fullText += '<think>';
              inReasoningField = true;
            }
            fullText += reasoning;
            changed = true;
          }
          if (content) {
            if (inReasoningField) {
              fullText += '</think>';
              inReasoningField = false;
            }
            fullText += content;
            changed = true;
          }
          if (changed) {
            tokenChunks += 1;
            setMessages(prev => {
              const copy = [...prev];
              copy[copy.length - 1] = { role: 'assistant', content: fullText, pending: true };
              return copy;
            });
          }
        } catch {}
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop() || '';
        for (const rawLine of lines) {
          processLine(rawLine);
        }
      }
      buf += decoder.decode();
      if (buf) {
        for (const rawLine of buf.split('\n')) {
          processLine(rawLine);
        }
      }
      if (inReasoningField) {
        fullText += '</think>';
        inReasoningField = false;
      }

      const elapsedSec = Math.max(0.1, (performance.now() - t0) / 1000);
      setMessages(prev => {
        const copy = [...prev];
        if (copy.length) copy[copy.length - 1] = { role: 'assistant', content: fullText || '（空响应）', pending: false };
        return copy;
      });
      setChatStats({
        elapsedSec: elapsedSec.toFixed(1),
        speed: (tokenChunks / elapsedSec).toFixed(1),
      });
      refresh(['llm_runtime']);
    } catch (err) {
      if (err.name === 'AbortError') {
        if (inReasoningField) {
          fullText += '</think>';
          inReasoningField = false;
        }
        setMessages(prev => {
          const copy = [...prev];
          if (copy.length) {
            copy[copy.length - 1] = {
              ...copy[copy.length - 1],
              content: fullText || copy[copy.length - 1]?.content || '',
              pending: false,
            };
          }
          return copy;
        });
      } else {
        setChatError(err.message);
        setMessages(prev => prev.slice(0, -1));
      }
    } finally {
      abortRef.current = null;
      setStreaming(false);
    }
  };

  useEffect(() => {
    chatBottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [messages.length]);

  const resetCuTotals = async () => {
    if (!confirm('确定清零历史累计 CU 统计与会话记录吗？（不影响当前运行中的实例）')) return;
    try {
      await post('/api/cu/reset-totals', {});
      setNotice?.('已重置分账累计统计');
      await refresh(['llm_runtime', 'runtime', 'cu_summary']);
    } catch (e) {
      setError(e.message);
    }
  };

  const combinedHistory = [
    ...(llmScope.history || []).map(item => ({ ...item, scopeLabel: '大模型', scopeKey: 'llm' })),
    ...(imgScope.history || []).map(item => ({ ...item, scopeLabel: '生图', scopeKey: 'image' })),
  ].sort((a, b) => (Number(b.ended_at) || 0) - (Number(a.ended_at) || 0));

  return (
    <div className="machine-layout">
      <div className="stack">
        {settings?.colab_configured === false && (
          <div className="machine-auth-alert" role="status">
            <span>尚未绑定 Google Colab 账号，开机前需先完成 OAuth 授权或导入凭据。</span>
            {openSettings && (
              <Button primary className="mini-btn" onClick={openSettings}>
                前往设置完成授权
              </Button>
            )}
          </div>
        )}

        <section className="machine-card">
          <div className="row between wrap" style={{ gap: '8px' }}>
            <div className="row wrap" style={{ gap: '8px' }}>
              <Status state={llmRuntime?.state || 'off'} />
              <span className="pill tone-muted">{isNinfer ? 'NInfer 极速引擎' : 'llama.cpp (GGUF)'}</span>
              {sharedAccount && <span className="cu-compare-pill">同号双开 · 已独立分账</span>}
            </div>
            <Button className="mini-btn" onClick={() => { loadGpus(); refresh(['llm_runtime', 'cu_summary', 'runtime']); }}>
              <RefreshCw size={13} />
              刷新额度与状态
            </Button>
          </div>

          <h2>
            {activeModelAlias}
            <span className="muted" style={{ fontSize: '14px', fontWeight: 500, marginLeft: '8px' }}>
              · {llmRuntime?.actual_gpu || llmRuntime?.gpu || form.gpu || 'L4'}
            </span>
          </h2>
          <p className="muted">{statusSubtitle}</p>

          {isWaitingCapacity && (
            <div className="waiting-banner" role="status">
              <div className="row between wrap" style={{ gap: '8px' }}>
                <div>
                  <strong>
                    大模型排队抢卡中 · 第 {llmRuntime?.retry_attempt || 0}/{llmRuntime?.retry_max || 0} 轮
                  </strong>
                  <div className="muted small">
                    当前目标：{llmRuntime?.current_target_gpu || llmRuntime?.gpu || 'L4'}
                    {llmRuntime?.next_retry_at ? ` · 下次探测：${waitRemainSec}s` : ''}
                  </div>
                </div>
                <Button className="mini-btn" onClick={() => action('stop')} disabled={!!busy}>
                  <Power size={14} />
                  {busy === 'stop' ? '正在停止…' : '停止抢卡'}
                </Button>
              </div>
            </div>
          )}

          {/* 4 Split-CU KPI cards */}
          <div className="machine-metrics-grid">
            <div className="kpi-card">
              <small><Coins size={12} style={{ verticalAlign: '-2px', marginRight: '4px' }} />账号总剩余额度</small>
              <strong>{balance != null ? formatCu(balance) : '—'}</strong>
              <span>
                {gpuInfo?.assignments_count != null
                  ? `活跃实例 ${gpuInfo.assignments_count} 个${sharedAccount ? '（含生图）' : ''}`
                  : 'Colab Compute Units'}
              </span>
            </div>

            <div className="kpi-card">
              <small><Sparkles size={12} style={{ verticalAlign: '-2px', marginRight: '4px' }} />大模型独立消耗</small>
              <strong>
                {llmSessionCu != null && llmSessionCu > 0
                  ? formatCu(llmSessionCu)
                  : llmRate > 0
                    ? `${Number(llmRate).toFixed(2)} CU/h`
                    : `${Number(llmTotalCu || 0).toFixed(2)} CU 累计`}
              </strong>
              <span>
                {llmRate > 0
                  ? `费率 ${Number(llmRate).toFixed(2)} CU/h · 累计 ${Number(llmTotalCu || 0).toFixed(2)} CU`
                  : `累计 ${Number(llmTotalCu || 0).toFixed(2)} CU（独立计数）`}
              </span>
            </div>

            <div className="kpi-card">
              <small><Cpu size={12} style={{ verticalAlign: '-2px', marginRight: '4px' }} />生图独立消耗（对照）</small>
              <strong>
                {imgSessionCu != null && imgSessionCu > 0
                  ? formatCu(imgSessionCu)
                  : `${Number(imgTotalCu || 0).toFixed(2)} CU 累计`}
              </strong>
              <span>
                {imgScope.active
                  ? `生图运行中（${imgScope.gpu || runtime?.gpu || 'GPU'} · ${Number(imgRate || 0).toFixed(2)} CU/h）`
                  : `生图未开机 · 累计 ${Number(imgTotalCu || 0).toFixed(2)} CU`}
              </span>
            </div>

            <div className="kpi-card">
              <small>{isDisconnected ? '本次累计运行' : '大模型运行时长与请求'}</small>
              <strong>{formatUptime(llmRuntime?.uptime)}</strong>
              <span>
                累计请求 {llmRuntime?.request_count ?? 0} 次 · {(form.mode || 'temporary') === 'temporary' ? `空闲 ${form.idle_minutes ?? 60} 分关机` : '持久模式'}
              </span>
            </div>
          </div>

          <div className="memory-label">
            <span>大模型显存使用</span>
            <strong>
              {showMemory
                ? `${(llmRuntime.memory_used / 1073741824).toFixed(1)} / ${llmRuntime.memory_total ? (llmRuntime.memory_total / 1073741824).toFixed(1) : '—'} GB`
                : '— / — GB'}
            </strong>
          </div>
          <progress max="100" value={memoryPercent} style={{ marginBottom: '14px' }} />

          <ErrorBox error={error || llmRuntime?.error} />

          <div className="row actions wrap">
            {!active && !needsReset && (
              <Button
                primary
                onClick={() => action('start', buildConfigPayload())}
                disabled={!canStart || !form.gpu || !!busy}
              >
                <Power size={17} />
                {busy === 'start' ? '正在申请…' : uncertain ? '正在确认状态…' : `启动 ${form.gpu || 'L4'} 大模型服务`}
              </Button>
            )}
            {active && (
              <Button
                onClick={() => {
                  if (isWaitingCapacity || confirm('关闭大模型运行时将停止 OpenAI API，不会影响生图机器。确定关闭？')) {
                    action('stop');
                  }
                }}
                disabled={!!busy || uncertain}
              >
                <Power size={17} />
                {busy === 'stop' ? '正在停止…' : isWaitingCapacity ? '停止抢卡' : '关闭大模型'}
              </Button>
            )}
            {needsReset && (
              <Button primary={!active} onClick={() => action('reset')} disabled={!!busy}>
                <RotateCcw size={16} />
                {busy === 'reset' ? '正在复位…' : '安全复位（不影响生图）'}
              </Button>
            )}
            {ready && (
              <Button onClick={() => action('restart')} disabled={!!busy || uncertain}>
                <RefreshCw size={16} />
                重启 {isNinfer ? 'ninfer-serve' : 'llama-server'}
              </Button>
            )}
            {switchVm.showAdoptFromImage && (
              <Button
                onClick={handleAdoptFromImage}
                disabled={switchVm.adoptFromImageDisabled}
                title={switchVm.adoptFromImageReason || '不退卡直接接管绘图侧已分配的 GPU'}
              >
                <ArrowRightLeft size={16} />
                {busy === 'adopt-image' ? '正在接管…' : `同卡接管绘画的 ${switchVm.imageGpuLabel}`}
              </Button>
            )}
            {switchVm.showSwitchToImage && (
              <Button
                onClick={handleSwitchToImage}
                disabled={switchVm.switchToImageDisabled}
                title={switchVm.switchToImageReason || '不退卡直接将当前 GPU 切回绘图（ComfyUI）'}
              >
                <ArrowRightLeft size={16} />
                {busy === 'switch-image' ? '正在切至绘画…' : '同卡切至绘画'}
              </Button>
            )}
          </div>
        </section>

        <Section
          title="模型与算力配置"
          action={(
            <Button className="mini-btn" onClick={saveConfig} disabled={!!busy || active}>
              {busy === 'save' ? '保存中…' : '保存配置'}
            </Button>
          )}
        >
          <ErrorBox error={gpuError} retry={() => loadGpus()} />

          <Field label="算力账号（Colab）" hint="可与生图共用同一个账号（如 account4），两边额度分别独立核算">
            <select
              value={targetAccount}
              onChange={e => {
                updateField('account_id', e.target.value);
                loadGpus(e.target.value);
              }}
              disabled={active && !isUnknown}
            >
              {colabAccounts.map(acc => (
                <option key={acc.id} value={acc.id}>
                  {acc.label || acc.id}
                  {acc.account_email ? ` · ${acc.account_email}` : ''}
                  {acc.configured ? ' · 已授权' : ' · 未绑定'}
                </option>
              ))}
            </select>
          </Field>

          <Field label="GPU 型号">
            <select value={form.gpu} onChange={e => updateField('gpu', e.target.value)} disabled={active && !isUnknown}>
              {(gpus.length ? gpus : Object.keys(LLM_GPU_VRAM_GB).map(id => ({ id, name: id }))).map(g => {
                const id = typeof g === 'string' ? g : (g.id || g.name);
                const hint = GPU_HINTS[String(id).toUpperCase()];
                return (
                  <option key={id} value={id} disabled={g.available === false || g.eligible === false}>
                    {id}{hint ? ` · ${hint}` : ''}
                  </option>
                );
              })}
            </select>
          </Field>

          {['A100', 'T4'].includes(String(form.gpu || '').toUpperCase()) && (
            <label className="row" style={{ gap: '8px', cursor: active ? 'not-allowed' : 'pointer' }}>
              <input
                type="checkbox"
                checked={!!form.high_ram}
                disabled={active}
                onChange={e => updateField('high_ram', e.target.checked)}
              />
              <span className="small">启用高内存形态 (High-RAM，A100 解锁 80 GB 显存 / T4 扩展主机内存)</span>
            </label>
          )}

          <Field
            label="模型预设（Qwen4 NInfer · Essay Humanizer v2.0 · Qwen3.8 GGUF）"
            hint={selectedPreset ? `${selectedPreset.notes} · 主权重约 ${selectedPreset.size_gb} GB` : '支持填写任意公开或私有 Hugging Face 仓库'}
          >
            <select value={form.preset_id} onChange={e => selectPreset(e.target.value)} disabled={active}>
              {qwen4Presets.length > 0 && (
                <optgroup label="Qwen4-35B-A3B · NInfer 极速引擎（dsh 实测 L4 256K / G4 512K）">
                  {qwen4Presets.map(p => <option key={p.id} value={p.id}>{p.label}</option>)}
                </optgroup>
              )}
              {humanizerPresets.length > 0 && (
                <optgroup label="Essay Humanizer v2.0 · 中文论文/工科摘要去 AI 味（T4/8G 可跑）">
                  {humanizerPresets.map(p => <option key={p.id} value={p.id}>{p.label}</option>)}
                </optgroup>
              )}
              <optgroup label="Qwen3.8-27B · llama.cpp GGUF">
                {qwen38Presets.map(p => <option key={p.id} value={p.id}>{p.label}</option>)}
              </optgroup>
              <option value="custom">自定义 Hugging Face 仓库…</option>
            </select>
          </Field>

          <div className="download-cache-bar row between wrap" style={{ gap: '8px' }}>
            <div className="row wrap" style={{ gap: '6px', alignItems: 'center' }}>
              <Cloud size={15} />
              <span className="small">
                {driveCachedAll
                  ? 'Google Drive 已缓存当前模型（开机免等 HF 直读）'
                  : '可将当前大模型提前直传入 Drive，加速每次换班开机'}
              </span>
              {activeDlCount > 0 && <span className="pill tone-info">Drive 下载中 ({activeDlCount})</span>}
            </div>
            <div className="row wrap" style={{ gap: '6px' }}>
              <Button className="mini-btn" disabled={cachingDrive} onClick={cacheCurrentModelToDrive}>
                <Download size={13} />
                {cachingDrive ? '入队中…' : driveCachedAll ? '校验重传到 Drive' : '缓存到 Drive'}
              </Button>
              {openModelDownloader && (
                <Button className="mini-btn" onClick={() => openModelDownloader({ tab: 'catalog', category: 'llm' })}>
                  查看模型库/队列
                </Button>
              )}
            </div>
          </div>

          <div className={`vram-meter-bar tone-${vramWarn.level}`} role="status">
            <AlertTriangle size={15} />
            <span>{vramWarn.message}</span>
          </div>

          <div className="grid-two">
            <Field label="推理引擎 (Engine)">
              <select
                value={form.engine || 'llama_cpp'}
                disabled={active}
                onChange={e => {
                  const eng = e.target.value;
                  updateField('engine', eng);
                  if (eng === 'ninfer' && ['f16', 'q8_0', 'q4_0'].includes(form.kv_cache_type)) {
                    updateField('kv_cache_type', form.ninfer_profile === 'g4_sm120a' ? 'nvfp4' : 'int8');
                  } else if (eng === 'llama_cpp' && ['int8', 'fp8', 'nvfp4'].includes(form.kv_cache_type)) {
                    updateField('kv_cache_type', 'q8_0');
                  }
                }}
              >
                <option value="llama_cpp">llama.cpp (通用 GGUF)</option>
                <option value="ninfer">NInfer (Qwen4 混合架构 · DFlash2 极速)</option>
              </select>
            </Field>
            <Field label="上下文长度（ctx_size）">
              <select value={form.ctx_size} onChange={e => updateField('ctx_size', Number(e.target.value))} disabled={active}>
                {CTX_OPTIONS.map(v => (
                  <option key={v} value={v}>{(v / 1024).toFixed(0)}K ({v})</option>
                ))}
              </select>
            </Field>
          </div>

          <div className="grid-two">
            <Field label="KV 缓存精度">
              <select value={form.kv_cache_type} onChange={e => updateField('kv_cache_type', e.target.value)} disabled={active}>
                {form.engine === 'ninfer' ? (
                  <>
                    <option value="int8">INT8（L4 256K 首推）</option>
                    <option value="nvfp4">NVFP4（Blackwell G4 512K 容量翻倍）</option>
                    <option value="fp8">FP8（高精度 SWA 缓存）</option>
                    <option value="f16">FP16</option>
                  </>
                ) : (
                  <>
                    <option value="q8_0">Q8_0（推荐 · 省显存近无损）</option>
                    <option value="q4_0">Q4_0（极限长上下文）</option>
                    <option value="f16">FP16（最高精度 · 占显存多）</option>
                  </>
                )}
              </select>
            </Field>
            <Field label="并发槽位（parallel）">
              <input
                type="number"
                min={1}
                max={16}
                value={form.parallel}
                disabled={active}
                onChange={e => updateField('parallel', Math.max(1, Math.min(16, Number(e.target.value) || 1)))}
              />
            </Field>
          </div>

          <div className="grid-two">
            <Field label="空闲自动关机（分钟）">
              <input
                type="number"
                min={1}
                max={1440}
                value={form.idle_minutes}
                disabled={active || form.mode === 'persistent'}
                onChange={e => updateField('idle_minutes', Math.max(1, Math.min(1440, Number(e.target.value) || 60)))}
              />
            </Field>
            {form.engine === 'ninfer' && (
              <Field label="NInfer 硬件配置档案">
                <select value={form.ninfer_profile || 'l4_sm89'} disabled={active} onChange={e => updateField('ninfer_profile', e.target.value)}>
                  <option value="l4_sm89">L4 Ada sm_89 预编译免编译包（性价比）</option>
                  <option value="g4_sm120a">Blackwell G4 sm_120a 源码全编满血版</option>
                </select>
              </Field>
            )}
          </div>

          <div className="row wrap" style={{ gap: '16px', margin: '6px 0' }}>
            <label className="row" style={{ gap: '7px', cursor: active ? 'not-allowed' : 'pointer' }}>
              <input
                type="checkbox"
                checked={!!form.enable_thinking}
                disabled={active}
                onChange={e => updateField('enable_thinking', e.target.checked)}
              />
              <span>启用思考链（Thinking）</span>
            </label>
            <label className="row" style={{ gap: '7px', cursor: active ? 'not-allowed' : 'pointer' }}>
              <input
                type="checkbox"
                checked={!!form.enable_vision}
                disabled={active}
                onChange={e => updateField('enable_vision', e.target.checked)}
              />
              <span>启用多模态视觉（Overlay / mmproj）</span>
            </label>
            <label className="row" style={{ gap: '7px', cursor: active ? 'not-allowed' : 'pointer' }}>
              <input
                type="checkbox"
                checked={form.use_drive_cache !== false}
                disabled={active}
                onChange={e => updateField('use_drive_cache', e.target.checked)}
              />
              <span>优先从 Drive 缓存加载</span>
            </label>
            <label className="row" style={{ gap: '7px', cursor: active ? 'not-allowed' : 'pointer' }}>
              <input
                type="checkbox"
                checked={form.hf_endpoint === 'https://hf-mirror.com'}
                disabled={active}
                onChange={e => updateField('hf_endpoint', e.target.checked ? 'https://hf-mirror.com' : '')}
              />
              <span>HF-Mirror 国内加速</span>
            </label>
          </div>

          <div className="mode-options">
            {[
              ['temporary', '临时模式', `大模型独立空闲 ${form.idle_minutes ?? 60} 分钟自动关闭，不影响生图`],
              ['persistent', '持久模式', '不自动空闲关机（仍受 Colab 单次最长寿命限制，用完请手动关闭）'],
            ].map(([v, n, d]) => (
              <label key={v} className={`choice ${form.mode === v ? 'selected' : ''}`}>
                <input
                  type="radio"
                  name="llm-runtime-mode"
                  value={v}
                  checked={form.mode === v}
                  onChange={() => updateField('mode', v)}
                  disabled={active}
                />
                <span>
                  <strong>{n}</strong>
                  <small>{d}</small>
                </span>
              </label>
            ))}
          </div>

          <div className="capacity-policy-box">
            <Field label="抢卡策略（支持无空闲自动排队）" hint="固定单卡严格只抢目标型号（如 L4 或 T4）；自动轮询可在无空闲时依次探测备用卡">
              <div className="strategy-tabs" role="radiogroup" aria-label="大模型抢卡策略">
                <button
                  type="button"
                  role="radio"
                  aria-checked={form.gpu_strategy === 'single'}
                  className={form.gpu_strategy === 'single' ? 'active' : ''}
                  disabled={active && !isUnknown}
                  onClick={() => updateField('gpu_strategy', 'single')}
                >
                  仅抢指定卡
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={form.gpu_strategy === 'fallback'}
                  className={form.gpu_strategy === 'fallback' ? 'active' : ''}
                  disabled={active && !isUnknown}
                  onClick={() => updateField('gpu_strategy', 'fallback')}
                >
                  自动轮询候选卡
                </button>
              </div>
            </Field>

            {form.gpu_strategy === 'fallback' && (
              <div className="stack" style={{ gap: '8px', marginTop: '8px' }}>
                <Field label="候选 GPU 序列">
                  <div className="fallback-gpu-list">
                    {allGpuIds.map(id => {
                      const vram = gpuVram(id);
                      const isPrimary = id === form.gpu;
                      const checked = isPrimary || (form.fallback_gpus || []).includes(id);
                      return (
                        <label key={id} className={`fallback-gpu-chip${checked ? ' checked' : ''}`}>
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={isPrimary || (active && !isUnknown)}
                            onChange={() => toggleFallbackGpu(id)}
                          />
                          <span>{id}</span>
                          {vram > 0 && <small>{vram}GB</small>}
                        </label>
                      );
                    })}
                  </div>
                </Field>
              </div>
            )}

            <div className="retry-row" style={{ marginTop: '8px' }}>
              <label className="row" style={{ gap: '8px', cursor: active && !isUnknown ? 'not-allowed' : 'pointer' }}>
                <input
                  type="checkbox"
                  checked={!!form.auto_retry}
                  disabled={active && !isUnknown}
                  onChange={e => updateField('auto_retry', e.target.checked)}
                />
                <strong>无空闲卡时自动排队抢卡（推荐 L4/T4 高峰期开启）</strong>
              </label>
            </div>
          </div>

          <div className="row wrap" style={{ gap: '8px' }}>
            <button type="button" className="mini-btn" onClick={() => setShowCustomFields(v => !v)}>
              <ChevronDown size={13} style={{ transform: showCustomFields ? 'rotate(180deg)' : 'none' }} />
              {showCustomFields ? '收起仓库 / Model ID / HF Token' : '展开仓库 / Model ID / HF Token'}
            </button>
            <button type="button" className="mini-btn" onClick={() => setShowFrpFields(v => !v)}>
              <ChevronDown size={13} style={{ transform: showFrpFields ? 'rotate(180deg)' : 'none' }} />
              {showFrpFields ? '收起 FRP 加密直连配置' : '可选：FRP 直连隧道（省去 WS 中转）'}
            </button>
          </div>

          {(showCustomFields || form.preset_id === 'custom') && (
            <div className="stack" style={{ gap: '10px' }}>
              <div className="grid-two">
                <Field label="Hugging Face 仓库（repo_id）">
                  <input type="text" value={form.repo_id} disabled={active} onChange={e => updateField('repo_id', e.target.value)} />
                </Field>
                <Field label="分支 / Revision（可选，如 AllowA4）">
                  <input type="text" value={form.revision || ''} disabled={active} placeholder="main" onChange={e => updateField('revision', e.target.value)} />
                </Field>
              </div>
              <Field label="主权重文件名">
                <input type="text" value={form.filename} disabled={active} onChange={e => updateField('filename', e.target.value)} />
              </Field>
              <div className="grid-two">
                <Field label={form.engine === 'ninfer' ? 'Engram 词表文件名（可选）' : '视觉权重文件（mmproj，可选）'}>
                  <input
                    type="text"
                    value={(form.engine === 'ninfer' ? form.aux_filename : form.mmproj_filename) || ''}
                    disabled={active}
                    onChange={e => updateField(form.engine === 'ninfer' ? 'aux_filename' : 'mmproj_filename', e.target.value)}
                  />
                </Field>
                <Field label="对外暴露的 Model ID（alias）">
                  <input type="text" value={form.model_alias} disabled={active} onChange={e => updateField('model_alias', e.target.value)} />
                </Field>
              </div>
              <Field label="Hugging Face Token（可选，仅私有或限速仓库需要）">
                <input
                  type="password"
                  placeholder={llmRuntime?.config?.has_hf_token ? '已保存（留空保持不变）' : 'hf_...（公开模型无需填写）'}
                  value={form.hf_token}
                  disabled={active}
                  onChange={e => updateField('hf_token', e.target.value)}
                />
              </Field>
            </div>
          )}

          {showFrpFields && (
            <div className="stack" style={{ gap: '10px' }}>
              <label className="row" style={{ gap: '8px', cursor: active ? 'not-allowed' : 'pointer' }}>
                <input
                  type="checkbox"
                  checked={!!form.frp_enabled}
                  disabled={active}
                  onChange={e => updateField('frp_enabled', e.target.checked)}
                />
                <span className="small">开机时同时拉起 frpc 0.71.0，将 127.0.0.1:18080 直连至 VPS frps</span>
              </label>
              <div className="grid-two">
                <Field label="frps 服务器 IP / 域名">
                  <input type="text" value={form.frp_server_addr || ''} disabled={active} placeholder="1.2.3.4" onChange={e => updateField('frp_server_addr', e.target.value)} />
                </Field>
                <Field label="frps 认证 Token">
                  <input
                    type="password"
                    value={form.frp_token || ''}
                    disabled={active}
                    placeholder={llmRuntime?.config?.has_frp_token ? '已保存（留空保持不变）' : 'FRP Token'}
                    onChange={e => updateField('frp_token', e.target.value)}
                  />
                </Field>
              </div>
              <div className="grid-two">
                <Field label="frps 控制端口">
                  <input type="number" value={form.frp_server_port || 7000} disabled={active} onChange={e => updateField('frp_server_port', Number(e.target.value) || 7000)} />
                </Field>
                <Field label="VPS 远端绑定端口">
                  <input type="number" value={form.frp_remote_port || 7029} disabled={active} onChange={e => updateField('frp_remote_port', Number(e.target.value) || 7029)} />
                </Field>
              </div>
            </div>
          )}
        </Section>
      </div>

      {/* Right Column: OpenAI API Info & Deploy Script, Streaming Chat & Essay Humanizer, Progress & Logs */}
      <div className="stack">
        <Section
          title="OpenAI 兼容 API 与脚本部署"
          action={openSettings && (
            <Button className="mini-btn" onClick={openSettings}>
              <KeyRound size={13} />
              管理 API Key
            </Button>
          )}
        >
          <div className="llm-api-box">
            <div className="row between wrap" style={{ gap: '8px' }}>
              <div>
                <small className="muted">大模型专用 Base URL（推荐）</small>
                <div className="mono small">{snippets.baseUrl}</div>
              </div>
              <Button className="mini-btn" onClick={() => copyText('base', snippets.baseUrl)}>
                {copiedKey === 'base' ? <Check size={13} /> : <Copy size={13} />}
                复制地址
              </Button>
            </div>

            <div className="row between wrap" style={{ gap: '8px' }}>
              <div>
                <small className="muted">统一 Base URL（与生图共用 ds-... 密钥）</small>
                <div className="mono small">{unifiedSnippets.baseUrl}</div>
              </div>
              <Button className="mini-btn" onClick={() => copyText('unified', unifiedSnippets.baseUrl)}>
                {copiedKey === 'unified' ? <Check size={13} /> : <Copy size={13} />}
                复制地址
              </Button>
            </div>

            <div className="row between wrap" style={{ gap: '8px' }}>
              <div>
                <small className="muted">Model ID</small>
                <div className="mono small">{activeModelAlias}</div>
              </div>
              <Button className="mini-btn" onClick={() => copyText('model', activeModelAlias)}>
                {copiedKey === 'model' ? <Check size={13} /> : <Copy size={13} />}
                复制模型名
              </Button>
            </div>
          </div>

          <div className="row between wrap" style={{ gap: '8px' }}>
            <div className="tabs" style={{ marginBottom: 0 }}>
              <button type="button" className={snippetTab === 'curl' ? 'active' : ''} onClick={() => setSnippetTab('curl')}>cURL</button>
              <button type="button" className={snippetTab === 'python' ? 'active' : ''} onClick={() => setSnippetTab('python')}>Python (openai)</button>
              <button type="button" className={snippetTab === 'cli' ? 'active' : ''} onClick={() => setSnippetTab('cli')}>一键脚本部署</button>
            </div>
            <Button
              className="mini-btn"
              onClick={() => {
                const txt = snippetTab === 'curl'
                  ? snippets.curl
                  : snippetTab === 'python'
                    ? snippets.python
                    : (deployScriptData?.cli_command || '');
                copyText('code', txt);
              }}
            >
              {copiedKey === 'code' ? <Check size={13} /> : <Copy size={13} />}
              复制{snippetTab === 'cli' ? '部署命令' : '代码'}
            </Button>
          </div>
          <pre className="llm-code-pre">
            {snippetTab === 'curl'
              ? snippets.curl
              : snippetTab === 'python'
                ? snippets.python
                : (deployScriptData
                    ? `# 终端一行脚本部署当前预设（支持 --auto-retry 抢卡与 --smoke-test 冒烟测试）：\n${deployScriptData.cli_command}\n\n${deployScriptData.colab_script || ''}`
                    : '正在生成当前预设的脚本命令…')}
          </pre>
        </Section>

        <Section
          title="在线流式对话与论文去 AI 味测试"
          action={messages.length > 0 && (
            <Button className="mini-btn" onClick={() => { setMessages([]); setChatStats(null); setChatError(''); }} disabled={streaming}>
              <Trash2 size={13} />
              清空对话
            </Button>
          )}
        >
          {!ready && !IS_DEMO && (
            <p className="muted small">当前大模型尚未就绪，请先在左侧点击「启动 {form.gpu || 'L4'} 大模型服务」，就绪后即可直接对话调试。</p>
          )}

          {/* Essay Humanizer v2.0 Mode Bar */}
          <div className="humanizer-bar">
            <span className="small muted">快捷模式 (Essay Humanizer v2.0)：</span>
            <div className="row wrap" style={{ gap: '6px' }}>
              {Object.values(ESSAY_HUMANIZER_MODES).map(m => (
                <button
                  key={m.id}
                  type="button"
                  disabled={streaming}
                  className={`mini-btn ${humanizerMode === m.id ? 'active-mode' : ''}`}
                  onClick={() => applyHumanizerMode(m.id)}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>

          <div className="grid-two">
            <Field label="Temperature">
              <input
                type="number"
                min={0}
                max={2}
                step={0.05}
                value={temperature}
                onChange={e => setTemperature(Number(e.target.value))}
                disabled={streaming}
              />
            </Field>
            <Field label="Max Tokens">
              <input
                type="number"
                min={64}
                max={32768}
                step={128}
                value={maxTokens}
                onChange={e => setMaxTokens(Number(e.target.value))}
                disabled={streaming}
              />
            </Field>
          </div>

          <Field label="System Prompt">
            <input
              type="text"
              value={systemPrompt}
              onChange={e => setSystemPrompt(e.target.value)}
              disabled={streaming}
            />
          </Field>

          <div className="llm-chat-box">
            <div className="llm-chat-messages">
              {messages.length === 0 ? (
                <div className="muted small" style={{ textAlign: 'center', padding: '24px 8px' }}>
                  {humanizerMode === 'essay'
                    ? '已开启「议论文去 AI 味」模式：直接粘贴中文论文段落发送即可自动应用 v2.0 改写模板'
                    : humanizerMode === 'abstract'
                      ? '已开启「GB/T 6447 工科摘要精修」模式：粘贴论文摘要即可按四要素无损去 AI 味改写'
                      : `发送第一条消息，实时测试 ${activeModelAlias} 流式输出`}
                </div>
              ) : (
                messages.map((m, idx) => {
                  if (m.role === 'user') {
                    return (
                      <div key={idx} className="llm-msg user">
                        <div className="llm-msg-role">渡鸦</div>
                        <div className="llm-msg-body">{m.displayContent || m.content}</div>
                      </div>
                    );
                  }
                  const parsed = splitThinkContent(m.content);
                  return (
                    <div key={idx} className="llm-msg assistant">
                      <div className="llm-msg-role">{activeModelAlias}</div>
                      {parsed.think && (
                        <details className="llm-think-block" open={parsed.thinkingInProgress}>
                          <summary>{parsed.thinkingInProgress ? '思考中…' : '展开思考过程'}</summary>
                          <div className="llm-think-body">{parsed.think}</div>
                        </details>
                      )}
                      <div className="llm-msg-body">{parsed.answer || (m.pending ? '生成中…' : '')}</div>
                    </div>
                  );
                })
              )}
              <div ref={chatBottomRef} />
            </div>

            <ErrorBox error={chatError} />
            {chatStats && (
              <div className="muted small">
                本轮耗时 {chatStats.elapsedSec}s · 约 {chatStats.speed} chunk/s
              </div>
            )}

            <form className="row" style={{ gap: '8px', alignItems: 'flex-end' }} onSubmit={sendChat}>
              <textarea
                rows={2}
                placeholder={
                  ready || IS_DEMO
                    ? (humanizerMode === 'chat' ? '输入测试提示词，Enter 发送，Shift+Enter 换行…' : '粘贴待去 AI 味的论文段落或工科摘要，Enter 一键改写…')
                    : '等待模型启动就绪…'
                }
                value={chatInput}
                disabled={(!ready && !IS_DEMO) || streaming}
                onChange={e => setChatInput(e.target.value)}
                onKeyDown={e => {
                  if (e.nativeEvent?.isComposing || e.isComposing || e.keyCode === 229) return;
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    sendChat();
                  }
                }}
                style={{ flex: 1, minHeight: '46px' }}
              />
              {streaming ? (
                <Button onClick={() => abortRef.current?.abort()}>
                  <Square size={15} />
                  停止
                </Button>
              ) : (
                <Button primary type="submit" disabled={(!ready && !IS_DEMO) || !chatInput.trim()}>
                  <Send size={15} />
                  {humanizerMode === 'chat' ? '发送' : '去 AI 味'}
                </Button>
              )}
            </form>
          </div>
        </Section>

        <Fold title={ready ? '启动进度 · 已完成' : '启动进度'} memory="llm-startup-steps" open={!ready}>
          <ol className="startup-steps">
            {steps.map((s, i) => (
              <li key={s} className={i <= at ? 'done' : ''}>
                <span>{i < at || ready ? <Check size={14} /> : i + 1}</span>
                <div>
                  <strong>{s}</strong>
                  <small>{i < at || ready ? '已完成' : i === at ? '正在进行' : '等待中'}</small>
                </div>
              </li>
            ))}
          </ol>
        </Fold>

        <Fold title={`运行日志与 ${isNinfer ? 'ninfer-serve' : 'llama-server'} 输出`} memory="llm-logs">
          <Button
            onClick={async () => {
              try {
                const res = await api('/api/llm/runtime/logs');
                setLogs(res.logs || []);
                setServerLog(res.server_log || '');
                setError('');
              } catch (e) {
                setError(e.message);
              }
            }}
          >
            <Terminal size={16} />
            刷新日志
          </Button>
          <div className="logs">
            {(logs || llmRuntime?.logs || []).length ? (
              (logs || llmRuntime.logs).map((l, i) => (
                <div key={i}>
                  {`${l.time ? new Date(Number(l.time) * 1000).toLocaleTimeString('zh-CN') + ' · ' : ''}${l.message || JSON.stringify(l)}`}
                </div>
              ))
            ) : (
              <p>暂无运行日志。</p>
            )}
          </div>
          {serverLog && (
            <pre className="llm-code-pre" style={{ maxHeight: '220px' }}>{serverLog}</pre>
          )}
        </Fold>

        <Fold title="分账历史记录（大模型 vs 生图）" memory="llm-cu-history">
          <div className="row between wrap" style={{ gap: '8px' }}>
            <small className="muted">
              合并累计：大模型 {Number(llmTotalCu || 0).toFixed(2)} CU · 生图 {Number(imgTotalCu || 0).toFixed(2)} CU
            </small>
            <Button className="mini-btn" onClick={resetCuTotals}>
              重置累计统计
            </Button>
          </div>
          {combinedHistory.length === 0 ? (
            <p className="muted small">暂无已结束的历史计费记录。</p>
          ) : (
            <div className="stack" style={{ gap: '8px' }}>
              {combinedHistory.slice(0, 15).map((item, idx) => (
                <div key={item.session_id || idx} className="cu-history-row">
                  <div className="row between wrap" style={{ gap: '6px' }}>
                    <strong>
                      [{item.scopeLabel}] {item.gpu || 'GPU'}{item.model ? ` · ${item.model}` : ''}
                    </strong>
                    <strong>{formatCu(item.cu_used)}</strong>
                  </div>
                  <div className="muted small">
                    时长 {formatUptime(item.uptime_seconds)} · 费率 {Number(item.rate_hourly || 0).toFixed(2)} CU/h · 原因 {item.reason || 'stopped'}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Fold>
      </div>
    </div>
  );
}
