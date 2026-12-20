import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ESSAY_HUMANIZER_MODES,
  buildOpenAiSnippets,
  estimateLlmVramGb,
  formatHumanizerPrompt,
  getLlmSwitchState,
  getLlmViewState,
  getLlmVramWarning,
  splitThinkContent,
} from './llmState.js';

test('getLlmViewState maps off, bootstrapping stages, ready, and disconnected cleanly', () => {
  const off = getLlmViewState({ state: 'off' }, '');
  assert.equal(off.active, false);
  assert.equal(off.canStart, true);
  assert.equal(off.needsReset, false);

  const downloading = getLlmViewState({ state: 'downloading_model', runtime_id: 'ep-1' }, '');
  assert.equal(downloading.active, true);
  assert.equal(downloading.ready, false);

  const ready = getLlmViewState({ state: 'ready', runtime_id: 'ep-1', model_alias: 'qwen3.8-27b-uncensored', memory_used: 18e9, memory_total: 24e9 }, '');
  assert.equal(ready.ready, true);
  assert.equal(ready.showMemory, true);
  assert.match(ready.statusSubtitle, /qwen3\.8-27b-uncensored/);

  const disc = getLlmViewState({ state: 'disconnected', runtime_id: 'ep-1', memory_used: 18e9, memory_total: 24e9 }, '');
  assert.equal(disc.needsReset, true);
  assert.equal(disc.showMemory, false);
});

test('getLlmVramWarning flags tight or oversized configs on L4 24GB', () => {
  const est = estimateLlmVramGb({ modelSizeGb: 16.2, enableVision: false, ctxSize: 32768, kvCacheType: 'q8_0' });
  assert.ok(est > 18 && est < 21);

  const ok = getLlmVramWarning({ gpu: 'L4', modelSizeGb: 16.2, enableVision: false, ctxSize: 32768, kvCacheType: 'q8_0' });
  assert.equal(ok.level, 'ok');

  const warn = getLlmVramWarning({ gpu: 'L4', modelSizeGb: 16.2, mmprojGb: 0.87, enableVision: true, ctxSize: 65536, kvCacheType: 'q8_0' });
  assert.ok(['warn', 'danger'].includes(warn.level));

  const danger = getLlmVramWarning({ gpu: 'L4', modelSizeGb: 27.1, enableVision: false, ctxSize: 32768, kvCacheType: 'q8_0' });
  assert.equal(danger.level, 'danger');
});

test('buildOpenAiSnippets builds valid baseUrl and curl/python snippets', () => {
  const res = buildOpenAiSnippets({
    origin: 'https://drawing.tizenty.xyz/',
    basePath: '/api/llm/v1',
    modelAlias: 'qwen3.8-27b-uncensored',
  });
  assert.equal(res.baseUrl, 'https://drawing.tizenty.xyz/api/llm/v1');
  assert.match(res.curl, /https:\/\/drawing\.tizenty\.xyz\/api\/llm\/v1\/chat\/completions/);
  assert.match(res.python, /base_url="https:\/\/drawing\.tizenty\.xyz\/api\/llm\/v1"/);
  assert.match(res.python, /model="qwen3\.8-27b-uncensored"/);
});

test('splitThinkContent handles plain text, streaming open think, and closed think', () => {
  assert.deepEqual(splitThinkContent('你好'), { think: '', answer: '你好', thinkingInProgress: false });
  assert.deepEqual(splitThinkContent('<think>先想一下'), { think: '先想一下', answer: '', thinkingInProgress: true });
  assert.deepEqual(splitThinkContent('<think>思考内容</think>\n正式回答'), {
    think: '思考内容',
    answer: '正式回答',
    thinkingInProgress: false,
  });
  assert.deepEqual(splitThinkContent('<think>第一步</think>中间回答<think>第二步</think>\n最终结论'), {
    think: '第一步\n\n第二步',
    answer: '中间回答\n最终结论',
    thinkingInProgress: false,
  });
  assert.deepEqual(splitThinkContent('<think>第一段</think>正文<think>进行中'), {
    think: '第一段\n\n进行中',
    answer: '正文',
    thinkingInProgress: true,
  });
});

