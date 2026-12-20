export const LLM_GPU_VRAM_GB = {
  G4: 96,
  H100: 80,
  A100_80GB: 80,
  A100: 40,
  L4: 24,
  V100: 16,
  T4: 16,
};

export const ESSAY_HUMANIZER_MODES = {
  chat: {
    id: 'chat',
    label: '通用对话',
    temperature: 0.7,
    top_p: 0.95,
    repeat_penalty: 1.0,
    max_tokens: 2048,
    systemPrompt: '你是一个直率、有帮助且不受多余限制的 AI 助手。',
    template: text => text,
  },
  essay: {
    id: 'essay',
    label: '议论文去 AI 味',
    temperature: 0.65,
    top_p: 0.92,
    repeat_penalty: 1.05,
    max_tokens: 2048,
    systemPrompt: '你是专注于学术论文润色的中文编辑助手，擅长保持原意与逻辑并去除 AI 生成痕迹。',
    template: text =>
      `【任务：中文议论文去AI味润色】\n` +
      `请改写下面这段学术议论文正文，使其读起来像中国学者独立撰写的自然学术写作：\n` +
      `1. 只根据原文已有论据、逻辑关系和数据改写，不新增具体数据、实验结论或文献。\n` +
      `2. 去除“首先、其次、此外、综上所述、值得注意的是、显而易见”等机械连接词和空洞套话，改用自然逻辑过渡。\n` +
      `3. 避免“不仅是……更是……”、“既……又……”排比对称句与过度整齐的三段式模板。\n` +
      `4. 保持专业严谨，直接输出润色后的正文，不要额外解释：\n\n${text}`,
  },
  abstract: {
    id: 'abstract',
    label: '工科摘要精修 (GB/T 6447)',
    temperature: 0.55,
    top_p: 0.92,
    repeat_penalty: 1.05,
    max_tokens: 768,
    systemPrompt: '你是精通 GB/T 6447 工科中文学术摘要规范的资深审稿编辑，严禁篡改实验数值、指标和术语。',
    template: text =>
      `【任务：中文工科论文摘要去AI味精修】\n` +
      `请按照 GB/T 6447 工科论文摘要规范改写以下中文摘要：\n` +
      `1. 按“研究目的—采用方法—实验验证与结果—核心结论”自然衔接，语言客观紧凑。\n` +
      `2. 严格保留所有技术术语、公式变量及实验数值，不得臆测补充未给出的定量结果。\n` +
      `3. 剔除“本研究旨在探讨……，具有重要的理论和实际意义”等空泛表述。\n` +
      `4. 精简为一段规范中文工科摘要，直接输出改写结果：\n\n${text}`,
  },
};

export function formatHumanizerPrompt(modeId, userText) {
  const mode = ESSAY_HUMANIZER_MODES[modeId] || ESSAY_HUMANIZER_MODES.chat;
  return mode.template(String(userText || '').trim());
}

