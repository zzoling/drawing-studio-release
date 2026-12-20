import React, { useState, useEffect, useCallback } from 'react';
import { Cpu, Power, ArrowUpRight, RefreshCw, Check, Terminal, RotateCcw, Coins, ArrowRightLeft, ShieldCheck, AlertTriangle } from 'lucide-react';
import { api, list, post, enc, switchGpuWorkload, getCuBudget, updateCuBudget } from '../api';
import { Button, ErrorBox, Field, Section, Status, Fold, TaskStatus, TaskProgress, isTaskActive } from '../ui';
import {
  getMachineViewState,
  getMachineSwitchState,
  HIGH_RAM_FIXED_GPUS,
  isHighRamToggleableGpu,
  effectiveGpuVramGb,
} from '../machineState';
import {
  BUDGET_ACTIONS,
  RECOMMENDED_BUDGET_DEFAULTS,
  normalizeBudgetInput,
  computeBudgetProgress,
} from '../quickstartState';
import { taskTitle, taskTypeBadge, taskCostDisplay, formatCu } from '../taskData';

const GPU_HINTS = {
  G4: '96 GB 显存 · 177 GB 内存 · 视频与精修首推',
  H100: '80 GB 显存 · 230 GB 内存 · 旗舰算力',
  A100_80GB: '80 GB 显存 · 167 GB 内存 · 超大容量',
  A100: '40 GB 显存（高内存升至 80 GB） · 均衡高速',
  L4: '24 GB 显存 · 53 GB 内存 · 轻量高性价比',
  V100: '16 GB 显存 · 经典高速',
  T4: '16 GB 显存 · 13 / 51 GB 内存 · 入门测试',
};

const DEFAULT_FALLBACK_ORDER = ['G4', 'H100', 'A100', 'L4', 'T4'];