test('NInfer L4/G4 VRAM estimator and Essay Humanizer v2.0 modes work cleanly', () => {
  const l4 = getLlmVramWarning({
    gpu: 'L4',
    engine: 'ninfer',
    ninferProfile: 'l4_sm89',
    presetVramEstimateGb: 19.3,
    ctxSize: 262144,
  });
  assert.equal(l4.level, 'ok');
  assert.equal(l4.estimatedGb, 19.3);

  const g4Ok = getLlmVramWarning({
    gpu: 'G4',
    engine: 'ninfer',
    ninferProfile: 'g4_sm120a',
    presetVramEstimateGb: 45.0,
    ctxSize: 524288,
  });
  assert.equal(g4Ok.level, 'ok');

  const g4OnL4Danger = getLlmVramWarning({
    gpu: 'L4',
    engine: 'ninfer',
    ninferProfile: 'g4_sm120a',
    presetVramEstimateGb: 45.0,
    ctxSize: 524288,
  });
  assert.equal(g4OnL4Danger.level, 'danger');

  const l4OnG4Danger = getLlmVramWarning({
    gpu: 'G4',
    engine: 'ninfer',
    ninferProfile: 'l4_sm89',
    presetVramEstimateGb: 19.3,
    ctxSize: 262144,
  });
  assert.equal(l4OnG4Danger.level, 'danger');

  const l4OnA100Danger = getLlmVramWarning({
    gpu: 'A100',
    engine: 'ninfer',
    ninferProfile: 'l4_sm89',
    presetVramEstimateGb: 19.3,
    ctxSize: 262144,
  });
  assert.equal(l4OnA100Danger.level, 'danger');

  const humanizerT4 = getLlmVramWarning({
    gpu: 'T4',
    engine: 'llama_cpp',
    modelSizeGb: 4.61,
    enableVision: false,
    ctxSize: 16384,
    kvCacheType: 'q8_0',
  });
  assert.equal(humanizerT4.level, 'ok');

  assert.equal(ESSAY_HUMANIZER_MODES.essay.temperature, 0.65);
  assert.equal(ESSAY_HUMANIZER_MODES.abstract.temperature, 0.55);
  assert.equal(ESSAY_HUMANIZER_MODES.abstract.repeat_penalty, 1.05);
  const absPrompt = formatHumanizerPrompt('abstract', '本文提出了一种方法。');
  assert.match(absPrompt, /GB\/T 6447/);
  assert.match(absPrompt, /本文提出了一种方法。/);
});

test('getLlmSwitchState handles LLM <-> Drawing adopt/switch availability and guards', () => {
  const readyImg = { state: 'ready', endpoint: 'ep-img', actual_gpu: 'G4' };
  const offImg = { state: 'off', endpoint: null };
  const readyLlm = { state: 'ready', endpoint: 'ep-llm', actual_gpu: 'L4', active_requests: 0 };
  const offLlm = { state: 'off', endpoint: null };

  // LLM off + Drawing ready -> can adopt from Drawing
  const adopt = getLlmSwitchState({ llmRuntime: offLlm, runtime: readyImg });
  assert.equal(adopt.showAdoptFromImage, true);
  assert.equal(adopt.adoptFromImageDisabled, false);
  assert.equal(adopt.showSwitchToImage, false);
  assert.equal(adopt.imageGpuLabel, 'G4');

  // Active drawing task or sync disables adopt
  const adoptTask = getLlmSwitchState({ llmRuntime: offLlm, runtime: readyImg, activeTasksCount: 1 });
  assert.equal(adoptTask.adoptFromImageDisabled, true);
  assert.match(adoptTask.adoptFromImageReason, /任务/);

  const adoptSync = getLlmSwitchState({ llmRuntime: offLlm, runtime: readyImg, activeSyncCount: 1 });
  assert.equal(adoptSync.adoptFromImageDisabled, true);
  assert.match(adoptSync.adoptFromImageReason, /同步/);

  // LLM ready + Drawing off -> can switch to Drawing
  const toImg = getLlmSwitchState({ llmRuntime: readyLlm, runtime: offImg });
  assert.equal(toImg.showSwitchToImage, true);
  assert.equal(toImg.switchToImageDisabled, false);
  assert.equal(toImg.showAdoptFromImage, false);

  // Streaming chat or active_requests disables switch-to-Drawing
  const toImgStreaming = getLlmSwitchState({ llmRuntime: readyLlm, runtime: offImg, streaming: true });
  assert.equal(toImgStreaming.switchToImageDisabled, true);
  assert.match(toImgStreaming.switchToImageReason, /推理请求/);

  const toImgReq = getLlmSwitchState({
    llmRuntime: { ...readyLlm, active_requests: 2 },
    runtime: offImg,
  });
  assert.equal(toImgReq.switchToImageDisabled, true);

  // Runtime error hides switch buttons safely
  const uncertain = getLlmSwitchState({ llmRuntime: readyLlm, runtime: offImg, runtimeError: 'timeout' });
  assert.equal(uncertain.showSwitchToImage, false);

  // L-9: non-empty busy disables both adopt-from-image and switch-to-image buttons
  const adoptBusy = getLlmSwitchState({ llmRuntime: offLlm, runtime: readyImg, busy: 'start' });
  assert.equal(adoptBusy.showAdoptFromImage, true);
  assert.equal(adoptBusy.adoptFromImageDisabled, true);
  assert.match(adoptBusy.adoptFromImageReason, /操作/);

  const toImgBusy = getLlmSwitchState({ llmRuntime: readyLlm, runtime: offImg, busy: 'stop' });
  assert.equal(toImgBusy.showSwitchToImage, true);
  assert.equal(toImgBusy.switchToImageDisabled, true);
  assert.match(toImgBusy.switchToImageReason, /操作/);
});
