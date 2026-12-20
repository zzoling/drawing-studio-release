import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Sparkles, ShieldCheck, AlertTriangle, CheckCircle2, Circle, Download,
  Rocket, RefreshCw, ExternalLink, ChevronRight, X, Cpu, Layers, Clock, Coins,
} from 'lucide-react';
import {
  getQuickStartStatus,
  getQuickStartRecipes,
  runQuickStartPreflight,
  updateCuBudget,
  post,
  patch,
} from '../api';
import { Button, ErrorBox, Modal } from '../ui';
import {
  RECOMMENDED_BUDGET_DEFAULTS,
  computeBudgetProgress,
  evaluateOAuthExpiryBadge,
  shouldShowOAuthExpiryBanner,
  summarizePreflight,
  getWizardStepsState,
  resolveInitialWizardStep,
  clampWizardStep,
} from '../quickstartState';

const DISMISS_KEY = 'studio-quickstart-dismissed';
const EXPIRY_DISMISS_LEVEL_KEY = 'studio-oauth-expiry-dismissed-level';

const CATEGORY_LABELS = {
  image: '生图',
  video: '短视频',
  llm: '大模型',
};

function readFlag(key) {
  try {
    return localStorage.getItem(key) === '1';
  } catch {
    return false;
  }
}

function readStoredString(key) {
  try {
    return localStorage.getItem(key) || '';
  } catch {
    return '';
  }
}

