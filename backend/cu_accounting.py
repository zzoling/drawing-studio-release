"""Independent CU (Compute Unit) accounting ledger split across Drawing and LLM runtimes."""
from __future__ import annotations

import json
import math
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .runtime import private_json

ROOT = Path(os.environ.get('DRAWING_ROOT', str(Path(__file__).resolve().parent.parent)))

VALID_SCOPES = ('image', 'llm')
SCOPE_LABELS = {
    'image': '生图',
    'llm': '大模型',
}

VALID_BUDGET_ACTIONS = ('warn_only', 'block_new_jobs', 'auto_stop')
MIN_LIMIT_CU = 0.001
MAX_LIMIT_CU = 100000.0
DEFAULT_BUDGET_CONFIG = {
    'enabled': False,
    'session_limit_cu': 5.0,
    'daily_limit_cu': 15.0,
    'warn_ratio': 0.8,
    'action': 'block_new_jobs',
}
MAX_DAILY_TOTAL_DAYS = 60

# Nominal hourly Colab CU burn rates used as priors before a runtime is observed alone.
DEFAULT_GPU_CU_RATES = {
    'CPU': 0.08,
    'T4': 1.96,
    'L4': 4.82,
    'V100': 5.36,
    'A100': 11.77,
    'A100_80GB': 14.0,
    'H100': 14.5,
    'G4': 12.0,
}

MAX_HISTORY_ENTRIES = 30


def _finite(val, default=0.0) -> float | None:
    if isinstance(val, bool):
        return None if default is None else float(default)
    try:
        num = float(val)
        return num if math.isfinite(num) else (None if default is None else float(default))
    except (TypeError, ValueError):
        return None if default is None else float(default)


def utc_day_key(ts: float | None = None) -> str:
    cur = float(ts if ts is not None else time.time())
    return datetime.fromtimestamp(cur, tz=timezone.utc).strftime('%Y-%m-%d')


def _parse_limit_cu(raw, field_label: str) -> float | None:
    if raw is None or raw == '':
        return None
    if isinstance(raw, bool):
        raise ValueError(f'{field_label} 必须是大于 0 的数字或 null')
    val = _finite(raw, None)
    if val is None or val <= 0:
        raise ValueError(f'{field_label} 必须大于 0（或留空/null 表示不限）')
    if val > MAX_LIMIT_CU:
        raise ValueError(f'{field_label} 不能超过 {MAX_LIMIT_CU:g} CU')
    rounded = round(val, 3)
    if rounded < MIN_LIMIT_CU:
        raise ValueError(f'{field_label} 不能小于 {MIN_LIMIT_CU:g} CU（避免舍入为 0 误触发熔断）')
    return rounded


def normalize_budget_config(payload: dict | None, existing: dict | None = None) -> dict:
    """Validate and normalize CU budget guard configuration."""
    base = dict(DEFAULT_BUDGET_CONFIG)
    if isinstance(existing, dict):
        for k in DEFAULT_BUDGET_CONFIG:
            if k in existing:
                base[k] = existing[k]

    if payload is None:
        return base
    if not isinstance(payload, dict):
        raise ValueError('CU 预算配置必须是 JSON 对象')

    out = dict(base)
    if 'enabled' in payload:
        raw_en = payload['enabled']
        if isinstance(raw_en, bool):
            out['enabled'] = raw_en
        elif isinstance(raw_en, (int, float)) and raw_en in (0, 1):
            out['enabled'] = bool(raw_en)
        else:
            raise ValueError('enabled 必须是布尔值')

    if 'session_limit_cu' in payload:
        out['session_limit_cu'] = _parse_limit_cu(payload['session_limit_cu'], '单次会话 CU 上限')

    if 'daily_limit_cu' in payload:
        out['daily_limit_cu'] = _parse_limit_cu(payload['daily_limit_cu'], '单日累计 CU 上限')

    if 'warn_ratio' in payload:
        raw_warn = payload['warn_ratio']
        if isinstance(raw_warn, bool):
            raise ValueError('warn_ratio 必须在 (0, 1] 之间')
        warn = _finite(raw_warn, None)
        if warn is None or warn <= 0 or warn > 1.0:
            raise ValueError('预警阈值 warn_ratio 必须在 0 到 1 之间（如 0.8 表示 80%）')
        out['warn_ratio'] = round(warn, 4)

    if 'action' in payload:
        act = str(payload['action'] or '').strip().lower()
        if act not in VALID_BUDGET_ACTIONS:
            raise ValueError(f'不支持的超限策略 action：{payload["action"]}（仅支持 warn_only / block_new_jobs / auto_stop）')
        out['action'] = act

    return out


