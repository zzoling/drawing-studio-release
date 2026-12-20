import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  RECOMMENDED_BUDGET_DEFAULTS,
  normalizeBudgetInput,
  computeBudgetProgress,
  evaluateOAuthExpiryBadge,
  shouldShowOAuthExpiryBanner,
  summarizePreflight,
  getWizardStepsState,
  resolveInitialWizardStep,
  clampWizardStep,
} from './quickstartState.js';
import { demoApi, getDemoState, resetDemoState } from './demoApi.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

test('computeBudgetProgress maps disabled, ok, warning (80%), exceeded (100%), and unlimited limits', () => {
  const disabled = computeBudgetProgress({
    enabled: false,
    session_used_cu: 9.0,
    session_limit_cu: 5.0,
    daily_used_cu: 20.0,
    daily_limit_cu: 15.0,
    action: 'block_new_jobs',
  });
  assert.equal(disabled.status, 'disabled');
  assert.equal(disabled.tone, 'muted');
  assert.equal(disabled.isExceeded, false);

  const ok = computeBudgetProgress({
    enabled: true,
    session_used_cu: 2.0,
    session_limit_cu: 5.0,
    daily_used_cu: 6.0,
    daily_limit_cu: 15.0,
    warn_ratio: 0.8,
    status: 'ok',
    action: 'block_new_jobs',
  });
  assert.equal(ok.status, 'ok');
  assert.equal(ok.tone, 'ok');
  assert.equal(ok.sessionPercent, 40);
  assert.equal(ok.dailyPercent, 40);
  assert.equal(ok.sessionTone, 'ok');

  const warn = computeBudgetProgress({
    enabled: true,
    session_used_cu: 4.2,
    session_limit_cu: 5.0,
    daily_used_cu: 4.2,
    daily_limit_cu: 15.0,
    warn_ratio: 0.8,
    status: 'warning',
    action: 'block_new_jobs',
  });
  assert.equal(warn.status, 'warning');
  assert.equal(warn.tone, 'warn');
  assert.equal(warn.sessionPercent, 84);
  assert.equal(warn.sessionTone, 'warn');
  assert.equal(warn.isWarning, true);

  const exceeded = computeBudgetProgress({
    enabled: true,
    session_used_cu: 6.2,
    session_limit_cu: 5.0,
    daily_used_cu: 6.2,
    daily_limit_cu: null,
    warn_ratio: 0.8,
    status: 'exceeded',
    exceeded_reason: '单次会话已用 6.20 / 5.00 CU',
    action: 'auto_stop',
  });
  assert.equal(exceeded.status, 'exceeded');
  assert.equal(exceeded.tone, 'danger');
  assert.equal(exceeded.sessionPercent, 100);
  assert.equal(exceeded.sessionTone, 'danger');
  assert.equal(exceeded.dailyTone, 'muted');
  assert.match(exceeded.dailySummary, /不限/);
});

test('normalizeBudgetInput validates limits, warn_ratio, and action strictly', () => {
  const ok = normalizeBudgetInput({
    enabled: true,
    session_limit_cu: '',
    daily_limit_cu: '15.5',
    warn_ratio: 0.8,
    action: 'auto_stop',
  });
  assert.equal(ok.ok, true);
  assert.equal(ok.value.session_limit_cu, null);
  assert.equal(ok.value.daily_limit_cu, 15.5);
  assert.equal(ok.value.action, 'auto_stop');

  assert.equal(normalizeBudgetInput({ session_limit_cu: -2 }).ok, false);
  assert.equal(normalizeBudgetInput({ daily_limit_cu: 0 }).ok, false);
  assert.equal(normalizeBudgetInput({ session_limit_cu: 1e-9 }).ok, false);
  assert.equal(normalizeBudgetInput({ session_limit_cu: 0.0004 }).ok, false);
  assert.equal(normalizeBudgetInput({ daily_limit_cu: 1e300 }).ok, false);
  assert.equal(normalizeBudgetInput({ enabled: 'false' }).ok, false);
  assert.equal(normalizeBudgetInput({ enabled: 'true' }).ok, false);
  assert.equal(normalizeBudgetInput({ warn_ratio: 1.2 }).ok, false);
  assert.equal(normalizeBudgetInput({ action: 'bad_action' }).ok, false);
});

