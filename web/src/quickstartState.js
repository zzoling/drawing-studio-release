/**
 * Pure state helpers for CU Budget Guard and Day-0 5-Minute QuickStart Wizard.
 * Zero React/DOM dependencies so it is directly unit-testable via `node --test`.
 */

export const BUDGET_ACTIONS = [
  {
    value: 'warn_only',
    label: '仅预警提醒',
    desc: '超限时仅高亮提示，不阻断任务也不自动关机',
  },
  {
    value: 'block_new_jobs',
    label: '拦截新任务（推荐）',
    desc: '超限时拒绝新提交的生图/大模型请求，正在跑的任务安全收尾',
  },
  {
    value: 'auto_stop',
    label: '超限自动停机保护',
    desc: '拦截新任务并在当前任务收尾后由看门狗自动安全关机，防止跑飞烧干 CU',
  },
];

export const VALID_BUDGET_ACTIONS = new Set(BUDGET_ACTIONS.map(a => a.value));

export const RECOMMENDED_BUDGET_DEFAULTS = {
  enabled: true,
  session_limit_cu: 5.0,
  daily_limit_cu: 15.0,
  warn_ratio: 0.8,
  action: 'block_new_jobs',
};

export const OAUTH_EXPIRY_WARN_DAYS = 5.0;
export const OAUTH_EXPIRY_LIMIT_DAYS = 7.0;
export const MIN_LIMIT_CU = 0.001;
export const MAX_LIMIT_CU = 100000;

