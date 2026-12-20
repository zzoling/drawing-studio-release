export const GPU_VRAM_GB = {
  G4: 96,
  H100: 80,
  A100_80GB: 80,
  A100: 40,
  L4: 24,
  V100: 16,
  T4: 16,
};

export const HIGH_RAM_FIXED_GPUS = new Set(['L4', 'G4', 'H100', 'V5E1', 'V6E1']);

export function isHighRamToggleableGpu(gpu) {
  const upper = String(gpu || '').trim().toUpperCase();
  return !upper || !HIGH_RAM_FIXED_GPUS.has(upper);
}

export function effectiveGpuVramGb(gpu, highRam = false, fallbackMemory = 0) {
  const upper = String(gpu || '').trim().toUpperCase();
  if (upper === 'A100' && Boolean(highRam)) {
    return 80;
  }
  return GPU_VRAM_GB[upper] ?? (Number(fallbackMemory) || 0);
}

export function getMachineViewState(runtime, runtimeError) {
  const uncertain = !runtime || !!runtimeError;
  const state = runtime?.state;
  const hasRuntimeId = Boolean(runtime?.runtime_id || runtime?.endpoint);
  const isUnknown = state === 'allocation_unknown';
  const isDisconnected = state === 'disconnected';
  const isWaitingCapacity = state === 'waiting_for_capacity';
  const active = ['allocation_unknown', 'stopping', 'allocating', 'waiting_for_capacity', 'bootstrapping', 'syncing', 'starting', 'starting_comfy', 'ready'].includes(
    state,
  );
  const ready = state === 'ready';
  const canStart = !uncertain && !hasRuntimeId && ['off', 'error'].includes(state);
  const needsReset = !uncertain && (isUnknown || isDisconnected || (state === 'error' && hasRuntimeId));

  let statusSubtitle;
  if (ready) {
    statusSubtitle = 'ComfyUI 服务可用';
  } else if (uncertain) {
    statusSubtitle = '正在获取机器状态，请稍候…';
  } else if (isDisconnected) {
    statusSubtitle =
      runtime?.error ||
      '本地隧道已断开（远端实例可能仍在运行计费：点「刷新额度」尝试重连，若不再使用请确认停机后再复位）';
  } else if (isWaitingCapacity) {
    statusSubtitle = runtime?.message || '暂无空闲算力，正在自动排队抢卡…';
  } else {
    statusSubtitle = runtime?.message || '按需启动你的绘图与视频计算环境';
  }

  const showMemory = !uncertain && !isDisconnected && !isWaitingCapacity && state !== 'off' && runtime?.memory_used != null;
  const memoryPercent = showMemory && runtime?.memory_total
    ? Math.min(100, (100 * runtime.memory_used) / runtime.memory_total)
    : 0;

  return {
    uncertain,
    state,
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

export function getMachineSwitchState({
  runtime,
  runtimeError,
  llmRuntime,
  llmError,
  activeTasksCount = 0,
  activeSyncCount = 0,
  busy = '',
  switchingAccount = false,
} = {}) {
  const img = getMachineViewState(runtime, runtimeError);
  const llmUncertain = !llmRuntime || !!llmError;
  const llmState = llmRuntime?.state;
  const llmHasRuntimeId = Boolean(llmRuntime?.runtime_id || llmRuntime?.endpoint);
  const llmIdle = !llmUncertain && !llmHasRuntimeId && ['off', 'error'].includes(llmState);
  const llmReady = !llmUncertain && llmState === 'ready' && llmHasRuntimeId;
  const llmActiveReqs = Number(llmRuntime?.active_requests || 0);
  const isBusy = Boolean(busy) || Boolean(switchingAccount);

  const imageGpuLabel = runtime?.actual_gpu || runtime?.gpu || 'GPU';
  const llmGpuLabel = llmRuntime?.actual_gpu || llmRuntime?.gpu || 'GPU';

  const showSwitchToLlm = !img.uncertain && img.ready && img.hasRuntimeId && llmIdle;
  let switchToLlmReason = '';
  if (switchingAccount) {
    switchToLlmReason = '正在切换 Colab 账号，请稍候';
  } else if (busy) {
    switchToLlmReason = '正在执行机器操作，请稍候';
  } else if (activeTasksCount > 0) {
    switchToLlmReason = `当前有 ${activeTasksCount} 个进行中的绘图任务，请等待完成或取消后再切至 LLM`;
  } else if (activeSyncCount > 0) {
    switchToLlmReason = `当前有 ${activeSyncCount} 个模型正在同步，请等待完成后再切至 LLM`;
  } else if (!showSwitchToLlm) {
    switchToLlmReason = '需要绘图机器就绪且大模型侧空闲';
  }
  const switchToLlmDisabled = !showSwitchToLlm || isBusy || activeTasksCount > 0 || activeSyncCount > 0;

  const showAdoptFromLlm = img.canStart && llmReady;
  let adoptFromLlmReason = '';
  if (switchingAccount) {
    adoptFromLlmReason = '正在切换 Colab 账号，请稍候';
  } else if (busy) {
    adoptFromLlmReason = '正在执行机器操作，请稍候';
  } else if (llmActiveReqs > 0) {
    adoptFromLlmReason = `大模型正在处理 ${llmActiveReqs} 个活跃推理请求，请等待完成后再接管`;
  } else if (!showAdoptFromLlm) {
    adoptFromLlmReason = '需要绘图侧未开机且大模型机器就绪';
  }
  const adoptFromLlmDisabled = !showAdoptFromLlm || isBusy || llmActiveReqs > 0;

  return {
    showSwitchToLlm,
    switchToLlmDisabled,
    switchToLlmReason,
    showAdoptFromLlm,
    adoptFromLlmDisabled,
    adoptFromLlmReason,
    imageGpuLabel,
    llmGpuLabel,
  };
}