test('QuickStartWizard regression guard: Modal uses modal-footer, single-effect preflight, and warning-only dismiss', () => {
  const src = fs.readFileSync(path.join(__dirname, 'components/QuickStartWizard.jsx'), 'utf8');
  assert.doesNotMatch(src, /<Modal[\s\S]{0,250}\bactions=/, 'Modal does not accept actions prop; buttons must be inside children');
  assert.match(src, /className="modal-footer"/, 'QuickStartWizard must render footer buttons in modal-footer');
  assert.match(src, /preflightReqId/, 'QuickStartWizard must guard against stale preflight responses');
  assert.match(src, /dismissExpiryBanner/, 'QuickStartWizard must allow dismissing OAuth 7-day expiry warning');
  // Verify openModal does not double-fire checkPreflight (single useEffect owns initial preflight + step resolve)
  const openModalMatch = src.match(/const openModal = [\s\S]*?\n  \};/);
  assert.ok(openModalMatch, 'openModal handler should exist');
  assert.doesNotMatch(openModalMatch[0], /checkPreflight\(/, 'openModal must not invoke checkPreflight directly to avoid double-fire reqId collision');
  assert.match(src, /checkPreflight\(selectedId\)\.then\(/, 'useEffect must resolve initial step after single preflight completes');
  assert.match(src, /expiryBadge\.level === 'warning'/, 'OAuth expiry dismiss must be scoped to warning level so expired alerts reappear');
});

test('evaluateOAuthExpiryBadge handles 7-day GCP Testing expiry boundaries cleanly', () => {
  assert.equal(evaluateOAuthExpiryBadge(null).visible, false);
  assert.equal(evaluateOAuthExpiryBadge(4.9).visible, false);

  const warn5 = evaluateOAuthExpiryBadge(5.0);
  assert.equal(warn5.visible, true);
  assert.equal(warn5.level, 'warning');
  assert.equal(warn5.tone, 'warn');

  const exp7 = evaluateOAuthExpiryBadge({
    level: 'expired',
    days_since_auth: 7.4,
    message: 'Refresh Token 可能已过期',
    setup_doc_url: 'https://example.com/OAUTH_SETUP.md',
  });
  assert.equal(exp7.visible, true);
  assert.equal(exp7.level, 'expired');
  assert.equal(exp7.tone, 'danger');
  assert.equal(exp7.setupDocUrl, 'https://example.com/OAUTH_SETUP.md');

  // Dismissing warning hides warning, but upgrading to expired resurfaces the banner
  assert.equal(shouldShowOAuthExpiryBanner(warn5, ''), true);
  assert.equal(shouldShowOAuthExpiryBanner(warn5, 'warning'), false);
  assert.equal(shouldShowOAuthExpiryBanner(exp7, 'warning'), true);
  assert.equal(shouldShowOAuthExpiryBanner(evaluateOAuthExpiryBadge(null), ''), false);
});

test('summarizePreflight and wizard step state transitions work accurately', () => {
  const pfMissing = summarizePreflight({
    ready: false,
    models_ready: false,
    budget_ok: true,
    present_models: [{ filename: 'a.safetensors' }],
    missing_models: [
      { catalog_id: 'm1', filename: 'b.safetensors', approx_gb: 4.1, manual: false },
      { catalog_id: 'm2', filename: 'c.safetensors', approx_gb: 1.2, manual: false },
    ],
    missing_total_gb: 5.3,
    estimated_cu: 0.15,
  });
  assert.equal(pfMissing.ready, false);
  assert.equal(pfMissing.missingCount, 2);
  assert.equal(pfMissing.missingGb, 5.3);
  assert.deepEqual(pfMissing.downloadableIds, ['m1', 'm2']);
  assert.equal(pfMissing.badgeTone, 'warn');

  const steps = getWizardStepsState({
    status: {
      oauth: { ready: true },
      oauth_expiry_warning: null,
      cu_budget: { enabled: true },
    },
    selectedRecipe: { id: 'fast-first-image', title: '轻量快速入门图', estimated_cu_per_run: 0.15 },
    preflight: { ready: true, models_ready: true, budget_ok: true, present_models: [1, 2, 3], missing_models: [], estimated_cu: 0.15 },
    budget: { enabled: true },
  });
  assert.equal(steps.length, 4);
  assert.equal(steps.every(s => s.done), true);

  assert.equal(resolveInitialWizardStep({ status: { oauth: { ready: false } } }), 1);
  assert.equal(resolveInitialWizardStep({ status: { oauth: { ready: true } }, selectedRecipe: null }), 2);
  assert.equal(resolveInitialWizardStep({ status: { oauth: { ready: true } }, selectedRecipe: { id: 'r1' }, preflight: { models_ready: false } }), 3);
  assert.equal(resolveInitialWizardStep({ status: { oauth: { ready: true } }, selectedRecipe: { id: 'r1' }, preflight: { models_ready: true } }), 4);
  assert.equal(clampWizardStep(0), 1);
  assert.equal(clampWizardStep(9), 4);
});

test('demoApi simulates CU budget guard and QuickStart recipes/preflight/download flow', async () => {
  resetDemoState('/');

  const budget0 = await demoApi('/api/cu/budget');
  assert.equal(budget0.enabled, false);
  assert.equal(budget0.status, 'ok');

  const saved = await demoApi('/api/cu/budget', {
    method: 'PUT',
    body: JSON.stringify(RECOMMENDED_BUDGET_DEFAULTS),
  });
  assert.equal(saved.enabled, true);
  assert.equal(saved.session_limit_cu, 5.0);
  assert.equal(saved.daily_limit_cu, 15.0);

  // Exceed budget and verify POST /api/tasks and runtime starts are blocked in Demo mode
  await demoApi('/api/cu/budget', {
    method: 'PUT',
    body: JSON.stringify({ enabled: true, session_limit_cu: 0.5, daily_limit_cu: 15.0, action: 'block_new_jobs' }),
  });
  await assert.rejects(
    () => demoApi('/api/tasks', { method: 'POST', body: JSON.stringify({ prompt: 'blocked test' }) }),
    /CU 预算硬熔断/,
  );
  await assert.rejects(
    () => demoApi('/api/runtime/start', { method: 'POST', body: JSON.stringify({ gpu: 'T4' }) }),
    /CU 预算硬熔断/,
  );
  await assert.rejects(
    () => demoApi('/api/llm/runtime/start', { method: 'POST', body: JSON.stringify({ gpu: 'L4' }) }),
    /CU 预算硬熔断/,
  );
  await assert.rejects(
    () => demoApi('/api/gpu/switch', { method: 'POST', body: JSON.stringify({ target: 'llm' }) }),
    /CU 预算硬熔断/,
  );
  await assert.rejects(
    () => demoApi('/api/runtime/restart', { method: 'POST', body: JSON.stringify({}) }),
    /CU 预算硬熔断/,
  );
  await assert.rejects(
    () => demoApi('/api/llm/runtime/restart', { method: 'POST', body: JSON.stringify({}) }),
    /CU 预算硬熔断/,
  );

  // Restore generous budget
  await demoApi('/api/cu/budget', {
    method: 'PUT',
    body: JSON.stringify(RECOMMENDED_BUDGET_DEFAULTS),
  });

  const qsStatus = await demoApi('/api/quickstart/status');
  assert.equal(qsStatus.oauth.ready, true);
  assert.equal(qsStatus.cu_budget_enabled, true);

  const qsRecipes = await demoApi('/api/quickstart/recipes');
  assert.equal(qsRecipes.recipes.length, 4);
  const h3Recipe = qsRecipes.recipes.find(r => r.id === 'h3-turbo-video');
  assert.equal(h3Recipe?.default_params?.video_vae, 'minimax_h3_video_vae_int8_convrot.safetensors');
  assert.match(h3Recipe?.tagline || '', /544×960/);

  // H3 preflight with third-party dully_seamless VAE must still report official INT8 VAE as missing
  getDemoState().models.push({
    id: 'dully-vae-demo',
    name: 'Dully Seamless VAE',
    filename: 'minimax_h3_video_vae_dully_seamless_v1_int8convrot.safetensors',
    kind: 'vae',
    status: 'drive',
  });
  const pfH3 = await demoApi('/api/quickstart/preflight', {
    method: 'POST',
    body: JSON.stringify({ recipe_id: 'h3-turbo-video' }),
  });
  assert.ok(
    pfH3.missing_models.some(m => m.filename === 'minimax_h3_video_vae_int8_convrot.safetensors'),
    'H3 preflight must not treat dully_seamless VAE as satisfying official INT8 video_vae',
  );

  const pfBefore = await demoApi('/api/quickstart/preflight', {
    method: 'POST',
    body: JSON.stringify({ recipe_id: 'fast-first-image' }),
  });
  assert.equal(pfBefore.workflow_id, 'anima-base');
  assert.ok(pfBefore.missing_models.length > 0);
  assert.ok(pfBefore.batch_download_payload?.catalog_ids?.length > 0);

  // Trigger 1-click download in Demo mode -> preflight becomes ready
  await demoApi('/api/models/downloads', {
    method: 'POST',
    body: JSON.stringify(pfBefore.batch_download_payload),
  });
  const pfAfter = await demoApi('/api/quickstart/preflight', {
    method: 'POST',
    body: JSON.stringify({ recipe_id: 'fast-first-image' }),
  });
  assert.equal(pfAfter.models_ready, true);
  assert.equal(pfAfter.ready, true);
  assert.equal(pfAfter.missing_models.length, 0);
});
