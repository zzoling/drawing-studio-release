import test from 'node:test';
import assert from 'node:assert/strict';
import { getMachineViewState, getMachineSwitchState } from './machineState.js';

test('disconnected runtime hides stale message/memory and requires reset instead of deadlocked start', () => {
  const vm = getMachineViewState({
    state: 'disconnected',
    runtime_id: 'gpu-g4-stale',
    endpoint: 'gpu-g4-stale',
    message: 'ComfyUI已就绪',
    error: 'Colab运行时已回收或释放',
    memory_used: 21071134720,
    memory_total: 102641958912,
  });
  assert.equal(vm.uncertain, false);
  assert.equal(vm.isDisconnected, true);
  assert.equal(vm.active, false);
  assert.equal(vm.canStart, false);
  assert.equal(vm.needsReset, true);
  assert.equal(vm.statusSubtitle, 'Colab运行时已回收或释放');
  assert.equal(vm.showMemory, false);
  assert.equal(vm.memoryPercent, 0);
});

test('error state with retained runtime_id enables reset, while clean error allows start', () => {
  const retained = getMachineViewState({
    state: 'error',
    runtime_id: 'gpu-g4-broken',
    error: 'ComfyUI初始化失败，请检查启动日志',
  });
  assert.equal(retained.canStart, false);
  assert.equal(retained.needsReset, true);
  assert.equal(retained.active, false);

  const clean = getMachineViewState({
    state: 'error',
    runtime_id: null,
    message: 'Colab暂时无可用实例',
  });
  assert.equal(clean.canStart, true);
  assert.equal(clean.needsReset, false);
  assert.equal(clean.statusSubtitle, 'Colab暂时无可用实例');
});

test('allocation_unknown, off, and ready states map cleanly', () => {
  const unknown = getMachineViewState({ state: 'allocation_unknown', endpoint: null });
  assert.equal(unknown.active, true);
  assert.equal(unknown.isUnknown, true);
  assert.equal(unknown.needsReset, true);
  assert.equal(unknown.canStart, false);

  const off = getMachineViewState({ state: 'off', memory_used: 1234 });
  assert.equal(off.active, false);
  assert.equal(off.canStart, true);
  assert.equal(off.needsReset, false);
  assert.equal(off.showMemory, false);

  const ready = getMachineViewState({
    state: 'ready',
    runtime_id: 'gpu-g4-ok',
    memory_used: 25,
    memory_total: 100,
  });
  assert.equal(ready.ready, true);
  assert.equal(ready.active, true);
  assert.equal(ready.needsReset, false);
  assert.equal(ready.statusSubtitle, 'ComfyUI 服务可用');
  assert.equal(ready.showMemory, true);
  assert.equal(ready.memoryPercent, 25);
});

test('waiting_for_capacity exposes active cancelable wait state without memory or reset', () => {
  const waiting = getMachineViewState({
    state: 'waiting_for_capacity',
    gpu: 'G4',
    message: 'G4 暂无空闲算力，28 秒后第 2/21 次抢卡',
    memory_used: null,
  });
  assert.equal(waiting.isWaitingCapacity, true);
  assert.equal(waiting.active, true);
  assert.equal(waiting.canStart, false);
  assert.equal(waiting.needsReset, false);
  assert.equal(waiting.showMemory, false);
  assert.equal(waiting.statusSubtitle, 'G4 暂无空闲算力，28 秒后第 2/21 次抢卡');
});

test('getMachineSwitchState enables/disables Drawing <-> LLM same-GPU switch buttons cleanly', () => {
  const readyImg = { state: 'ready', endpoint: 'ep-1', actual_gpu: 'G4' };
  const offImg = { state: 'off', endpoint: null };
  const readyLlm = { state: 'ready', endpoint: 'ep-2', actual_gpu: 'L4', active_requests: 0 };
  const offLlm = { state: 'off', endpoint: null };

  // Drawing ready + LLM off -> can switch to LLM
  const s1 = getMachineSwitchState({ runtime: readyImg, llmRuntime: offLlm });
  assert.equal(s1.showSwitchToLlm, true);
  assert.equal(s1.switchToLlmDisabled, false);
  assert.equal(s1.showAdoptFromLlm, false);

  // Active drawing task or model sync disables switch-to-LLM with reason
  const s1Task = getMachineSwitchState({ runtime: readyImg, llmRuntime: offLlm, activeTasksCount: 1 });
  assert.equal(s1Task.showSwitchToLlm, true);
  assert.equal(s1Task.switchToLlmDisabled, true);
  assert.match(s1Task.switchToLlmReason, /绘图任务/);

  const s1Sync = getMachineSwitchState({ runtime: readyImg, llmRuntime: offLlm, activeSyncCount: 2 });
  assert.equal(s1Sync.switchToLlmDisabled, true);
  assert.match(s1Sync.switchToLlmReason, /模型正在同步/);

  // Drawing off + LLM ready -> can adopt from LLM
  const s2 = getMachineSwitchState({ runtime: offImg, llmRuntime: readyLlm });
  assert.equal(s2.showSwitchToLlm, false);
  assert.equal(s2.showAdoptFromLlm, true);
  assert.equal(s2.adoptFromLlmDisabled, false);
  assert.equal(s2.llmGpuLabel, 'L4');

  // Active LLM request disables adopt-from-LLM
  const s2Busy = getMachineSwitchState({
    runtime: offImg,
    llmRuntime: { ...readyLlm, active_requests: 1 },
  });
  assert.equal(s2Busy.showAdoptFromLlm, true);
  assert.equal(s2Busy.adoptFromLlmDisabled, true);
  assert.match(s2Busy.adoptFromLlmReason, /推理请求/);

  // Both active or uncertain -> neither switch button shown
  const sBoth = getMachineSwitchState({ runtime: readyImg, llmRuntime: readyLlm });
  assert.equal(sBoth.showSwitchToLlm, false);
  assert.equal(sBoth.showAdoptFromLlm, false);

  const sErr = getMachineSwitchState({ runtime: readyImg, llmRuntime: offLlm, llmError: 'network' });
  assert.equal(sErr.showSwitchToLlm, false);

  // L-4 & L-9: non-empty busy or switchingAccount disables both switch directions
  const sBusy = getMachineSwitchState({ runtime: readyImg, llmRuntime: offLlm, busy: 'restart' });
  assert.equal(sBusy.showSwitchToLlm, true);
  assert.equal(sBusy.switchToLlmDisabled, true);
  assert.match(sBusy.switchToLlmReason, /操作/);

  const sAcc = getMachineSwitchState({ runtime: offImg, llmRuntime: readyLlm, switchingAccount: true });
  assert.equal(sAcc.showAdoptFromLlm, true);
  assert.equal(sAcc.adoptFromLlmDisabled, true);
  assert.match(sAcc.adoptFromLlmReason, /账号/);
});