def evaluate_cu_budget(
    config: dict | None,
    *,
    session_used_cu: float,
    daily_used_cu: float,
    day: str | None = None,
) -> dict:
    """Pure CU budget evaluation returning status ('ok'|'warning'|'exceeded') and ratios."""
    cfg = normalize_budget_config(None, config)
    enabled = bool(cfg['enabled'])
    s_used = round(max(0.0, _finite(session_used_cu, 0.0) or 0.0), 3)
    d_used = round(max(0.0, _finite(daily_used_cu, 0.0) or 0.0), 3)
    s_lim = cfg['session_limit_cu']
    d_lim = cfg['daily_limit_cu']
    warn_ratio = float(cfg['warn_ratio'])
    action = str(cfg['action'])

    s_ratio = round(s_used / s_lim, 4) if (s_lim is not None and s_lim > 0) else None
    d_ratio = round(d_used / d_lim, 4) if (d_lim is not None and d_lim > 0) else None
    s_rem = round(max(0.0, s_lim - s_used), 3) if s_lim is not None else None
    d_rem = round(max(0.0, d_lim - d_used), 3) if d_lim is not None else None

    status = 'ok'
    exceeded_reason = None
    exceeded_by = None

    if enabled:
        s_exc = s_lim is not None and s_used >= s_lim
        d_exc = d_lim is not None and d_used >= d_lim
        if s_exc or d_exc:
            status = 'exceeded'
            reasons = []
            if s_exc:
                reasons.append(f'单次会话已用 {s_used:.2f} / {s_lim:.2f} CU')
            if d_exc:
                reasons.append(f'今日累计已用 {d_used:.2f} / {d_lim:.2f} CU')
            exceeded_reason = '；'.join(reasons)
            exceeded_by = 'both' if (s_exc and d_exc) else ('session' if s_exc else 'daily')
        elif (s_ratio is not None and s_ratio >= warn_ratio) or (d_ratio is not None and d_ratio >= warn_ratio):
            status = 'warning'

    return {
        'enabled': enabled,
        'session_used_cu': s_used,
        'session_limit_cu': s_lim,
        'daily_used_cu': d_used,
        'daily_limit_cu': d_lim,
        'session_ratio': s_ratio,
        'daily_ratio': d_ratio,
        'session_remaining_cu': s_rem,
        'daily_remaining_cu': d_rem,
        'warn_ratio': warn_ratio,
        'status': status,
        'action': action,
        'exceeded_reason': exceeded_reason,
        'exceeded_by': exceeded_by,
        'day': day or utc_day_key(),
    }


def _blank_scope_state() -> dict:
    return {
        'active_session': None,
        'total_cu_used': 0.0,
        'total_uptime_seconds': 0.0,
        'session_count': 0,
        'history': [],
        'daily_totals': {},
    }


def _blank_ledger() -> dict:
    return {
        'version': 1,
        'learned_gpu_rates': dict(DEFAULT_GPU_CU_RATES),
        'accounts': {},
        'scopes': {scope: _blank_scope_state() for scope in VALID_SCOPES},
        'budget': dict(DEFAULT_BUDGET_CONFIG),
    }