function toFiniteNumber(value) {
  if (value === null || value === undefined || value === '' || typeof value === 'boolean') return null;
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

export function normalizeBudgetInput(raw = {}) {
  let enabled = false;
  if (raw.enabled === undefined) {
    enabled = false;
  } else if (typeof raw.enabled === 'boolean') {
    enabled = raw.enabled;
  } else if (raw.enabled === 0 || raw.enabled === 1) {
    enabled = Boolean(raw.enabled);
  } else {
    return { ok: false, error: 'enabled 必须是布尔值' };
  }

  const parseLimit = (val, label) => {
    if (val === null || val === undefined || String(val).trim() === '') return { ok: true, value: null };
    const n = toFiniteNumber(val);
    if (n === null || n <= 0) {
      return { ok: false, error: `${label} 必须大于 0（留空表示不限）` };
    }
    if (n > MAX_LIMIT_CU) {
      return { ok: false, error: `${label} 不能超过 ${MAX_LIMIT_CU} CU` };
    }
    const rounded = Number(n.toFixed(3));
    if (rounded < MIN_LIMIT_CU) {
      return { ok: false, error: `${label} 不能小于 ${MIN_LIMIT_CU} CU（避免舍入为 0 误触发熔断）` };
    }
    return { ok: true, value: rounded };
  };

  const sessionRes = parseLimit(raw.session_limit_cu, '单次会话 CU 上限');
  if (!sessionRes.ok) return sessionRes;
  const dailyRes = parseLimit(raw.daily_limit_cu, '单日累计 CU 上限');
  if (!dailyRes.ok) return dailyRes;

  const warnRaw = raw.warn_ratio === undefined || raw.warn_ratio === '' ? 0.8 : toFiniteNumber(raw.warn_ratio);
  if (warnRaw === null || warnRaw <= 0 || warnRaw > 1) {
    return { ok: false, error: '预警阈值必须在 0 到 1 之间（如 0.8 代表 80%）' };
  }

  const action = String(raw.action || 'block_new_jobs').trim().toLowerCase();
  if (!VALID_BUDGET_ACTIONS.has(action)) {
    return { ok: false, error: `不支持的超限策略：${raw.action}` };
  }

  return {
    ok: true,
    value: {
      enabled,
      session_limit_cu: sessionRes.value,
      daily_limit_cu: dailyRes.value,
      warn_ratio: Number(warnRaw.toFixed(4)),
      action,
    },
  };
}

export function computeBudgetProgress(budget) {
  const src = budget && typeof budget === 'object' ? budget : {};
  const enabled = Boolean(src.enabled);
  const sessionUsed = Math.max(0, toFiniteNumber(src.session_used_cu) ?? 0);
  const dailyUsed = Math.max(0, toFiniteNumber(src.daily_used_cu) ?? 0);
  const sessionLimit = toFiniteNumber(src.session_limit_cu);
  const dailyLimit = toFiniteNumber(src.daily_limit_cu);
  const warnRatio = Math.min(1, Math.max(0.05, toFiniteNumber(src.warn_ratio) ?? 0.8));
  const action = VALID_BUDGET_ACTIONS.has(src.action) ? src.action : 'block_new_jobs';

  const sessionRatio = sessionLimit && sessionLimit > 0 ? sessionUsed / sessionLimit : null;
  const dailyRatio = dailyLimit && dailyLimit > 0 ? dailyUsed / dailyLimit : null;

  let status = src.status;
  let exceededReason = src.exceeded_reason || null;
  if (!enabled) {
    status = 'disabled';
    exceededReason = null;
  } else if (!['ok', 'warning', 'exceeded'].includes(status)) {
    const sExc = sessionLimit !== null && sessionUsed >= sessionLimit;
    const dExc = dailyLimit !== null && dailyUsed >= dailyLimit;
    if (sExc || dExc) {
      status = 'exceeded';
      const parts = [];
      if (sExc) parts.push(`单次会话已用 ${sessionUsed.toFixed(2)} / ${sessionLimit.toFixed(2)} CU`);
      if (dExc) parts.push(`今日累计已用 ${dailyUsed.toFixed(2)} / ${dailyLimit.toFixed(2)} CU`);
      exceededReason = parts.join('；');
    } else if ((sessionRatio !== null && sessionRatio >= warnRatio) || (dailyRatio !== null && dailyRatio >= warnRatio)) {
      status = 'warning';
    } else {
      status = 'ok';
    }
  }

  const toneMap = {
    disabled: 'muted',
    ok: 'ok',
    warning: 'warn',
    exceeded: 'danger',
  };
  const labelMap = {
    disabled: '未启用',
    ok: '预算安全',
    warning: '接近上限（预警）',
    exceeded: '已触发硬熔断',
  };
  const actionMeta = BUDGET_ACTIONS.find(a => a.value === action) || BUDGET_ACTIONS[1];

  const barTone = ratio => {
    if (!enabled || ratio === null) return 'muted';
    if (ratio >= 1) return 'danger';
    if (ratio >= warnRatio) return 'warn';
    return 'ok';
  };

  return {
    enabled,
    status,
    tone: toneMap[status] || 'muted',
    statusLabel: labelMap[status] || '未启用',
    action,
    actionLabel: actionMeta.label,
    warnRatio,
    warnPercent: Math.round(warnRatio * 100),
    sessionUsed: Number(sessionUsed.toFixed(2)),
    sessionLimit,
    sessionRatio: sessionRatio !== null ? Number(sessionRatio.toFixed(4)) : null,
    sessionPercent: sessionRatio !== null ? Math.min(100, Math.round(sessionRatio * 100)) : 0,
    sessionTone: barTone(sessionRatio),
    sessionSummary: sessionLimit !== null
      ? `${sessionUsed.toFixed(2)} / ${sessionLimit.toFixed(2)} CU`
      : `${sessionUsed.toFixed(2)} CU（不限）`,
    dailyUsed: Number(dailyUsed.toFixed(2)),
    dailyLimit,
    dailyRatio: dailyRatio !== null ? Number(dailyRatio.toFixed(4)) : null,
    dailyPercent: dailyRatio !== null ? Math.min(100, Math.round(dailyRatio * 100)) : 0,
    dailyTone: barTone(dailyRatio),
    dailySummary: dailyLimit !== null
      ? `${dailyUsed.toFixed(2)} / ${dailyLimit.toFixed(2)} CU`
      : `${dailyUsed.toFixed(2)} CU（不限）`,
    exceededReason,
    isWarning: status === 'warning',
    isExceeded: status === 'exceeded',
  };
}

export function evaluateOAuthExpiryBadge(warningOrDays, { warnDays = OAUTH_EXPIRY_WARN_DAYS, expireDays = OAUTH_EXPIRY_LIMIT_DAYS } = {}) {
  if (!warningOrDays && warningOrDays !== 0) {
    return { visible: false, level: 'ok', tone: 'ok', title: 'OAuth 授权有效', message: '', daysSinceAuth: 0, setupDocUrl: '' };
  }

  if (typeof warningOrDays === 'number') {
    const days = Math.max(0, Number(warningOrDays.toFixed(1)));
    if (days < warnDays) {
      return { visible: false, level: 'ok', tone: 'ok', title: 'OAuth 授权有效', message: '', daysSinceAuth: days, setupDocUrl: '' };
    }
    const level = days >= expireDays ? 'expired' : 'warning';
    return {
      visible: true,
      level,
      tone: level === 'expired' ? 'danger' : 'warn',
      title: level === 'expired' ? `OAuth 凭据已满 ${days} 天（可能失效）` : `OAuth 凭据已使用 ${days} 天（即将满 7 天）`,
      message: level === 'expired'
        ? '若 GCP 应用为 Testing 测试模式，Refresh Token 可能已过期，请立即续签。'
        : '接近 GCP Testing 模式 7 天过期阈值，建议提前重新授权续签或发布为 Production。',
      daysSinceAuth: days,
      setupDocUrl: '',
    };
  }

  const w = warningOrDays;
  const days = Math.max(0, toFiniteNumber(w.days_since_auth) ?? 0);
  const level = w.level === 'expired' || days >= expireDays ? 'expired' : (w.level === 'warning' || days >= warnDays ? 'warning' : 'ok');
  if (level === 'ok') {
    return { visible: false, level: 'ok', tone: 'ok', title: 'OAuth 授权有效', message: '', daysSinceAuth: days, setupDocUrl: w.setup_doc_url || '' };
  }
  return {
    visible: true,
    level,
    tone: level === 'expired' ? 'danger' : 'warn',
    title: level === 'expired'
      ? `OAuth 授权已满 ${days.toFixed(1)} 天（建议立即续签）`
      : `OAuth 授权已 ${days.toFixed(1)} 天（接近 7 天过期）`,
    message: w.message || '',
    daysSinceAuth: Number(days.toFixed(1)),
    setupDocUrl: w.setup_doc_url || '',
  };
}

export function summarizePreflight(preflight) {
  if (!preflight || typeof preflight !== 'object') {
    return {
      ready: false,
      modelsReady: false,
      budgetOk: true,
      presentCount: 0,
      missingCount: 0,
      totalCount: 0,
      missingGb: 0,
      downloadableIds: [],
      manualCount: 0,
      estimatedCu: 0,
      badgeTone: 'muted',
      summaryText: '尚未执行任务前体检',
    };
  }

  const present = Array.isArray(preflight.present_models) ? preflight.present_models : [];
  const missing = Array.isArray(preflight.missing_models) ? preflight.missing_models : [];
  const downloadableIds = missing
    .filter(m => m && m.catalog_id && !m.manual)
    .map(m => m.catalog_id);
  const manualCount = missing.filter(m => m && m.manual).length;
  const missingGb = Number((toFiniteNumber(preflight.missing_total_gb) ?? missing.reduce((acc, m) => acc + (toFiniteNumber(m?.approx_gb) ?? 0), 0)).toFixed(2));
  const estimatedCu = Number((toFiniteNumber(preflight.estimated_cu) ?? 0).toFixed(2));
  const modelsReady = preflight.models_ready !== undefined ? Boolean(preflight.models_ready) : missing.length === 0;
  const budgetOk = preflight.budget_ok !== undefined ? Boolean(preflight.budget_ok) : true;
  const ready = Boolean(preflight.ready ?? (modelsReady && budgetOk));

  let badgeTone = 'ok';
  let summaryText = `依赖已全部就绪（${present.length}/${present.length}），预计本次消耗约 ${estimatedCu.toFixed(2)} CU`;
  if (!modelsReady && !budgetOk) {
    badgeTone = 'danger';
    summaryText = `缺少 ${missing.length} 个模型（约 ${missingGb} GB）且当前 CU 预算不足`;
  } else if (!modelsReady) {
    badgeTone = 'warn';
    summaryText = `缺少 ${missing.length} 个模型（预计需下载 ${missingGb} GB），支持一键入队补齐`;
  } else if (!budgetOk) {
    badgeTone = 'danger';
    summaryText = preflight.budget_warning || `模型已就绪，但当前 CU 预算余量不足（预计 ${estimatedCu.toFixed(2)} CU）`;
  } else if (preflight.budget_warning) {
    badgeTone = 'warn';
    summaryText = preflight.budget_warning;
  }

  return {
    ready,
    modelsReady,
    budgetOk,
    presentCount: present.length,
    missingCount: missing.length,
    totalCount: present.length + missing.length,
    missingGb,
    downloadableIds,
    manualCount,
    estimatedCu,
    badgeTone,
    summaryText,
  };
}

export function clampWizardStep(step) {
  const n = Math.round(Number(step) || 1);
  return Math.max(1, Math.min(4, n));
}

export function getWizardStepsState({ status, selectedRecipe, preflight, budget } = {}) {
  const oauthReady = Boolean(status?.oauth?.ready);
  const expiry = evaluateOAuthExpiryBadge(status?.oauth_expiry_warning);
  const authDone = oauthReady && expiry.level !== 'expired';
  const recipeDone = Boolean(selectedRecipe?.id);
  const pfSummary = summarizePreflight(preflight);
  const modelsDone = Boolean(preflight && pfSummary.modelsReady);
  const budgetEnabled = Boolean((budget ?? status?.cu_budget)?.enabled);
  const launchReady = Boolean(recipeDone && modelsDone && pfSummary.budgetOk);

  return [
    {
      step: 1,
      id: 'auth',
      title: '授权与过期体检',
      done: authDone,
      warning: expiry.visible,
      summary: !oauthReady
        ? '需绑定 Colab 与 Drive'
        : expiry.visible
          ? expiry.title
          : 'Colab & Drive 已就绪',
    },
    {
      step: 2,
      id: 'recipe',
      title: '选场景看 CU 预估',
      done: recipeDone,
      warning: false,
      summary: recipeDone
        ? `${selectedRecipe.title} · ~${Number(selectedRecipe.estimated_cu_per_run || 0).toFixed(2)} CU`
        : '挑选 1 个入门配方',
    },
    {
      step: 3,
      id: 'models',
      title: '模型依赖一键补齐',
      done: modelsDone,
      warning: Boolean(preflight && !modelsDone),
      summary: !preflight
        ? '选择配方后自动体检'
        : modelsDone
          ? `已就绪 (${pfSummary.presentCount}/${pfSummary.totalCount})`
          : `缺 ${pfSummary.missingCount} 个 · ${pfSummary.missingGb} GB`,
    },
    {
      step: 4,
      id: 'launch',
      title: '开启预算直达首图',
      done: launchReady && budgetEnabled,
      warning: Boolean(preflight && !pfSummary.budgetOk),
      summary: !pfSummary.budgetOk
        ? '预算超限需调整'
        : budgetEnabled
          ? '预算熔断已开启'
          : '建议开启 5/15 CU 保护',
    },
  ];
}

export function shouldShowOAuthExpiryBanner(expiryBadge, dismissedLevel = '') {
  if (!expiryBadge?.visible) return false;
  if (expiryBadge.level === 'expired') return true;
  return dismissedLevel !== expiryBadge.level;
}

export function resolveInitialWizardStep({ status, selectedRecipe, preflight } = {}) {
  const oauthReady = Boolean(status?.oauth?.ready);
  const expiry = evaluateOAuthExpiryBadge(status?.oauth_expiry_warning);
  if (!oauthReady || expiry.level === 'expired') return 1;
  if (!selectedRecipe?.id) return 2;
  if (preflight && !preflight.models_ready) return 3;
  return 4;
}