export default function Machine({
  runtime,
  runtimeError,
  runtimeAction,
  llmRuntime,
  llmError,
  settings,
  tasks = [],
  models = [],
  workflows = [],
  refresh,
  setNotice,
  navigate,
  openSettings,
}) {
  const [gpus, setGpus] = useState([]);
  const [gpuInfo, setGpuInfo] = useState(null);
  const [gpu, setGpu] = useState('');
  const [mode, setMode] = useState(settings.mode || 'temporary');
  const [colabAccount, setColabAccount] = useState(runtime?.colab_account || settings?.active_colab_account || 'default');
  const [highRam, setHighRam] = useState(() => Boolean(runtime?.high_ram ?? settings?.high_ram));
  const [switchingAccount, setSwitchingAccount] = useState(false);
  const [gpuStrategy, setGpuStrategy] = useState('single');
  const [fallbackGpus, setFallbackGpus] = useState(['G4', 'H100', 'A100', 'L4']);
  const [minVramGb, setMinVramGb] = useState(0);
  const [autoRetry, setAutoRetry] = useState(false);
  const [maxRetries, setMaxRetries] = useState(20);
  const [retryInterval, setRetryInterval] = useState(30);
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const [error, setError] = useState('');
  const [gpuError, setGpuError] = useState('');
  const [busy, setBusy] = useState('');
  const [logs, setLogs] = useState(null);
  const [budget, setBudget] = useState(null);
  const [budgetForm, setBudgetForm] = useState({
    enabled: false,
    session_limit_cu: '5',
    daily_limit_cu: '15',
    warn_percent: '80',
    action: 'block_new_jobs',
  });
  const [budgetError, setBudgetError] = useState('');
  const [budgetSaving, setBudgetSaving] = useState(false);

  const syncBudgetForm = useCallback(data => {
    if (!data || typeof data !== 'object') return;
    setBudget(data);
    setBudgetForm({
      enabled: Boolean(data.enabled),
      session_limit_cu: data.session_limit_cu != null ? String(data.session_limit_cu) : '',
      daily_limit_cu: data.daily_limit_cu != null ? String(data.daily_limit_cu) : '',
      warn_percent: String(Math.round((Number(data.warn_ratio ?? 0.8)) * 100)),
      action: data.action || 'block_new_jobs',
    });
  }, []);

  const loadBudget = useCallback(async () => {
    try {
      const data = await getCuBudget();
      syncBudgetForm(data);
      setBudgetError('');
    } catch (e) {
      setBudgetError(e.message || '加载 CU 预算状态失败');
    }
  }, [syncBudgetForm]);

  const saveBudget = async e => {
    e?.preventDefault?.();
    const warnNum = Number(budgetForm.warn_percent);
    const parsed = normalizeBudgetInput({
      enabled: budgetForm.enabled,
      session_limit_cu: budgetForm.session_limit_cu,
      daily_limit_cu: budgetForm.daily_limit_cu,
      warn_ratio: Number.isFinite(warnNum) ? warnNum / 100 : 0.8,
      action: budgetForm.action,
    });
    if (!parsed.ok) {
      setBudgetError(parsed.error);
      return;
    }
    setBudgetSaving(true);
    setBudgetError('');
    try {
      const saved = await updateCuBudget(parsed.value);
      syncBudgetForm(saved);
      await refresh?.(['cu_summary']);
      setNotice?.(saved.enabled ? 'CU 预算硬熔断配置已保存并生效' : 'CU 预算硬熔断已关闭并保存');
    } catch (err) {
      setBudgetError(err.message || '保存 CU 预算失败');
    } finally {
      setBudgetSaving(false);
    }
  };

  const colabAccounts = Array.isArray(settings?.colab_accounts) && settings.colab_accounts.length
    ? settings.colab_accounts
    : [
        { id: 'default', label: '主账号 (default)', configured: !!settings?.colab_configured, account_email: settings?.colab_account_email || '' },
      ];

  const loadGpus = async (accountId = null) => {
    try {
      const targetAcc = accountId || colabAccount || settings?.active_colab_account || '';
      const q = targetAcc ? `?account_id=${enc(targetAcc)}` : '';
      const response = await api('/api/runtime/gpus' + q);
      const result = Array.isArray(response) ? response : list(response.gpus);
      setGpus(result);
      if (!Array.isArray(response) && response) setGpuInfo(response);
      setGpu(
        old =>
          old ||
          runtime?.gpu ||
          (result.some(x => (typeof x === 'string' ? x : x.id || x.name) === 'G4')
            ? 'G4'
            : typeof result[0] === 'string'
              ? result[0]
              : result[0]?.id || result[0]?.name) ||
          '',
      );
      setGpuError('');
    } catch (e) {
      setGpuError(e.message);
    }
  };

  useEffect(() => {
    loadGpus();
    loadBudget();
    const listener = () => {
      loadGpus();
      loadBudget();
    };
    const onBudgetEvent = e => {
      if (e?.detail) syncBudgetForm(e.detail);
    };
    window.addEventListener('studio:refresh', listener);
    window.addEventListener('studio:cu-budget', onBudgetEvent);
    return () => {
      window.removeEventListener('studio:refresh', listener);
      window.removeEventListener('studio:cu-budget', onBudgetEvent);
    };
  }, [loadBudget, syncBudgetForm]);

  useEffect(() => {
    if (settings.mode) setMode(settings.mode);
  }, [settings.mode]);

  useEffect(() => {
    const nextAcc = runtime?.colab_account || settings?.active_colab_account;
    if (nextAcc) setColabAccount(nextAcc);
  }, [runtime?.colab_account, settings?.active_colab_account]);

  const selectColabAccount = async nextAcc => {
    setColabAccount(nextAcc);
    setError('');
    setSwitchingAccount(true);
    try {
      await post('/api/oauth/colab/active', { account_id: nextAcc });
      await refresh(['settings', 'runtime']);
      await loadGpus(nextAcc);
    } catch (e) {
      setError(e.message);
    } finally {
      setSwitchingAccount(false);
    }
  };

  const action = async (name, body) => {
    setBusy(name);
    setError('');
    runtimeAction();
    try {
      await post('/api/runtime/' + name, body);
      await refresh(['runtime']);
      loadGpus();
    } catch (e) {
      setError(e.message);
      await refresh(['runtime']);
    } finally {
      setBusy('');
    }
  };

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
  } = getMachineViewState(runtime, runtimeError);

  useEffect(() => {
    if (!active && settings?.high_ram !== undefined) {
      setHighRam(Boolean(settings.high_ram));
    }
  }, [settings?.high_ram, active]);

  const selectedGpuUpper = String(gpu || '').toUpperCase();
  const highRamSupported = gpuStrategy === 'fallback'
    ? [gpu, ...fallbackGpus].filter(Boolean).some(id => isHighRamToggleableGpu(id))
    : isHighRamToggleableGpu(selectedGpuUpper);
  const fixedHighRamHint = {
    G4: 'G4 机型已固定配备高内存规格（约 177 GB 内存 / 96 GB 显存），无需额外开关。',
    L4: 'L4 机型已固定配备高内存规格（约 53 GB 内存 / 22.5 GB 显存），无需额外开关。',
    H100: 'H100 机型已固定配备高内存规格（约 230 GB 内存 / 80 GB 显存），无需额外开关。',
  };
  const highRamHint = !highRamSupported
    ? (gpuStrategy === 'fallback'
        ? '当前候选序列中的机型均已固定配备高内存规格，无需额外开关。'
        : (fixedHighRamHint[selectedGpuUpper] || `${selectedGpuUpper} 机型已固定配备高内存规格，无需额外开关。`))
    : (gpuStrategy === 'single' && selectedGpuUpper === 'A100'
        ? 'A100 开启高内存后升级为 80 GB 显存 + 167 GB 系统内存（约 13.1 CU/h）；标准模式为 40 GB 显存 + 83.5 GB 内存（约 9.6 CU/h）。'
        : gpuStrategy === 'single' && selectedGpuUpper === 'T4'
          ? 'T4 开启高内存后系统内存由 12.7 GB 提升至 51 GB（费率均约 1.32 CU/h，显存约 15 GB），可明显减少大模型 OOM。'
          : 'T4 开启高内存可达 51 GB 系统内存（费率不变），A100 开启高内存可升级为 80 GB 显存 + 167 GB 内存；L4 / G4 / H100 为固定高内存规格。');

  useEffect(() => {
    if (!isWaitingCapacity) return undefined;
    setNowSec(Math.floor(Date.now() / 1000));
    const timer = setInterval(() => setNowSec(Math.floor(Date.now() / 1000)), 1000);
    return () => clearInterval(timer);
  }, [isWaitingCapacity]);

  const gpuVram = id => {
    const found = gpus.find(g => g.id === id);
    return effectiveGpuVramGb(id, highRamSupported && highRam, found?.memory);
  };
  const allGpuIds = (gpus.length ? gpus.map(g => g.id).filter(Boolean) : DEFAULT_FALLBACK_ORDER);
  const effectiveFallbackGpus = [gpu, ...fallbackGpus.filter(id => id && id !== gpu)]
    .filter(Boolean)
    .filter(id => id === gpu || !allGpuIds.length || allGpuIds.includes(id))
    .filter(id => !minVramGb || gpuVram(id) === 0 || gpuVram(id) >= Number(minVramGb));
  const toggleFallbackGpu = id => {
    if (!id || id === gpu) return;
    setFallbackGpus(prev => (prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]));
  };
  const waitRemainSec = isWaitingCapacity && runtime?.next_retry_at
    ? Math.max(0, Math.ceil(runtime.next_retry_at - nowSec))
    : 0;

  const steps = ['分配 GPU', '准备环境', '启动 ComfyUI', '服务可用'];
  const at = ({ waiting_for_capacity: 0, allocating: 0, bootstrapping: 1, syncing: 1, starting: 2, starting_comfy: 2, ready: 3 })[runtime?.state] ?? -1;

  const balance = runtime?.quota?.balance ?? gpuInfo?.balance;
  const imgScopeCu = runtime?.cu_breakdown?.image;
  const llmScopeCu = runtime?.cu_breakdown?.llm;
  const rate = runtime?.rate_hourly > 0 ? runtime.rate_hourly : (runtime?.quota?.consumption_rate ?? gpuInfo?.consumption_rate);
  const sessionCu = runtime?.session_cu_used;
  const totalImgCu = runtime?.total_cu_used ?? imgScopeCu?.total_cu_used ?? 0;
  const sharedAccount = Boolean(runtime?.shared_account || llmScopeCu?.active);
  const activeTasks = tasks.filter(isTaskActive);
  const activeSyncCount = models.filter(m => ['queued_sync', 'downloading', 'verifying'].includes(m?.status)).length;
  const switchVm = getMachineSwitchState({
    runtime,
    runtimeError,
    llmRuntime,
    llmError,
    activeTasksCount: activeTasks.length,
    activeSyncCount,
    busy,
    switchingAccount,
  });

  const handleSwitchToLlm = async () => {
    if (switchVm.switchToLlmDisabled) return;
    if (!confirm(`确定同卡切换至大模型（LLM）吗？\n\n将优雅停止 ComfyUI 并校验显存清零，全程不退卡，直接将当前 ${switchVm.imageGpuLabel} 实例移交给大模型工作台。`)) {
      return;
    }
    setBusy('switch-llm');
    setError('');
    runtimeAction();
    let switched = false;
    try {
      await switchGpuWorkload('llm');
      switched = true;
    } catch (e) {
      setError(e.message);
    }
    try {
      await refresh(switched ? ['runtime', 'llm_runtime', 'cu_summary', 'models'] : ['runtime', 'llm_runtime', 'cu_summary']);
      if (switched) loadGpus();
    } catch {}
    setBusy('');
    if (switched) {
      setNotice?.(`已发起同卡切换：${switchVm.imageGpuLabel} → 大模型（LLM）`);
      navigate?.('llm');
    }
  };

  const handleAdoptFromLlm = async () => {
    if (switchVm.adoptFromLlmDisabled) return;
    if (!confirm(`确定同卡接管大模型的 ${switchVm.llmGpuLabel} 吗？\n\n将优雅停止 LLM 服务并校验显存清零，全程不退卡，直接把该实例转交给绘图（ComfyUI）使用。`)) {
      return;
    }
    setBusy('adopt-llm');
    setError('');
    runtimeAction();
    let switched = false;
    try {
      await switchGpuWorkload('image', { mode });
      switched = true;
    } catch (e) {
      setError(e.message);
    }
    try {
      await refresh(switched ? ['runtime', 'llm_runtime', 'cu_summary', 'models'] : ['runtime', 'llm_runtime', 'cu_summary']);
      if (switched) loadGpus();
    } catch {}
    setBusy('');
    if (switched) {
      setNotice?.(`已发起同卡接管：LLM（${switchVm.llmGpuLabel}）→ 绘图`);
    }
  };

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
          <div className="row between">
            <Status state={runtime?.state} />
            <Button className="mini-btn" onClick={() => { loadGpus(); refresh(['runtime']); }} title="刷新额度与状态">
              <RefreshCw size={13} />
              刷新额度
            </Button>
          </div>
          <h2>{runtime?.actual_gpu || runtime?.gpu || '等待选择 GPU'}</h2>
          <p className="muted">
            {statusSubtitle}
          </p>
          {isWaitingCapacity && (
            <div className="waiting-banner" role="status">
              <div className="row between wrap" style={{ gap: '8px' }}>
                <div>
                  <strong>
                    排队抢卡中 · 第 {runtime?.retry_attempt || 0}/{runtime?.retry_max || 0} 轮
                  </strong>
                  <div className="muted small">
                    当前目标：{runtime?.current_target_gpu || runtime?.gpu || '—'}
                    {Array.isArray(runtime?.candidate_gpus) && runtime.candidate_gpus.length > 1
                      ? ` · 候选序列：${runtime.candidate_gpus.join(' → ')}`
                      : ''}
                    {runtime?.next_retry_at ? ` · 下次探测：${waitRemainSec}s` : ''}
                  </div>
                  {runtime?.message && <div className="muted small">{runtime.message}</div>}
                </div>
                <Button className="mini-btn" onClick={() => action('stop')} disabled={!!busy}>
                  <Power size={14} />
                  {busy === 'stop' ? '正在停止…' : '停止抢卡'}
                </Button>
              </div>
            </div>
          )}

          {/* 4-metric overview */}
          <div className="machine-metrics-grid">
            <div className="kpi-card">
              <small><Coins size={12} style={{ verticalAlign: '-2px', marginRight: '4px' }} />账号剩余额度</small>
              <strong>{balance != null ? formatCu(balance) : '—'}</strong>
              <span>
                {sharedAccount
                  ? `共享账号中（大模型占 ${Number(llmScopeCu?.rate_hourly || 0).toFixed(2)} CU/h，已独立分账）`
                  : gpuInfo?.assignments_count != null
                    ? `活跃实例 ${gpuInfo.assignments_count} 个`
                    : 'Colab Compute Units'}
              </span>
            </div>
            <div className="kpi-card">
              <small>生图耗电与本次已耗</small>
              <strong>{sessionCu != null && sessionCu > 0 ? formatCu(sessionCu) : rate > 0 ? `${Number(rate).toFixed(2)} CU/h` : '0.00 CU/h'}</strong>
              <span>
                {rate > 0
                  ? `生图费率 ${Number(rate).toFixed(2)} CU/h · 累计 ${Number(totalImgCu).toFixed(2)} CU`
                  : `生图累计 ${Number(totalImgCu).toFixed(2)} CU`}
              </span>
            </div>
            <div className="kpi-card">
              <small>{isDisconnected ? '断连前运行时长' : '运行时长'}</small>
              <strong>
                {runtime?.uptime != null && runtime.uptime > 0
                  ? `${Math.floor(runtime.uptime / 3600)} 小时 ${Math.floor((runtime.uptime % 3600) / 60)} 分钟`
                  : '未运行'}
              </strong>
              <span>
                {isDisconnected
                  ? '本地隧道已断开（远端可能仍在运行计费：点刷新可重连继续用，若不用请确认停机）'
                  : ((active && runtime?.mode ? runtime.mode : settings.mode) || 'temporary') === 'temporary'
                    ? `空闲 ${settings.idle_minutes ?? 60} 分自动关机`
                    : '持久模式'}
              </span>
            </div>
            <div className="kpi-card">
              <small>任务队列</small>
              <strong>{runtime?.queue_count ?? 0} 个任务</strong>
              <span>{activeTasks.length ? '正在处理中' : '当前队列空闲'}</span>
            </div>
          </div>

          <div className="memory-label">
            <span>显存使用</span>
            <strong>
              {showMemory
                ? `${(runtime.memory_used / 1073741824).toFixed(1)} / ${runtime.memory_total ? (runtime.memory_total / 1073741824).toFixed(1) : '—'} GB`
                : '— / — GB'}
            </strong>
          </div>
          <progress max="100" value={memoryPercent} style={{ marginBottom: '14px' }} />

          {runtime?.error && <ErrorBox error={runtime.error} />}
          <a
            className={`primary ${!ready || !runtime?.comfy_url ? 'disabled' : ''}`}
            href={ready ? runtime.comfy_url : undefined}
            target="_blank"
            rel="noreferrer"
            aria-disabled={!ready}
          >
            <span>打开 ComfyUI 原生界面</span>
            <ArrowUpRight size={18} />
          </a>
        </section>

        <Section title="运行配置">
          <ErrorBox error={gpuError} retry={() => loadGpus()} />
          <Field
            label="Colab 算力账号"
            hint={active ? '机器运行或排队中不可切换账号，停止后可自由切换' : '可在主账号与自定义 Colab 账号槽位之间切换；未绑定或新增槽位请点设置→账号授权'}
          >
            <select
              value={colabAccount}
              onChange={e => selectColabAccount(e.target.value)}
              disabled={(active && !isUnknown) || switchingAccount}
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
            <select value={gpu} onChange={e => setGpu(e.target.value)} disabled={active && !isUnknown}>
              <option value="">{gpus.length ? '选择可用 GPU' : '尚无可用 GPU 信息'}</option>
              {gpus.map(g => {
                const id = typeof g === 'string' ? g : g.id || g.name;
                const label = typeof g === 'string' ? g : g.name || g.id;
                const hint = g.memory ? `${g.memory} GB` : GPU_HINTS[String(id).toUpperCase()];
                return (
                  <option key={id} value={id} disabled={g.available === false || g.eligible === false}>
                    {label}
                    {hint ? ` · ${hint}` : ''}
                    {g.available === false || g.eligible === false ? ' · 暂不可用' : ''}
                  </option>
                );
              })}
            </select>
          </Field>

          <Field
            label="系统高内存（High-RAM）"
            hint={highRamHint}
          >
            <label
              className="row"
              style={{
                gap: '8px',
                cursor: !highRamSupported || (active && !isUnknown) ? 'not-allowed' : 'pointer',
                minHeight: '36px',
              }}
            >
              <input
                type="checkbox"
                checked={highRamSupported ? highRam : true}
                disabled={!highRamSupported || (active && !isUnknown)}
                onChange={e => setHighRam(e.target.checked)}
              />
              <span>
                启用高内存（High-RAM）
                {!highRamSupported
                  ? (gpuStrategy === 'fallback' ? '（候选机型均默认包含）' : `（${selectedGpuUpper} 默认已包含）`)
                  : ''}
              </span>
            </label>
          </Field>

          <div className="mode-options">
            {[
              ['temporary', '临时模式', `空闲 ${settings.idle_minutes ?? 60} 分钟自动关闭，省额度`],
              ['persistent', '持久模式', '不主动关机，仍可能被 Colab 回收（用完请手动关机）'],
            ].map(([v, n, d]) => (
              <label key={v} className={`choice ${mode === v ? 'selected' : ''}`}>
                <input type="radio" name="runtime-mode" value={v} checked={mode === v} onChange={() => setMode(v)} disabled={active} />
                <span>
                  <strong>{n}</strong>
                  <small>{d}</small>
                </span>
              </label>
            ))}
          </div>
          <div className="capacity-policy-box">
            <Field label="抢卡策略" hint="固定单卡严格不降级；自动轮询会在目标卡无空闲时按候选顺序向下尝试。">
              <div className="strategy-tabs" role="radiogroup" aria-label="抢卡策略">
                <button
                  type="button"
                  role="radio"
                  aria-checked={gpuStrategy === 'single'}
                  className={gpuStrategy === 'single' ? 'active' : ''}
                  disabled={active && !isUnknown}
                  onClick={() => setGpuStrategy('single')}
                >
                  仅抢指定卡（严格不降级）
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={gpuStrategy === 'fallback'}
                  className={gpuStrategy === 'fallback' ? 'active' : ''}
                  disabled={active && !isUnknown}
                  onClick={() => setGpuStrategy('fallback')}
                >
                  自动轮询候选卡
                </button>
              </div>
            </Field>

            {gpuStrategy === 'fallback' && (
              <div className="stack" style={{ gap: '10px', marginTop: '8px' }}>
                <Field label="最低显存安全下限" hint="自动过滤低于此显存的 GPU，防止 SeedVR2 / 视频任务爆显存">
                  <select
                    value={minVramGb}
                    onChange={e => setMinVramGb(Number(e.target.value) || 0)}
                    disabled={active && !isUnknown}
                  >
                    <option value={0}>不限显存</option>
                    <option value={16}>≥ 16 GB（T4 / V100 及以上）</option>
                    <option value={24}>≥ 24 GB（L4 / A100 / H100 / G4）</option>
                    <option value={40}>≥ 40 GB（A100 / H100 / G4）</option>
                    <option value={80}>≥ 80 GB（G4 / H100 / A100 高内存）</option>
                  </select>
                </Field>
                <Field label="候选 GPU 序列" hint={`当前轮询顺序：${effectiveFallbackGpus.join(' → ') || gpu || '—'}`}>
                  <div className="fallback-gpu-list">
                    {allGpuIds.map(id => {
                      const vram = gpuVram(id);
                      const belowFloor = minVramGb > 0 && vram > 0 && vram < minVramGb;
                      const isPrimary = id === gpu;
                      const checked = isPrimary || fallbackGpus.includes(id);
                      return (
                        <label
                          key={id}
                          className={`fallback-gpu-chip${checked ? ' checked' : ''}${belowFloor ? ' dimmed' : ''}`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={isPrimary || (active && !isUnknown)}
                            onChange={() => toggleFallbackGpu(id)}
                          />
                          <span>{id}</span>
                          {vram > 0 && <small>{vram}GB</small>}
                          {isPrimary && <small>首选</small>}
                          {!isPrimary && belowFloor && <small>低于下限</small>}
                        </label>
                      );
                    })}
                  </div>
                </Field>
              </div>
            )}

            <div className="retry-row" style={{ marginTop: '10px' }}>
              <label className="row" style={{ gap: '8px', cursor: active && !isUnknown ? 'not-allowed' : 'pointer' }}>
                <input
                  type="checkbox"
                  checked={autoRetry}
                  disabled={active && !isUnknown}
                  onChange={e => setAutoRetry(e.target.checked)}
                />
                <span>无空闲卡时自动排队抢卡</span>
              </label>
              <small className="muted">
                遇到 Colab 机房无空闲算力（NO_RUNTIMES / 503）时按间隔自动重试，配额不足或授权失效会立即停止。
              </small>
              {autoRetry && (
                <div className="row wrap" style={{ gap: '10px', marginTop: '6px' }}>
                  <label className="stack" style={{ gap: '4px', flex: '1 1 130px' }}>
                    <small className="muted">最多重试轮数</small>
                    <input
                      type="number"
                      min={1}
                      max={100}
                      value={maxRetries}
                      disabled={active && !isUnknown}
                      onChange={e => setMaxRetries(Math.max(1, Math.min(100, Number(e.target.value) || 20)))}
                    />
                  </label>
                  <label className="stack" style={{ gap: '4px', flex: '1 1 130px' }}>
                    <small className="muted">轮询间隔（秒，≥15）</small>
                    <input
                      type="number"
                      min={15}
                      max={300}
                      value={retryInterval}
                      disabled={active && !isUnknown}
                      onChange={e => setRetryInterval(Math.max(15, Math.min(300, Number(e.target.value) || 30)))}
                    />
                  </label>
                </div>
              )}
            </div>
          </div>

          <ErrorBox error={error} />
          <div className="row actions">
            {!active && !needsReset && (
              <Button
                primary
                onClick={() =>
                  action('start', {
                    gpu,
                    mode,
                    account_id: colabAccount,
                    gpu_strategy: gpuStrategy,
                    fallback_gpus: gpuStrategy === 'fallback' ? effectiveFallbackGpus : undefined,
                    min_vram_gb: gpuStrategy === 'fallback' ? Number(minVramGb) || 0 : 0,
                    auto_retry: Boolean(autoRetry),
                    max_retries: autoRetry ? Math.max(1, Number(maxRetries) || 20) : 0,
                    retry_interval: Math.max(15, Number(retryInterval) || 30),
                    high_ram: highRamSupported ? Boolean(highRam) : undefined,
                  })
                }
                disabled={!canStart || !gpu || !!busy || switchingAccount}
              >
                <Power size={17} />
                {busy === 'start' ? '正在申请…' : uncertain ? '正在确认状态…' : autoRetry ? '开始抢卡开机' : '申请开机'}
              </Button>
            )}
            {active && (
              <Button
                onClick={() => {
                  if (isWaitingCapacity || confirm('关闭机器将中断运行中的任务，确定关闭？')) action('stop');
                }}
                disabled={!!busy || uncertain}
              >
                <Power size={17} />
                {busy === 'stop' ? '正在停止…' : isWaitingCapacity ? '停止抢卡' : '关闭机器'}
              </Button>
            )}
            {needsReset && (
              <Button primary={!active} onClick={() => action('reset')} disabled={!!busy}>
                <RotateCcw size={16} />
                {busy === 'reset' ? '正在复位…' : isUnknown ? '强制复位' : '复位状态'}
              </Button>
            )}
            {ready && (
              <Button onClick={() => action('restart')} disabled={!!busy || uncertain}>
                <RefreshCw size={16} />
                重启 ComfyUI
              </Button>
            )}
            {switchVm.showSwitchToLlm && (
              <Button
                onClick={handleSwitchToLlm}
                disabled={switchVm.switchToLlmDisabled}
                title={switchVm.switchToLlmReason || '不退卡直接将当前 GPU 切至大模型工作台'}
              >
                <ArrowRightLeft size={16} />
                {busy === 'switch-llm' ? '正在切至 LLM…' : '同卡切至 LLM'}
              </Button>
            )}
            {switchVm.showAdoptFromLlm && (
              <Button
                onClick={handleAdoptFromLlm}
                disabled={switchVm.adoptFromLlmDisabled}
                title={switchVm.adoptFromLlmReason || '不退卡直接接管大模型侧已分配的 GPU'}
              >
                <ArrowRightLeft size={16} />
                {busy === 'adopt-llm' ? '正在接管…' : `同卡接管 LLM 的 ${switchVm.llmGpuLabel}`}
              </Button>
            )}
          </div>
        </Section>
      </div>

      <div className="stack">
        {(() => {
          const budgetVm = computeBudgetProgress(budget);
          return (
            <Section title="CU 预算硬熔断">
              <div className="row between wrap" style={{ gap: '8px' }}>
                <div className="row" style={{ gap: '6px' }}>
                  <ShieldCheck size={16} />
                  <span className={`pill tone-${budgetVm.tone}`}>{budgetVm.statusLabel}</span>
                  {budgetVm.enabled && (
                    <span className="pill tone-muted">{budgetVm.actionLabel}</span>
                  )}
                </div>
                <Button className="mini-btn" onClick={loadBudget} title="刷新 CU 预算进度">
                  <RefreshCw size={13} />
                  刷新
                </Button>
              </div>

              {budgetVm.isExceeded && (
                <div className="budget-alert-banner tone-danger" role="alert">
                  <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                  <span>
                    <strong>已触发预算硬熔断：</strong>
                    {budgetVm.exceededReason || '当前 CU 消耗已达上限'}
                  </span>
                </div>
              )}
              {budgetVm.isWarning && (
                <div className="budget-alert-banner tone-warn" role="status">
                  <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                  <span>CU 消耗已超过 {budgetVm.warnPercent}% 预警阈值，请注意控制使用时长或适时关机。</span>
                </div>
              )}

              <div className="budget-bars">
                <div className="budget-bar-item">
                  <div className="row between">
                    <small className="muted">单次会话 CU</small>
                    <strong className="budget-num">{budgetVm.sessionSummary}</strong>
                  </div>
                  <div className="budget-track" role="progressbar" aria-valuenow={budgetVm.sessionPercent} aria-valuemin={0} aria-valuemax={100}>
                    <div
                      className={`budget-fill tone-${budgetVm.sessionTone}`}
                      style={{ width: `${budgetVm.sessionPercent}%` }}
                    />
                  </div>
                </div>
                <div className="budget-bar-item">
                  <div className="row between">
                    <small className="muted">单日累计 CU</small>
                    <strong className="budget-num">{budgetVm.dailySummary}</strong>
                  </div>
                  <div className="budget-track" role="progressbar" aria-valuenow={budgetVm.dailyPercent} aria-valuemin={0} aria-valuemax={100}>
                    <div
                      className={`budget-fill tone-${budgetVm.dailyTone}`}
                      style={{ width: `${budgetVm.dailyPercent}%` }}
                    />
                  </div>
                </div>
              </div>
              <small className="muted">
                准入控制 + 超限自动停机；单日按 UTC 自然日（北京时间 08:00）累计，已放行任务与模型下载不受中途打断。
              </small>

              <form className="stack" style={{ gap: '10px', marginTop: '4px' }} onSubmit={saveBudget}>
                <div className="row between wrap" style={{ gap: '8px' }}>
                  <label className="row" style={{ gap: '8px', cursor: 'pointer' }}>
                    <input
                      type="checkbox"
                      checked={budgetForm.enabled}
                      onChange={e => setBudgetForm(old => ({ ...old, enabled: e.target.checked }))}
                    />
                    <strong>启用 CU 预算硬熔断</strong>
                  </label>
                  <Button
                    type="button"
                    className="mini-btn"
                    onClick={() =>
                      setBudgetForm({
                        enabled: true,
                        session_limit_cu: String(RECOMMENDED_BUDGET_DEFAULTS.session_limit_cu),
                        daily_limit_cu: String(RECOMMENDED_BUDGET_DEFAULTS.daily_limit_cu),
                        warn_percent: String(Math.round(RECOMMENDED_BUDGET_DEFAULTS.warn_ratio * 100)),
                        action: RECOMMENDED_BUDGET_DEFAULTS.action,
                      })
                    }
                  >
                    填入推荐值（5 / 15 CU）
                  </Button>
                </div>

                <div className="budget-input-grid">
                  <Field label="单次上限 (CU)" hint="留空表示不限">
                    <input
                      type="number"
                      step="0.5"
                      min="0.1"
                      placeholder="例如 5.0"
                      value={budgetForm.session_limit_cu}
                      onChange={e => setBudgetForm(old => ({ ...old, session_limit_cu: e.target.value }))}
                    />
                  </Field>
                  <Field label="单日上限 (CU)" hint="按自然日累计，留空不限">
                    <input
                      type="number"
                      step="0.5"
                      min="0.1"
                      placeholder="例如 15.0"
                      value={budgetForm.daily_limit_cu}
                      onChange={e => setBudgetForm(old => ({ ...old, daily_limit_cu: e.target.value }))}
                    />
                  </Field>
                  <Field label="预警线 (%)" hint="默认 80%">
                    <input
                      type="number"
                      step="5"
                      min="10"
                      max="100"
                      value={budgetForm.warn_percent}
                      onChange={e => setBudgetForm(old => ({ ...old, warn_percent: e.target.value }))}
                    />
                  </Field>
                </div>

                <Field label="超限熔断策略">
                  <div className="budget-action-list" role="radiogroup" aria-label="超限熔断策略">
                    {BUDGET_ACTIONS.map(item => (
                      <label
                        key={item.value}
                        className={`choice budget-choice ${budgetForm.action === item.value ? 'selected' : ''}`}
                      >
                        <input
                          type="radio"
                          name="cu-budget-action"
                          value={item.value}
                          checked={budgetForm.action === item.value}
                          onChange={() => setBudgetForm(old => ({ ...old, action: item.value }))}
                        />
                        <span>
                          <strong>{item.label}</strong>
                          <small>{item.desc}</small>
                        </span>
                      </label>
                    ))}
                  </div>
                </Field>

                <ErrorBox error={budgetError} />
                <div className="row end">
                  <Button primary type="submit" disabled={budgetSaving}>
                    <ShieldCheck size={15} />
                    {budgetSaving ? '正在保存…' : '保存预算配置'}
                  </Button>
                </div>
              </form>
            </Section>
          );
        })()}

        <Fold title={ready ? '启动进度 · 已完成' : '启动进度'} memory={ready ? 'startup-completed' : 'startup-running'} open={!ready}>
          <ol className="startup-steps">
            {steps.map((s, i) => (
              <li key={s} className={i <= at ? 'done' : ''}>
                <span>{i < at || ready ? <Check size={14} /> : i + 1}</span>
                <div>
                  <strong>{s}</strong>
                  <small>{i < at || ready ? '已完成' : i === at ? '正在进行' : uncertain ? '状态待确认' : '等待中'}</small>
                </div>
              </li>
            ))}
          </ol>
        </Fold>

        <Section title={`当前进行中任务 · ${activeTasks.length}`}>
          <div className="task-list">
            {activeTasks.length ? (
              activeTasks.map(t => {
                const badge = taskTypeBadge(t);
                const cost = taskCostDisplay(t, runtime);
                return (
                  <div key={t.id} className="task-mini">
                    <div className="row between" style={{ gap: '8px' }}>
                      <span className="row grow" style={{ gap: '6px', minWidth: 0 }}>
                        <span className={`pill tone-${badge.tone}`}>{badge.label}</span>
                        <strong className="truncate">{taskTitle(t, workflows, models)}</strong>
                      </span>
                      <TaskStatus task={t} />
                    </div>
                    <TaskProgress task={t} />
                    {cost.label !== '—' && <p className="muted small">消耗估算：{cost.label}</p>}
                  </div>
                );
              })
            ) : (
              <p className="muted">当前没有正在进行的任务。</p>
            )}
          </div>
        </Section>

        <Fold title="运行日志">
          <Button
            onClick={async () => {
              try {
                setLogs(list(await api('/api/runtime/logs')));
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
            {(logs || runtime?.logs || []).length ? (
              (logs || runtime.logs).map((l, i) => (
                <div key={i}>
                  {typeof l === 'string'
                    ? l
                    : `${l.time ? new Date(Number(l.time) * 1000).toLocaleTimeString('zh-CN') + ' · ' : ''}${l.message || l.text || JSON.stringify(l)}`}
                </div>
              ))
            ) : (
              <p>暂无日志。</p>
            )}
          </div>
        </Fold>
      </div>
    </div>
  );
}