export function getLlmViewState(llmRuntime, llmError) {
  const uncertain = !llmRuntime || !!llmError;
  const state = llmRuntime?.state;
  const engine = llmRuntime?.engine || llmRuntime?.config?.engine || 'llama_cpp';
  const engineBin = engine === 'ninfer' ? 'ninfer-serve' : 'llama-server';
  const hasRuntimeId = Boolean(llmRuntime?.runtime_id || llmRuntime?.endpoint);
  const isUnknown = state === 'allocation_unknown';
  const isDisconnected = state === 'disconnected';
  const isWaitingCapacity = state === 'waiting_for_capacity';
  const active = [
    'allocation_unknown',
    'stopping',
    'allocating',
    'waiting_for_capacity',
    'bootstrapping',
    'downloading_binary',
    'downloading_model',
    'starting_llm',
    'ready',
  ].includes(state);
  const ready = state === 'ready';
  const canStart = !uncertain && !hasRuntimeId && ['off', 'error'].includes(state);
  const needsReset = !uncertain && (isUnknown || isDisconnected || (state === 'error' && hasRuntimeId));

  let statusSubtitle;
  if (ready) {
    statusSubtitle = `OpenAI 兼容接口在线（${llmRuntime?.model_alias || llmRuntime?.config?.model_alias || 'LLM'} · ${engine === 'ninfer' ? 'NInfer' : 'llama.cpp'}）`;
  } else if (uncertain) {
    statusSubtitle = '正在获取大模型机器状态，请稍候…';
  } else if (isDisconnected) {
    statusSubtitle = llmRuntime?.error || 'Colab LLM 运行时连接已中断，请安全复位后重新开机';
  } else if (isWaitingCapacity) {
    statusSubtitle = llmRuntime?.message || '暂无空闲算力，正在自动排队抢卡…';
  } else if (state === 'downloading_binary') {
    statusSubtitle = llmRuntime?.message || `正在下载并校验 ${engineBin}…`;
  } else if (state === 'downloading_model') {
    statusSubtitle = llmRuntime?.message || '正在优先检查 Drive 缓存或从 Hugging Face 拉取权重…';
  } else if (state === 'starting_llm') {
    statusSubtitle = llmRuntime?.message || '正在加载模型至显存并启动 OpenAI 服务…';
  } else {
    statusSubtitle = llmRuntime?.message || '按需部署 Qwen4 256K/512K NInfer、Essay Humanizer v2.0 或 Qwen3.8 OpenAI 服务';
  }

  const showMemory = !uncertain && !isDisconnected && !isWaitingCapacity && state !== 'off' && llmRuntime?.memory_used != null;
  const memoryPercent = showMemory && llmRuntime?.memory_total
    ? Math.min(100, (100 * llmRuntime.memory_used) / llmRuntime.memory_total)
    : 0;

  return {
    uncertain,
    state,
    engine,
    hasRuntimeId,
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
  };
}

export function estimateLlmVramGb({
  modelSizeGb = 16.2,
  mmprojGb = 0.87,
  enableVision = false,
  ctxSize = 32768,
  kvCacheType = 'q8_0',
  engine = 'llama_cpp',
  ninferProfile = 'l4_sm89',
  presetVramEstimateGb = null,
}) {
  if (engine === 'ninfer') {
    if (presetVramEstimateGb != null && Number(presetVramEstimateGb) > 0) {
      return Number(Number(presetVramEstimateGb).toFixed(1));
    }
    if (ninferProfile === 'g4_sm120a') {
      return Number(Math.max(36, (Number(modelSizeGb) || 33.7) + 11.3).toFixed(1));
    }
    // L4 host-expert + RAM Engram hybrid residency keeps active VRAM ~19.3 GB at 256K int8
    const extraCtx = Math.max(0, ((Number(ctxSize) || 262144) - 262144) / 131072) * 2.0;
    return Number((19.3 + extraCtx).toFixed(1));
  }

  const weights = Math.max(0, Number(modelSizeGb) || 0) + (enableVision ? Math.max(0, Number(mmprojGb) || 0) : 0);
  const ctxK = Math.max(1, (Number(ctxSize) || 32768) / 1024);
  const kvPer1k = kvCacheType === 'f16' ? 0.14 : kvCacheType === 'q4_0' ? 0.045 : 0.08;
  const overhead = 1.2;
  return Number((weights + overhead + ctxK * kvPer1k).toFixed(1));
}