class CuLedger:
    """Tracks and apportions Colab CU consumption independently for 'image' and 'llm' scopes."""

    def __init__(self, path: Path | str | None = None):
        if path is None:
            data_dir = Path(os.environ.get('DRAWING_DATA', str(ROOT / 'data')))
            self.path = data_dir / 'cu_ledger.json'
        else:
            self.path = Path(path)
        self.data = self._load()

    def _load(self) -> dict:
        base = _blank_ledger()
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(raw, dict):
                return base
        except (OSError, ValueError):
            return base

        learned = dict(DEFAULT_GPU_CU_RATES)
        if isinstance(raw.get('learned_gpu_rates'), dict):
            for k, v in raw['learned_gpu_rates'].items():
                rate = _finite(v, 0.0)
                if k and rate > 0:
                    learned[str(k).upper()] = rate
        base['learned_gpu_rates'] = learned

        if isinstance(raw.get('accounts'), dict):
            for aid, info in raw['accounts'].items():
                if isinstance(info, dict) and aid:
                    base['accounts'][str(aid)] = dict(info)

        raw_scopes = raw.get('scopes') or {}
        if isinstance(raw_scopes, dict):
            for scope in VALID_SCOPES:
                src = raw_scopes.get(scope)
                if not isinstance(src, dict):
                    continue
                target = _blank_scope_state()
                if isinstance(src.get('active_session'), dict):
                    target['active_session'] = dict(src['active_session'])
                target['total_cu_used'] = max(0.0, _finite(src.get('total_cu_used'), 0.0))
                target['total_uptime_seconds'] = max(0.0, _finite(src.get('total_uptime_seconds'), 0.0))
                try:
                    target['session_count'] = max(0, int(src.get('session_count') or 0))
                except (TypeError, ValueError):
                    target['session_count'] = 0
                hist = src.get('history')
                if isinstance(hist, list):
                    target['history'] = [dict(x) for x in hist[-MAX_HISTORY_ENTRIES:] if isinstance(x, dict)]
                raw_daily = src.get('daily_totals')
                if isinstance(raw_daily, dict):
                    cleaned_daily = {}
                    for day_k, cu_v in sorted(raw_daily.items())[-MAX_DAILY_TOTAL_DAYS:]:
                        val = _finite(cu_v, None)
                        if isinstance(day_k, str) and len(day_k) == 10 and val is not None and val >= 0:
                            cleaned_daily[day_k] = round(val, 3)
                    target['daily_totals'] = cleaned_daily
                base['scopes'][scope] = target
        raw_budget = raw.get('budget')
        if isinstance(raw_budget, dict):
            try:
                base['budget'] = normalize_budget_config(raw_budget, DEFAULT_BUDGET_CONFIG)
            except ValueError:
                base['budget'] = dict(DEFAULT_BUDGET_CONFIG)
        return base

    def _persist(self):
        private_json(self.path, self.data)

    @staticmethod
    def _validate_scope(scope: str) -> str:
        s = str(scope or '').strip().lower()
        if s not in VALID_SCOPES:
            raise ValueError(f'Unsupported CU accounting scope: {scope}')
        return s

    def _scope_state(self, scope: str) -> dict:
        s = self._validate_scope(scope)
        scopes = self.data.setdefault('scopes', {})
        if s not in scopes or not isinstance(scopes[s], dict):
            scopes[s] = _blank_scope_state()
        return scopes[s]

    def _prior_rate(self, gpu: str | None) -> float:
        g = str(gpu or '').strip().upper()
        learned = self.data.get('learned_gpu_rates') or {}
        if g and g in learned and _finite(learned[g], 0.0) > 0:
            return float(learned[g])
        if g in DEFAULT_GPU_CU_RATES:
            return float(DEFAULT_GPU_CU_RATES[g])
        return 5.0

    def start_session(
        self,
        scope: str,
        *,
        account_id: str,
        gpu: str,
        model: str | None = None,
        endpoint: str | None = None,
        started_at: float | None = None,
        start_balance: float | None = None,
    ) -> dict:
        s = self._validate_scope(scope)
        st = self._scope_state(s)
        ts = float(started_at if started_at is not None else time.time())
        aid = str(account_id or 'default').strip() or 'default'
        gpu_u = str(gpu or '').strip().upper() or 'G4'
        existing = st.get('active_session')

        if isinstance(existing, dict):
            same_ep = bool(endpoint and existing.get('endpoint') == endpoint)
            same_pending = bool(
                not existing.get('endpoint')
                and existing.get('account_id') == aid
                and not endpoint
            )
            if same_ep or same_pending:
                existing['account_id'] = aid
                existing['gpu'] = gpu_u
                if model is not None:
                    existing['model'] = model
                if endpoint is not None:
                    existing['endpoint'] = endpoint
                self._persist()
                return dict(existing)
            self.end_session(s, reason='superseded', ended_at=ts)

        prior = self._prior_rate(gpu_u)
        sb_val = _finite(start_balance, None)
        session = {
            'session_id': uuid.uuid4().hex[:12],
            'scope': s,
            'account_id': aid,
            'gpu': gpu_u,
            'model': model,
            'endpoint': endpoint,
            'started_at': ts,
            'last_tick_ts': ts,
            'start_balance': sb_val,
            'session_cu_allocated': 0.0,
            'session_cu_estimated': 0.0,
            'measured_rate': None,
            'rate_hourly': round(prior, 3),
            'rate_source': 'prior',
        }
        st['active_session'] = session

        accounts = self.data.setdefault('accounts', {})
        other_active = any(
            sc != s
            and isinstance(self._scope_state(sc).get('active_session'), dict)
            and self._scope_state(sc)['active_session'].get('account_id') == aid
            and bool(self._scope_state(sc)['active_session'].get('endpoint'))
            for sc in VALID_SCOPES
        )
        if sb_val is not None:
            acct = accounts.get(aid)
            if not other_active or not isinstance(acct, dict) or acct.get('last_balance') is None:
                accounts[aid] = {
                    'last_balance': sb_val,
                    'last_ts': ts,
                    'consumption_rate': 0.0,
                    'assignments_count': None,
                }
        elif not other_active and aid in accounts:
            accounts[aid] = {
                'last_balance': None,
                'last_ts': ts,
                'consumption_rate': 0.0,
                'assignments_count': None,
            }
        self._persist()
        return dict(session)

    def bind_endpoint(
        self,
        scope: str,
        endpoint: str,
        *,
        gpu: str | None = None,
        model: str | None = None,
        account_id: str | None = None,
        start_balance: float | None = None,
        now: float | None = None,
    ) -> dict | None:
        s = self._validate_scope(scope)
        st = self._scope_state(s)
        act = st.get('active_session')
        ts = float(now if now is not None else time.time())
        if not isinstance(act, dict):
            return self.start_session(
                s,
                account_id=account_id or 'default',
                gpu=gpu or 'G4',
                model=model,
                endpoint=endpoint,
                start_balance=start_balance,
                started_at=ts,
            )
        was_unbound = not act.get('endpoint')
        act['endpoint'] = endpoint
        if was_unbound:
            act['started_at'] = ts
            act['last_tick_ts'] = ts
            if start_balance is not None and act.get('start_balance') is None:
                act['start_balance'] = _finite(start_balance, None)
        if gpu:
            act['gpu'] = str(gpu).strip().upper()
            if act.get('measured_rate') is None:
                act['rate_hourly'] = round(self._prior_rate(act['gpu']), 3)
        if model is not None:
            act['model'] = model
        if account_id:
            act['account_id'] = str(account_id).strip()
        self._persist()
        return dict(act)

    def end_session(
        self,
        scope: str,
        *,
        reason: str = 'stopped',
        ended_at: float | None = None,
    ) -> dict | None:
        s = self._validate_scope(scope)
        st = self._scope_state(s)
        act = st.get('active_session')
        if not isinstance(act, dict):
            return None

        ts = float(ended_at if ended_at is not None else time.time())
        started = _finite(act.get('started_at'), ts)
        last_tick = _finite(act.get('last_tick_ts'), started)
        if ts < started:
            ts = started
        dt = max(0.0, ts - last_tick)
        rate = _finite(act.get('measured_rate'), None)
        if rate is None or rate <= 0:
            rate = _finite(act.get('rate_hourly'), 0.0)
        if dt > 0 and rate > 0 and act.get('endpoint'):
            act['session_cu_estimated'] = max(0.0, _finite(act.get('session_cu_estimated'), 0.0)) + rate * (dt / 3600.0)

        allocated = max(0.0, _finite(act.get('session_cu_allocated'), 0.0))
        estimated = max(0.0, _finite(act.get('session_cu_estimated'), 0.0))
        final_cu = round(max(allocated, estimated), 3)
        uptime = max(0.0, ts - started) if act.get('endpoint') else 0.0

        is_empty_unbound = not act.get('endpoint') and final_cu == 0.0 and uptime == 0.0
        if not is_empty_unbound:
            st['total_cu_used'] = round(max(0.0, _finite(st.get('total_cu_used'), 0.0)) + final_cu, 3)
            st['total_uptime_seconds'] = round(max(0.0, _finite(st.get('total_uptime_seconds'), 0.0)) + uptime, 1)
            st['session_count'] = int(st.get('session_count') or 0) + 1

        record = {
            'session_id': act.get('session_id'),
            'scope': s,
            'account_id': act.get('account_id'),
            'gpu': act.get('gpu'),
            'model': act.get('model'),
            'endpoint': act.get('endpoint'),
            'started_at': started,
            'ended_at': ts,
            'uptime_seconds': round(uptime, 1),
            'cu_used': final_cu,
            'cu_actual': round(allocated, 3),
            'cu_estimated': round(estimated, 3),
            'rate_hourly': round(rate, 3),
            'reason': reason,
        }
        if not is_empty_unbound:
            hist = list(st.get('history') or [])
            hist.append(record)
            st['history'] = hist[-MAX_HISTORY_ENTRIES:]
            day_k = utc_day_key(ts)
            daily_totals = dict(st.get('daily_totals') or {})
            daily_totals[day_k] = round(max(0.0, _finite(daily_totals.get(day_k), 0.0) or 0.0) + final_cu, 3)
            if len(daily_totals) > MAX_DAILY_TOTAL_DAYS:
                daily_totals = dict(sorted(daily_totals.items())[-MAX_DAILY_TOTAL_DAYS:])
            st['daily_totals'] = daily_totals
        st['active_session'] = None
        self._persist()
        return record

    def _active_scopes_for_account(self, account_id: str, active_runtimes=None) -> list[dict]:
        aid = str(account_id or 'default').strip() or 'default'
        if active_runtimes is not None:
            hint_map = {}
            for item in active_runtimes:
                if not isinstance(item, dict):
                    continue
                sc = item.get('scope')
                if sc not in VALID_SCOPES:
                    continue
                item_aid = str(item.get('account_id') or 'default').strip() or 'default'
                if item_aid == aid and item.get('active', True):
                    hint_map[sc] = item
            # Ensure active_session entries exist for hinted scopes
            for sc, item in hint_map.items():
                if not item.get('endpoint'):
                    continue
                st = self._scope_state(sc)
                act = st.get('active_session')
                if not isinstance(act, dict) or act.get('account_id') != aid:
                    self.start_session(
                        sc,
                        account_id=aid,
                        gpu=item.get('gpu') or ('L4' if sc == 'llm' else 'G4'),
                        model=item.get('model'),
                        endpoint=item.get('endpoint'),
                    )
                elif item.get('endpoint') and not act.get('endpoint'):
                    act['endpoint'] = item['endpoint']
                    if item.get('gpu'):
                        act['gpu'] = str(item['gpu']).strip().upper()
                    if item.get('model') is not None:
                        act['model'] = item['model']

        sessions = []
        for sc in VALID_SCOPES:
            act = self._scope_state(sc).get('active_session')
            if isinstance(act, dict) and act.get('account_id') == aid and bool(act.get('endpoint')):
                if active_runtimes is not None:
                    # Only include if not explicitly inactive in active_runtimes
                    matched = next((x for x in active_runtimes if isinstance(x, dict) and x.get('scope') == sc), None)
                    if matched is not None and not matched.get('active', True):
                        continue
                sessions.append(act)
        return sessions

    def record_sample(
        self,
        account_id: str,
        balance: float | None,
        consumption_rate: float | None,
        assignments_count: int | None,
        active_runtimes=None,
        *,
        now: float | None = None,
    ):
        aid = str(account_id or 'default').strip() or 'default'
        ts = float(now if now is not None else time.time())
        bal = _finite(balance, None) if balance is not None else None
        rate_total = max(0.0, _finite(consumption_rate, 0.0)) if consumption_rate is not None else 0.0
        try:
            asg_count = int(assignments_count) if assignments_count is not None else None
        except (TypeError, ValueError):
            asg_count = None

        acct_sessions = self._active_scopes_for_account(aid, active_runtimes=active_runtimes)
        billable_sessions = [s for s in acct_sessions if s.get('endpoint') or (asg_count is None or asg_count > 0)]
        # Prefer sessions that already have an endpoint, or if none have endpoints yet while assignments_count > 0
        if any(s.get('endpoint') for s in acct_sessions):
            tracked = [s for s in acct_sessions if s.get('endpoint')]
        else:
            tracked = billable_sessions

        learned = self.data.setdefault('learned_gpu_rates', dict(DEFAULT_GPU_CU_RATES))

        # 1) Learn exact GPU burn rates when possible
        if len(tracked) == 1 and (asg_count is None or asg_count <= 1) and rate_total > 0:
            s0 = tracked[0]
            gpu0 = str(s0.get('gpu') or '').strip().upper()
            s0['measured_rate'] = round(rate_total, 4)
            s0['rate_source'] = 'measured'
            if gpu0:
                learned[gpu0] = round(rate_total, 4)
        elif len(tracked) == 2 and (asg_count is None or asg_count <= 2) and rate_total > 0:
            known = [s for s in tracked if _finite(s.get('measured_rate'), 0.0) > 0]
            unknown = [s for s in tracked if _finite(s.get('measured_rate'), 0.0) <= 0]
            if len(known) == 1 and len(unknown) == 1:
                k_rate = float(known[0]['measured_rate'])
                if rate_total > k_rate + 0.05:
                    inferred = round(max(0.1, rate_total - k_rate), 4)
                    unknown[0]['measured_rate'] = inferred
                    unknown[0]['rate_source'] = 'inferred'
                    u_gpu = str(unknown[0].get('gpu') or '').strip().upper()
                    if u_gpu:
                        learned[u_gpu] = inferred

        # 2) Compute weights & effective hourly rates per active tracked scope
        weights = {}
        sources = {}
        for s in tracked:
            sc = s['scope']
            m_rate = _finite(s.get('measured_rate'), 0.0)
            if m_rate > 0:
                weights[sc] = m_rate
                sources[sc] = s.get('rate_source') or 'measured'
            else:
                gpu_u = str(s.get('gpu') or '').strip().upper()
                if gpu_u and _finite(learned.get(gpu_u), 0.0) > 0:
                    weights[sc] = float(learned[gpu_u])
                    sources[sc] = 'learned' if gpu_u not in DEFAULT_GPU_CU_RATES or learned[gpu_u] != DEFAULT_GPU_CU_RATES[gpu_u] else 'prior'
                else:
                    weights[sc] = self._prior_rate(gpu_u)
                    sources[sc] = 'prior'

        effective_rates = {}
        if tracked:
            if asg_count == 0 and not any(s.get('endpoint') for s in tracked):
                for s in tracked:
                    effective_rates[s['scope']] = 0.0
            elif rate_total > 0 and (asg_count is None or asg_count <= len(tracked)):
                sum_w = sum(weights.values())
                if sum_w > 0:
                    for s in tracked:
                        sc = s['scope']
                        effective_rates[sc] = rate_total * (weights[sc] / sum_w)
                else:
                    even = rate_total / len(tracked)
                    for s in tracked:
                        effective_rates[s['scope']] = even
            else:
                for s in tracked:
                    sc = s['scope']
                    effective_rates[sc] = weights[sc]

        # 3) Integrate smooth estimated CU over elapsed dt since last tick
        for s in tracked:
            sc = s['scope']
            last_t = _finite(s.get('last_tick_ts'), _finite(s.get('started_at'), ts))
            dt = max(0.0, ts - last_t)
            r_i = effective_rates.get(sc, 0.0)
            if dt > 0 and r_i > 0:
                s['session_cu_estimated'] = max(0.0, _finite(s.get('session_cu_estimated'), 0.0)) + r_i * (dt / 3600.0)
            s['last_tick_ts'] = ts
            s['rate_hourly'] = round(r_i, 3)
            s['rate_source'] = sources.get(sc, s.get('rate_source') or 'prior')

        # 4) Reconcile real balance drop across active tracked scopes
        accounts = self.data.setdefault('accounts', {})
        prev_acct = accounts.get(aid) if isinstance(accounts.get(aid), dict) else {}
        prev_bal = _finite(prev_acct.get('last_balance'), None) if prev_acct.get('last_balance') is not None else None
        prev_ts = _finite(prev_acct.get('last_ts'), None) if prev_acct.get('last_ts') is not None else None

        if bal is not None and prev_bal is not None and prev_ts is not None and ts > prev_ts and tracked:
            acct_dt = ts - prev_ts
            dB = prev_bal - bal
            sum_r = sum(effective_rates.values())
            max_plausible = max(50.0, max(sum_r, rate_total) * (acct_dt / 3600.0) * 3.0 + 2.0)
            if 0.0 < dB <= max_plausible:
                external_exists = asg_count is not None and asg_count > len(tracked)
                if not external_exists:
                    if sum_r > 0:
                        for s in tracked:
                            share = dB * (effective_rates[s['scope']] / sum_r)
                            s['session_cu_allocated'] = max(0.0, _finite(s.get('session_cu_allocated'), 0.0)) + share
                    else:
                        share = dB / len(tracked)
                        for s in tracked:
                            s['session_cu_allocated'] = max(0.0, _finite(s.get('session_cu_allocated'), 0.0)) + share
                else:
                    # External notebook is active on the same account: bound tracked share by rate * dt
                    caps = {s['scope']: max(0.0, effective_rates[s['scope']] * (acct_dt / 3600.0)) for s in tracked}
                    cap_sum = sum(caps.values())
                    scale = min(1.0, dB / cap_sum) if cap_sum > 0 else 0.0
                    for s in tracked:
                        share = caps[s['scope']] * scale
                        s['session_cu_allocated'] = max(0.0, _finite(s.get('session_cu_allocated'), 0.0)) + share

        if bal is not None:
            accounts[aid] = {
                'last_balance': bal,
                'last_ts': ts,
                'consumption_rate': rate_total,
                'assignments_count': asg_count,
            }
        self._persist()

    def scope_metrics(self, scope: str, *, now: float | None = None) -> dict:
        s = self._validate_scope(scope)
        st = self._scope_state(s)
        ts = float(now if now is not None else time.time())
        act = st.get('active_session')
        completed_cu = max(0.0, _finite(st.get('total_cu_used'), 0.0))
        completed_uptime = max(0.0, _finite(st.get('total_uptime_seconds'), 0.0))
        session_count = int(st.get('session_count') or 0)

        if not isinstance(act, dict):
            return {
                'scope': s,
                'label': SCOPE_LABELS[s],
                'active': False,
                'endpoint': None,
                'account_id': None,
                'gpu': None,
                'model': None,
                'rate_hourly': 0.0,
                'rate_source': None,
                'session_cu_actual': None,
                'session_cu_allocated': None,
                'session_cu_estimated': None,
                'session_cu_used': None,
                'session_uptime_seconds': 0.0,
                'total_cu_used': round(completed_cu, 3),
                'completed_cu_used': round(completed_cu, 3),
                'total_uptime_seconds': round(completed_uptime, 1),
                'session_count': session_count,
                'shared_account': False,
                'history': list(st.get('history') or []),
            }

        aid = act.get('account_id')
        other_scope = 'llm' if s == 'image' else 'image'
        other_act = self._scope_state(other_scope).get('active_session')
        shared_account = bool(isinstance(other_act, dict) and other_act.get('account_id') == aid)

        started = _finite(act.get('started_at'), ts)
        last_tick = _finite(act.get('last_tick_ts'), started)
        rate = max(0.0, _finite(act.get('rate_hourly'), 0.0))
        dt = max(0.0, ts - last_tick)
        allocated = max(0.0, _finite(act.get('session_cu_allocated'), 0.0))
        estimated = max(0.0, _finite(act.get('session_cu_estimated'), 0.0))
        if dt > 0 and rate > 0 and act.get('endpoint'):
            estimated += rate * (dt / 3600.0)
        used = round(max(allocated, estimated), 3)
        uptime = max(0.0, ts - started) if act.get('endpoint') else 0.0

        return {
            'scope': s,
            'label': SCOPE_LABELS[s],
            'active': True,
            'endpoint': act.get('endpoint'),
            'account_id': aid,
            'gpu': act.get('gpu'),
            'model': act.get('model'),
            'rate_hourly': round(rate, 3),
            'rate_source': act.get('rate_source'),
            'session_cu_actual': round(allocated, 3),
            'session_cu_allocated': round(allocated, 3),
            'session_cu_estimated': round(estimated, 3),
            'session_cu_used': used,
            'session_uptime_seconds': round(uptime, 1),
            'total_cu_used': round(completed_cu + used, 3),
            'completed_cu_used': round(completed_cu, 3),
            'total_uptime_seconds': round(completed_uptime + uptime, 1),
            'session_count': session_count,
            'shared_account': shared_account,
            'history': list(st.get('history') or []),
        }

    def _scope_daily_completed_cu(self, scope: str, day_key: str) -> float:
        st = self._scope_state(scope)
        daily_totals = st.get('daily_totals') if isinstance(st.get('daily_totals'), dict) else {}
        recorded = max(0.0, _finite(daily_totals.get(day_key), 0.0) or 0.0)
        hist_sum = 0.0
        for rec in st.get('history') or []:
            if not isinstance(rec, dict):
                continue
            ref_ts = _finite(rec.get('ended_at'), None)
            if ref_ts is None:
                ref_ts = _finite(rec.get('started_at'), None)
            if ref_ts is not None and utc_day_key(ref_ts) == day_key:
                hist_sum += max(0.0, _finite(rec.get('cu_used'), 0.0) or 0.0)
        return round(max(recorded, hist_sum), 3)

    def get_budget_config(self) -> dict:
        raw = self.data.get('budget')
        try:
            return normalize_budget_config(None, raw if isinstance(raw, dict) else DEFAULT_BUDGET_CONFIG)
        except ValueError:
            return dict(DEFAULT_BUDGET_CONFIG)

    def update_budget(self, patch: dict, *, now: float | None = None) -> dict:
        current = self.get_budget_config()
        updated = normalize_budget_config(patch, current)
        self.data['budget'] = updated
        self._persist()
        return self.budget_status(now=now)

    def budget_status(self, *, now: float | None = None) -> dict:
        ts = float(now if now is not None else time.time())
        day_key = utc_day_key(ts)
        session_used = 0.0
        daily_used = 0.0
        for sc in VALID_SCOPES:
            m = self.scope_metrics(sc, now=ts)
            active_cu = max(0.0, _finite(m.get('session_cu_used'), 0.0) or 0.0) if m.get('active') else 0.0
            session_used += active_cu
            daily_used += self._scope_daily_completed_cu(sc, day_key) + active_cu
        return evaluate_cu_budget(
            self.get_budget_config(),
            session_used_cu=session_used,
            daily_used_cu=daily_used,
            day=day_key,
        )

    def should_block_new_jobs(self, *, now: float | None = None) -> tuple[bool, dict]:
        st = self.budget_status(now=now)
        blocked = bool(st['enabled'] and st['status'] == 'exceeded' and st['action'] in ('block_new_jobs', 'auto_stop'))
        return blocked, st

    def should_auto_stop(self, *, now: float | None = None) -> tuple[bool, dict]:
        st = self.budget_status(now=now)
        trigger = bool(st['enabled'] and st['status'] == 'exceeded' and st['action'] == 'auto_stop')
        return trigger, st

    def summary(self, *, now: float | None = None, account_id: str | None = None) -> dict:
        ts = float(now if now is not None else time.time())
        scopes = {sc: self.scope_metrics(sc, now=ts) for sc in VALID_SCOPES}
        accounts = self.data.get('accounts') or {}
        acct_snapshot = dict(accounts.get(account_id)) if account_id and isinstance(accounts.get(account_id), dict) else None
        return {
            'scopes': scopes,
            'learned_gpu_rates': dict(self.data.get('learned_gpu_rates') or {}),
            'accounts': {k: dict(v) for k, v in accounts.items() if isinstance(v, dict)},
            'active_account_snapshot': acct_snapshot,
            'combined_total_cu_used': round(sum(scopes[sc]['total_cu_used'] for sc in VALID_SCOPES), 3),
            'budget': self.budget_status(now=ts),
        }

    def reset_totals(self, scope: str | None = None) -> dict:
        targets = [self._validate_scope(scope)] if scope else list(VALID_SCOPES)
        for sc in targets:
            st = self._scope_state(sc)
            st['total_cu_used'] = 0.0
            st['total_uptime_seconds'] = 0.0
            st['session_count'] = 0
            st['history'] = []
            st['daily_totals'] = {}
        self._persist()
        return self.summary()