export default function QuickStartWizard({
  models = [],
  runtime,
  openSettings,
  navigate,
  refresh,
  setNotice,
  onApplyRecipe,
}) {
  const [status, setStatus] = useState(null);
  const [recipes, setRecipes] = useState([]);
  const [selectedId, setSelectedId] = useState('');
  const [preflight, setPreflight] = useState(null);
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState(1);
  const [dismissed, setDismissed] = useState(() => readFlag(DISMISS_KEY));
  const [dismissedExpiryLevel, setDismissedExpiryLevel] = useState(() => readStoredString(EXPIRY_DISMISS_LEVEL_KEY));
  const [loading, setLoading] = useState(false);
  const [preflightLoading, setPreflightLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [savingBudget, setSavingBudget] = useState(false);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState('');

  const preflightReqId = useRef(0);
  const stepTouchedRef = useRef(false);
  const statusRef = useRef(status);
  statusRef.current = status;
  const recipesRef = useRef(recipes);
  recipesRef.current = recipes;

  const goStep = next => {
    stepTouchedRef.current = true;
    setStep(prev => clampWizardStep(typeof next === 'function' ? next(prev) : next));
  };

  const loadWizardData = useCallback(async () => {
    setLoading(true);
    try {
      const [st, recRes] = await Promise.all([
        getQuickStartStatus(),
        getQuickStartRecipes(),
      ]);
      const recList = Array.isArray(recRes?.recipes) ? recRes.recipes : [];
      setStatus(st);
      setRecipes(recList);
      setSelectedId(old => old || recList[0]?.id || '');
      setError('');
    } catch (e) {
      setError(e.message || '加载首图向导失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadWizardData();
    const onRefresh = () => loadWizardData();
    window.addEventListener('studio:refresh', onRefresh);
    return () => window.removeEventListener('studio:refresh', onRefresh);
  }, [loadWizardData]);

  const checkPreflight = useCallback(async recipeId => {
    if (!recipeId) return null;
    const reqId = ++preflightReqId.current;
    setPreflightLoading(true);
    setError('');
    try {
      const res = await runQuickStartPreflight({ recipe_id: recipeId });
      if (reqId !== preflightReqId.current) return null;
      setPreflight(res);
      return res;
    } catch (e) {
      if (reqId !== preflightReqId.current) return null;
      setError(e.message || '执行任务前体检失败');
      return null;
    } finally {
      if (reqId === preflightReqId.current) {
        setPreflightLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!open || !selectedId) return;
    let active = true;
    checkPreflight(selectedId).then(nextPf => {
      if (!active || !nextPf || stepTouchedRef.current) return;
      const curRecipes = recipesRef.current;
      const rec = curRecipes.find(r => r.id === selectedId) || curRecipes[0] || null;
      setStep(resolveInitialWizardStep({
        status: statusRef.current,
        selectedRecipe: rec,
        preflight: nextPf,
      }));
    });
    return () => { active = false; };
  }, [open, selectedId, models.length, checkPreflight]);

  const selectedRecipe = recipes.find(r => r.id === selectedId) || recipes[0] || null;
  const expiryBadge = evaluateOAuthExpiryBadge(status?.oauth_expiry_warning);
  const showExpiryBanner = shouldShowOAuthExpiryBanner(expiryBadge, dismissedExpiryLevel);
  const pfSummary = summarizePreflight(preflight);
  const budgetVm = computeBudgetProgress(preflight?.budget || status?.cu_budget);
  const stepsState = getWizardStepsState({
    status,
    selectedRecipe,
    preflight,
    budget: preflight?.budget || status?.cu_budget,
  });

  const openModal = () => {
    stepTouchedRef.current = false;
    setError('');
    const targetId = selectedId || recipes[0]?.id || '';
    if (!selectedId && targetId) setSelectedId(targetId);
    const initialRecipe = recipes.find(r => r.id === targetId) || recipes[0] || null;
    setStep(resolveInitialWizardStep({ status, selectedRecipe: initialRecipe, preflight }));
    setOpen(true);
  };

  const dismissBanner = () => {
    setDismissed(true);
    try { localStorage.setItem(DISMISS_KEY, '1'); } catch {}
  };

  const dismissExpiryBanner = () => {
    if (expiryBadge.level !== 'warning') return;
    setDismissedExpiryLevel('warning');
    try { localStorage.setItem(EXPIRY_DISMISS_LEVEL_KEY, 'warning'); } catch {}
  };

  const handleDownloadMissing = async () => {
    if (!preflight?.batch_download_payload) return;
    setDownloading(true);
    setError('');
    try {
      const res = await post('/api/models/downloads', preflight.batch_download_payload);
      const count = Array.isArray(res?.jobs) ? res.jobs.length : 0;
      await refresh?.(['model_downloads', 'models']);
      await checkPreflight(selectedRecipe?.id);
      await loadWizardData();
      setNotice?.(count > 0 ? `已加入下载队列 ${count} 个缺失模型，正在同步至 Drive` : '缺失模型已处理');
    } catch (e) {
      setError(e.message || '加入下载队列失败');
    } finally {
      setDownloading(false);
    }
  };

  const handleEnableSafeBudget = async () => {
    setSavingBudget(true);
    setError('');
    try {
      const next = await updateCuBudget(status?.recommended_budget || RECOMMENDED_BUDGET_DEFAULTS);
      setStatus(old => (old ? { ...old, cu_budget: next, cu_budget_enabled: Boolean(next.enabled) } : old));
      await checkPreflight(selectedRecipe?.id);
      await refresh?.(['cu_summary']);
      setNotice?.('已开启推荐 CU 安全预算（单次 5.0 CU / 单日 15.0 CU · 超限拦截新任务）');
    } catch (e) {
      setError(e.message || '开启预算保护失败');
    } finally {
      setSavingBudget(false);
    }
  };

  const handleApplyAndLaunch = async () => {
    if (!selectedRecipe) return;
    setApplying(true);
    setError('');
    try {
      if (selectedRecipe.category === 'llm') {
        const cfgPatch = preflight?.recommended_params || selectedRecipe.default_params || {};
        await patch('/api/llm/config', cfgPatch);
        await refresh?.(['llm_runtime']);
        setOpen(false);
        navigate?.('llm');
        setNotice?.(`已应用「${selectedRecipe.title}」预设，可在大模型页一键启动 ${selectedRecipe.recommended_gpu}`);
      } else {
        await onApplyRecipe?.(preflight || {
          recipe_id: selectedRecipe.id,
          workflow_id: selectedRecipe.workflow_id,
          title: selectedRecipe.title,
          recommended_gpu: selectedRecipe.recommended_gpu,
          recommended_params: selectedRecipe.default_params,
        });
        setOpen(false);
        dismissBanner();
        const gpuTip = runtime?.state === 'ready'
          ? 'GPU 已就绪，可直接点击「开始生成」！'
          : `建议前往「机器」页启动 ${selectedRecipe.recommended_gpu} 后立即出图。`;
        setNotice?.(`已预填「${selectedRecipe.title}」参数。${gpuTip}`);
      }
    } catch (e) {
      setError(e.message || '应用配方失败');
    } finally {
      setApplying(false);
    }
  };

  const showExpandedBanner = Boolean(status && (status.should_expand_default && !dismissed));

  return (
    <>
      {showExpiryBanner && (
        <div
          className={`quickstart-expiry-alert tone-${expiryBadge.tone}`}
          role="alert"
        >
          <div className="row" style={{ gap: '8px', alignItems: 'flex-start', minWidth: 0 }}>
            <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: '2px' }} />
            <div className="stack" style={{ gap: '2px', minWidth: 0 }}>
              <strong>{expiryBadge.title}</strong>
              <small>{expiryBadge.message}</small>
            </div>
          </div>
          <div className="row wrap" style={{ gap: '6px', flexShrink: 0 }}>
            {openSettings && (
              <Button primary className="mini-btn" onClick={openSettings}>
                前往续签
              </Button>
            )}
            {expiryBadge.setupDocUrl && (
              <a
                className="button mini-btn"
                href={expiryBadge.setupDocUrl}
                target="_blank"
                rel="noreferrer"
              >
                查看指南
                <ExternalLink size={12} />
              </a>
            )}
            {expiryBadge.level === 'warning' && (
              <Button
                className="mini-btn"
                onClick={dismissExpiryBanner}
                aria-label="忽略 OAuth 7 天预警提醒（升级为已过期后会重新提醒）"
                title="若你的 GCP OAuth 应用已发布为 Production 可暂时忽略；若仍未续签且满 7 天将重新提示"
              >
                <X size={12} />
                已发布/忽略
              </Button>
            )}
          </div>
        </div>
      )}

      {showExpandedBanner ? (
        <section className="quickstart-banner" aria-label="5 分钟首图向导">
          <div className="row between wrap" style={{ gap: '10px', alignItems: 'center' }}>
            <div className="row" style={{ gap: '10px', minWidth: 0 }}>
              <span className="quickstart-icon-badge"><Sparkles size={16} /></span>
              <div className="stack" style={{ gap: '2px', minWidth: 0 }}>
                <strong>5 分钟首图向导 · 新手零踩坑起步</strong>
                <small className="muted">
                  选 1 个精选配方 → 自动体检缺失模型并一键补齐 → 开启 CU 预算硬熔断保护，避免烧干额度。
                </small>
              </div>
            </div>
            <div className="row wrap" style={{ gap: '6px', flexShrink: 0 }}>
              <Button primary className="mini-btn" onClick={openModal}>
                <Rocket size={13} />
                打开向导
              </Button>
              <Button className="mini-btn" onClick={dismissBanner} aria-label="收起首图向导提示">
                <X size={13} />
                收起
              </Button>
            </div>
          </div>
        </section>
      ) : (
        <div className="quickstart-compact-bar">
          <button type="button" className="quickstart-pill-btn" onClick={openModal}>
            <Sparkles size={14} />
            <span>5 分钟首图向导</span>
            {status && !status.cu_budget_enabled && (
              <span className="pill tone-warn">建议开启预算保护</span>
            )}
            <ChevronRight size={14} className="muted" />
          </button>
        </div>
      )}

      {open && (
        <Modal
          title="5 分钟首图向导"
          onClose={() => setOpen(false)}
          className="quickstart-modal"
        >
          <div className="stack quickstart-body">
            <div className="quickstart-stepper" role="tablist" aria-label="向导步骤">
              {stepsState.map(item => (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={step === item.step}
                  className={`quickstart-step-tab${step === item.step ? ' active' : ''}${item.done ? ' done' : ''}${item.warning ? ' warn' : ''}`}
                  onClick={() => goStep(item.step)}
                >
                  <span className="quickstart-step-num">
                    {item.done ? <CheckCircle2 size={14} /> : item.step}
                  </span>
                  <span className="stack" style={{ gap: '1px', textAlign: 'left', minWidth: 0 }}>
                    <strong className="truncate">{item.title}</strong>
                    <small className="muted truncate">{item.summary}</small>
                  </span>
                </button>
              ))}
            </div>

            <ErrorBox error={error} retry={loadWizardData} />

            {/* Step 1: OAuth & 7-day expiry check */}
            {step === 1 && (
              <div className="stack">
                <div className="row between wrap">
                  <div>
                    <h3>① Google 授权与 7 天过期体检</h3>
                    <small className="muted">确保 Colab 算力账号与 Google Drive 模型库均已连通，提前排查 GCP Testing 7 天失效风险。</small>
                  </div>
                  <Button className="mini-btn" disabled={loading} onClick={loadWizardData}>
                    <RefreshCw size={13} />
                    重新检测
                  </Button>
                </div>

                <div className="quickstart-check-grid">
                  <div className="quickstart-check-card">
                    <div className="row between">
                      <strong>Google Colab 算力</strong>
                      <span className={`pill ${status?.oauth?.colab_ready ? 'tone-ok' : 'tone-warn'}`}>
                        {status?.oauth?.colab_ready ? `已绑定 ${status.oauth.colab_account_count} 个账号` : '未绑定'}
                      </span>
                    </div>
                    <small className="muted">
                      {status?.oauth?.colab_email || '用于申请 T4 / L4 / A100 / G4 GPU 实例'}
                    </small>
                  </div>
                  <div className="quickstart-check-card">
                    <div className="row between">
                      <strong>Google Drive 模型库</strong>
                      <span className={`pill ${status?.oauth?.drive_ready ? 'tone-ok' : 'tone-warn'}`}>
                        {status?.oauth?.drive_ready ? '已连接' : '未绑定'}
                      </span>
                    </div>
                    <small className="muted">
                      {status?.oauth?.drive_email || '用于持久化存储模型权重与出图归档'}
                    </small>
                  </div>
                </div>

                {expiryBadge.visible ? (
                  <div className={`quickstart-expiry-alert tone-${expiryBadge.tone}`} role="status">
                    <div className="stack" style={{ gap: '4px' }}>
                      <strong>{expiryBadge.title}</strong>
                      <small>{expiryBadge.message}</small>
                    </div>
                  </div>
                ) : (
                  <div className="quickstart-ok-box">
                    <CheckCircle2 size={15} />
                    <span>当前未检测到 OAuth 7 天过期风险（距上次授权 &lt; 5 天，或尚未绑定凭据）。</span>
                  </div>
                )}

                <div className="row wrap" style={{ gap: '8px' }}>
                  {openSettings && (
                    <Button onClick={() => { setOpen(false); openSettings(); }}>
                      前往「设置 → 账号授权」配置 / 续签
                    </Button>
                  )}
                </div>
              </div>
            )}

            {/* Step 2: Curated recipes & CU estimate */}
            {step === 2 && (
              <div className="stack">
                <div>
                  <h3>② 选择新手场景配方，先看预估花费再动手</h3>
                  <small className="muted">从 39 个工作流中精选 4 个高成功率起步配方，已标注推荐 GPU、预计耗时与单次 CU 成本。</small>
                </div>

                <div className="quickstart-recipe-grid">
                  {recipes.map(recipe => {
                    const active = recipe.id === selectedRecipe?.id;
                    return (
                      <button
                        key={recipe.id}
                        type="button"
                        className={`quickstart-recipe-card${active ? ' selected' : ''}`}
                        onClick={() => setSelectedId(recipe.id)}
                      >
                        <div className="row between wrap" style={{ gap: '6px' }}>
                          <span className="pill tone-info">{CATEGORY_LABELS[recipe.category] || recipe.category}</span>
                          <span className="pill tone-muted">推荐 {recipe.recommended_gpu}</span>
                        </div>
                        <strong className="quickstart-recipe-title">{recipe.title}</strong>
                        <small className="muted">{recipe.tagline}</small>
                        <div className="quickstart-recipe-meta">
                          <span><Clock size={12} /> ~{recipe.estimated_minutes} 分钟</span>
                          <span><Coins size={12} /> ~{Number(recipe.estimated_cu_per_run).toFixed(2)} CU/次</span>
                          <span><Layers size={12} /> {recipe.total_model_gb} GB</span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Step 3: Model dependency preflight & 1-click download */}
            {step === 3 && (
              <div className="stack">
                <div className="row between wrap">
                  <div>
                    <h3>③ 模型依赖体检 · {selectedRecipe?.title || '未选配方'}</h3>
                    <small className="muted">实时比对本地/Drive 模型库，缺什么、多大体积一目了然，支持一键入队流式下载。</small>
                  </div>
                  <Button
                    className="mini-btn"
                    disabled={preflightLoading || !selectedRecipe}
                    onClick={() => checkPreflight(selectedRecipe?.id)}
                  >
                    <RefreshCw size={13} />
                    {preflightLoading ? '体检中…' : '刷新体检'}
                  </Button>
                </div>

                <div className={`quickstart-preflight-summary tone-${pfSummary.badgeTone}`}>
                  <strong>{pfSummary.summaryText}</strong>
                </div>

                <div className="quickstart-model-list">
                  {(preflight?.present_models || []).map(item => (
                    <div key={`p-${item.filename}`} className="quickstart-model-row">
                      <CheckCircle2 size={15} className="qs-icon-ok" />
                      <div className="grow" style={{ minWidth: 0 }}>
                        <strong className="truncate" style={{ display: 'block' }}>{item.name}</strong>
                        <small className="muted truncate" style={{ display: 'block' }}>
                          {item.kind} / {item.filename}
                        </small>
                      </div>
                      <span className="pill tone-ok">{item.status === 'ready' ? 'GPU 就绪' : '已在 Drive'}</span>
                    </div>
                  ))}
                  {(preflight?.missing_models || []).map(item => (
                    <div key={`m-${item.filename}`} className="quickstart-model-row missing">
                      <Circle size={15} className="qs-icon-warn" />
                      <div className="grow" style={{ minWidth: 0 }}>
                        <strong className="truncate" style={{ display: 'block' }}>{item.name}</strong>
                        <small className="muted truncate" style={{ display: 'block' }}>
                          {item.kind} / {item.filename}
                        </small>
                        {item.notes && (
                          <small className="muted" style={{ display: 'block' }}>{item.notes}</small>
                        )}
                      </div>
                      <span className="pill tone-warn">
                        缺失 · {item.approx_gb > 0 ? `${item.approx_gb} GB` : '需手动'}
                      </span>
                    </div>
                  ))}
                </div>

                <div className="row wrap" style={{ gap: '8px' }}>
                  {preflight?.batch_download_payload && (
                    <Button primary disabled={downloading} onClick={handleDownloadMissing}>
                      <Download size={14} />
                      {downloading
                        ? '正在加入下载队列…'
                        : `一键补齐缺失模型（${pfSummary.downloadableIds.length} 项 · ${pfSummary.missingGb} GB）`}
                    </Button>
                  )}
                  <Button onClick={() => { setOpen(false); navigate?.('models'); }}>
                    前往模型库查看进度
                  </Button>
                </div>
              </div>
            )}

            {/* Step 4: Safe CU Budget Guard & Launch */}
            {step === 4 && (
              <div className="stack">
                <div>
                  <h3>④ 开启 CU 预算硬熔断，受保护地跑出首图</h3>
                  <small className="muted">开启后当单次或今日 CU 消耗触达上限会自动拦截新任务（也可在机器页设为自动停机），告别忘关机烧干额度。</small>
                </div>

                <div className="quickstart-budget-box">
                  <div className="row between wrap" style={{ gap: '8px' }}>
                    <div className="row" style={{ gap: '8px' }}>
                      <ShieldCheck size={17} />
                      <strong>CU 预算硬熔断</strong>
                      <span className={`pill tone-${budgetVm.tone}`}>{budgetVm.statusLabel}</span>
                    </div>
                    {!budgetVm.enabled ? (
                      <Button primary className="mini-btn" disabled={savingBudget} onClick={handleEnableSafeBudget}>
                        {savingBudget ? '正在开启…' : '一键开启推荐保护（5 / 15 CU）'}
                      </Button>
                    ) : (
                      <Button className="mini-btn" onClick={() => { setOpen(false); navigate?.('machine'); }}>
                        前往机器页微调
                      </Button>
                    )}
                  </div>
                  <div className="quickstart-budget-metrics">
                    <span>单次会话：{budgetVm.sessionSummary}</span>
                    <span>今日累计：{budgetVm.dailySummary}</span>
                    <span>策略：{budgetVm.actionLabel}</span>
                  </div>
                  {preflight?.budget_warning && (
                    <small className={preflight.budget_ok ? 'qs-text-warn' : 'qs-text-danger'}>
                      {preflight.budget_warning}
                    </small>
                  )}
                </div>

                {selectedRecipe && (
                  <div className="quickstart-launch-preview">
                    <div className="row between wrap" style={{ gap: '6px' }}>
                      <strong>准备应用配方：{selectedRecipe.title}</strong>
                      <span className="pill tone-info">
                        <Cpu size={12} style={{ marginRight: '3px', verticalAlign: '-2px' }} />
                        推荐 {selectedRecipe.recommended_gpu} · ~{Number(selectedRecipe.estimated_cu_per_run).toFixed(2)} CU
                      </span>
                    </div>
                    <small className="muted">
                      {selectedRecipe.category === 'llm'
                        ? `将自动切换大模型预设为 ${selectedRecipe.llm_preset_id} 并跳转至「大模型」页。`
                        : `将自动选中工作流「${selectedRecipe.workflow_id}」并预填推荐提示词、分辨率与采样参数。`}
                    </small>
                    {selectedRecipe.category !== 'llm' && runtime?.state !== 'ready' && (
                      <div className="row between wrap" style={{ gap: '8px', marginTop: '6px' }}>
                        <small className="muted">当前绘图 GPU 尚未开机，预填后可前往机器页启动 {selectedRecipe.recommended_gpu}。</small>
                        <Button className="mini-btn" onClick={() => { setOpen(false); navigate?.('machine'); }}>
                          去机器页开机
                        </Button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="modal-footer">
            <Button
              disabled={step <= 1}
              onClick={() => goStep(s => s - 1)}
            >
              上一步
            </Button>
            <div className="row wrap" style={{ gap: '8px' }}>
              {step < 4 ? (
                <Button
                  primary
                  onClick={() => goStep(s => s + 1)}
                >
                  下一步
                  <ChevronRight size={15} />
                </Button>
              ) : (
                <Button
                  primary
                  disabled={!selectedRecipe || applying}
                  onClick={handleApplyAndLaunch}
                >
                  <Rocket size={15} />
                  {applying
                    ? '正在应用…'
                    : selectedRecipe?.category === 'llm'
                      ? '应用预设并前往大模型页'
                      : '预填参数直达生成'}
                </Button>
              )}
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