export function getLlmVramWarning({
  gpu = 'L4',
  modelSizeGb = 16.2,
  mmprojGb = 0.87,
  enableVision = false,
  ctxSize = 32768,
  kvCacheType = 'q8_0',
  engine = 'llama_cpp',
  ninferProfile = 'l4_sm89',
  presetVramEstimateGb = null,
  highRam = false,
}) {
  const gpuKey = String(gpu || 'L4').toUpperCase();
  const baseVram = LLM_GPU_VRAM_GB[gpuKey] || 0;
  const gpuVramGb = (gpuKey === 'A100' && highRam) ? 80 : baseVram;
  const estimatedGb = estimateLlmVramGb({
    modelSizeGb,
    mmprojGb,
    enableVision,
    ctxSize,
    kvCacheType,
    engine,
    ninferProfile,
    presetVramEstimateGb,
  });

  if (engine === 'ninfer') {
    if (ninferProfile === 'g4_sm120a') {
      if (gpuKey && gpuKey !== 'G4') {
        return {
          level: 'danger',
          estimatedGb,
          gpuVramGb,
          message: `NInfer G4 满血版 (sm_120a / AllowA4) 仅适配 Blackwell G4 显卡，当前选择了 ${gpuKey}；请切换为 G4 或改选「L4 256K / llama.cpp」预设`,
        };
      }
      return {
        level: 'ok',
        estimatedGb,
        gpuVramGb,
        message: `Blackwell G4 满血编排（权重 + PLE 全驻显存，剩余空间自动构建 ~60 GB NVFP4 KV 池，支持 12×512K）`,
      };
    }
    if (gpuKey && gpuKey !== 'L4') {
      return {
        level: 'danger',
        estimatedGb,
        gpuVramGb,
        message: `NInfer L4 预编译版 (sm_89) 仅适配 NVIDIA L4 显卡（不支持 ${gpuKey}），请切换为 L4 或改用 llama.cpp 预设`,
      };
    }
    return {
      level: 'ok',
      estimatedGb,
      gpuVramGb,
      message: `L4 锁页专家 + RAM Engram + Vision Overlay 混合编排：预估显存约 ${estimatedGb} / ${gpuVramGb || 24} GB（留有 ~3.2 GB 安全余量，支持 2×256K）`,
    };
  }

  if (!gpuVramGb) {
    return { level: 'ok', estimatedGb, gpuVramGb: 0, message: `预估显存占用约 ${estimatedGb} GB` };
  }
  if (estimatedGb > gpuVramGb - 0.5) {
    return {
      level: 'danger',
      estimatedGb,
      gpuVramGb,
      message: `预估显存 ${estimatedGb} GB 接近或超出 ${gpuKey}（${gpuVramGb} GB）上限，建议减小上下文、开启 Q8/Q4 KV 缓存或改用 A100/G4`,
    };
  }
  if (estimatedGb > gpuVramGb - 2.2) {
    return {
      level: 'warn',
      estimatedGb,
      gpuVramGb,
      message: `预估显存 ${estimatedGb} / ${gpuVramGb} GB（余量较紧），建议保持 Q8_0 KV 缓存或适当降低 ctx_size`,
    };
  }
  return {
    level: 'ok',
    estimatedGb,
    gpuVramGb,
    message: `预估显存 ${estimatedGb} / ${gpuVramGb} GB（${gpuKey} 余量充足）`,
  };
}

export function buildOpenAiSnippets({ origin = 'https://drawing.tizenty.xyz', basePath = '/api/llm/v1', modelAlias = 'qwen3.8-27b-uncensored' }) {
  const cleanOrigin = String(origin || '').replace(/\/+$/, '');
  const cleanPath = String(basePath || '/api/llm/v1');
  const baseUrl = `${cleanOrigin}${cleanPath.startsWith('/') ? '' : '/'}${cleanPath}`;
  const curl = [
    `curl -sS ${baseUrl}/chat/completions \\`,
    `  -H "Authorization: Bearer $DRAW_API_KEY" \\`,
    `  -H "Content-Type: application/json" \\`,
    `  -d '{`,
    `    "model": "${modelAlias}",`,
    `    "messages": [{"role": "user", "content": "你好，介绍一下你自己"}],`,
    `    "stream": true`,
    `  }'`,
  ].join('\n');

  const python = [
    `from openai import OpenAI`,
    ``,
    `client = OpenAI(`,
    `    base_url="${baseUrl}",`,
    `    api_key="ds-你的API密钥",`,
    `)`,
    ``,
    `resp = client.chat.completions.create(`,
    `    model="${modelAlias}",`,
    `    messages=[{"role": "user", "content": "你好"}],`,
    `    stream=True,`,
    `)`,
    `for chunk in resp:`,
    `    delta = chunk.choices[0].delta.content or ""`,
    `    print(delta, end="", flush=True)`,
  ].join('\n');

  return { baseUrl, curl, python };
}

export function splitThinkContent(rawText) {
  const text = String(rawText || '');
  const openTag = '<think>';
  const closeTag = '</think>';
  const thinks = [];
  const answers = [];
  let pos = 0;
  let thinkingInProgress = false;

  while (pos < text.length) {
    const start = text.indexOf(openTag, pos);
    if (start === -1) {
      answers.push(text.slice(pos));
      break;
    }
    if (start > pos) {
      answers.push(text.slice(pos, start));
    }
    const innerStart = start + openTag.length;
    const end = text.indexOf(closeTag, innerStart);
    if (end === -1) {
      const pendingThink = text.slice(innerStart).trim();
      if (pendingThink) thinks.push(pendingThink);
      thinkingInProgress = true;
      break;
    }
    const block = text.slice(innerStart, end).trim();
    if (block) thinks.push(block);
    pos = end + closeTag.length;
  }

  return {
    think: thinks.join('\n\n'),
    answer: answers.join('').trimStart(),
    thinkingInProgress,
  };
}

export function getLlmSwitchState({
  llmRuntime,
  llmError,
  runtime,
  runtimeError,
  activeTasksCount = 0,
  activeSyncCount = 0,
  busy = '',
  streaming = false,
} = {}) {
  const llm = getLlmViewState(llmRuntime, llmError);
  const imgUncertain = !runtime || !!runtimeError;
  const imgState = runtime?.state;
  const imgHasRuntimeId = Boolean(runtime?.runtime_id || runtime?.endpoint);
  const imgIdle = !imgUncertain && !imgHasRuntimeId && ['off', 'error'].includes(imgState);
  const imgReady = !imgUncertain && imgState === 'ready' && imgHasRuntimeId;
  const llmActiveReqs = Number(llmRuntime?.active_requests || 0);

  const imageGpuLabel = runtime?.actual_gpu || runtime?.gpu || 'GPU';
  const llmGpuLabel = llmRuntime?.actual_gpu || llmRuntime?.gpu || 'GPU';

  const showAdoptFromImage = llm.canStart && imgReady;
  let adoptFromImageReason = '';
  if (busy) {
    adoptFromImageReason = '正在执行机器操作，请稍候';
  } else if (activeTasksCount > 0) {
    adoptFromImageReason = `绘图侧有 ${activeTasksCount} 个进行中的任务，请等待完成或取消后再接管`;
  } else if (activeSyncCount > 0) {
    adoptFromImageReason = `绘图侧有 ${activeSyncCount} 个模型正在同步，请等待完成后再接管`;
  } else if (!showAdoptFromImage) {
    adoptFromImageReason = '需要大模型侧空闲且绘图机器就绪';
  }
  const adoptFromImageDisabled = !showAdoptFromImage || Boolean(busy) || activeTasksCount > 0 || activeSyncCount > 0;

  const showSwitchToImage = !llm.uncertain && llm.ready && llm.hasRuntimeId && imgIdle;
  let switchToImageReason = '';
  if (busy) {
    switchToImageReason = '正在执行机器操作，请稍候';
  } else if (streaming || llmActiveReqs > 0) {
    switchToImageReason = '大模型正在处理对话或推理请求，请等待完成后再切至绘画';
  } else if (!showSwitchToImage) {
    switchToImageReason = '需要大模型就绪且绘图侧未开机';
  }
  const switchToImageDisabled = !showSwitchToImage || Boolean(busy) || Boolean(streaming) || llmActiveReqs > 0;

  return {
    showAdoptFromImage,
    adoptFromImageDisabled,
    adoptFromImageReason,
    showSwitchToImage,
    switchToImageDisabled,
    switchToImageReason,
    imageGpuLabel,
    llmGpuLabel,
  };
}
