import { useCallback, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';

// ---- API helpers -----------------------------------------------------------
async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!r.ok) {
    let detail = `HTTP ${r.status}`;
    try {
      const body = await r.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      /* keep status text */
    }
    throw new Error(detail);
  }
  return r.json();
}

type Employee = { badge_id: string; name: string; role?: string };
type WcRow = {
  id: string;
  name: string;
  queued_ops: number;
  active_jobs: number;
  next_start: string | null;
};
type DispatchRow = {
  position: number;
  operation_id: string;
  order_id: string;
  description: string;
  item_no: string;
  item_description: string;
  quantity: number;
  due_date: string | null;
  customers: string[];
  planned_start: string;
  planned_end: string;
  std_minutes: number;
  status: 'pending' | 'running' | 'paused' | 'done';
  qty_good: number;
  qty_scrap: number;
  actual_minutes: number;
  active_badges: string[];
};
type Job = {
  id: string;
  badge_id: string;
  order_id: string;
  operation_id: string;
  work_center_id: string;
  started_ts: string;
};
type Summary = {
  day: string;
  totals: {
    jobs: number;
    open_jobs: number;
    labor_minutes: number;
    qty_good: number;
    qty_scrap: number;
    downtime_minutes: number;
  };
  variances: {
    operation_id: string;
    order_id: string;
    op_description: string;
    std_minutes: number;
    actual_minutes: number;
    variance_minutes: number;
  }[];
  downtime: { id: string; work_center_id: string; reason: string; ts: string; minutes: number }[];
  jobs: {
    id: string;
    badge_id: string;
    order_id: string;
    op_description: string;
    item_no: string;
    started_ts: string;
    ended_ts: string | null;
    minutes: number | null;
    qty_good: number;
    qty_scrap: number;
    complete: boolean;
  }[];
};
type Punch = { id: string; badge_id: string; action: 'in' | 'out'; ts: string; name: string };
type OeeRow = {
  work_center_id: string;
  jobs: number;
  run_minutes: number;
  downtime_minutes: number;
  qty_good: number;
  qty_scrap: number;
  availability: number | null;
  performance: number | null;
  quality: number | null;
  oee: number | null;
};
type ParetoRow = { reason: string; minutes?: number; qty?: number; count: number };
type PostGroup = {
  order_id: string;
  operation_no: string;
  operation_id: string;
  work_center_id: string;
  item_no: string;
  item_description: string;
  qty_good: number;
  qty_scrap: number;
  run_minutes: number;
  job_ids: string[];
  badges: string[];
};
type Analytics = {
  from_day: string;
  to_day: string;
  days: number;
  oee: OeeRow[];
  downtime_pareto: ParetoRow[];
  scrap_pareto: ParetoRow[];
  trend: { day: string; jobs: number; qty_good: number; qty_scrap: number; labor_minutes: number; downtime_minutes: number }[];
};

const fmtTime = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '—';
const fmtClock = (iso: string) =>
  new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });

const DOWNTIME_REASONS = ['Mold change', 'Machine down', 'No material', 'Setup issue', 'Quality hold', 'No operator', 'Other'];
const SCRAP_REASONS = ['Setup scrap', 'Material defect', 'Machine fault', 'Operator error', 'Mold / tooling', 'Other'];

// ---- App -------------------------------------------------------------------
export default function FloorApp() {
  const [badge, setBadge] = useState<string>(() => localStorage.getItem('floor.badge') || '');
  const [badgeName, setBadgeName] = useState<string>(() => localStorage.getItem('floor.badgeName') || '');
  const [role, setRole] = useState<string>(() => localStorage.getItem('floor.role') || 'operator');
  const [wc, setWc] = useState<string>(() => localStorage.getItem('floor.wc') || '');
  const [view, setView] = useState<'dispatch' | 'supervisor'>('dispatch');
  const [clockedIn, setClockedIn] = useState<boolean | null>(null);
  const [myJob, setMyJob] = useState<Job | null>(null);
  const [rows, setRows] = useState<DispatchRow[]>([]);
  const [wcs, setWcs] = useState<WcRow[]>([]);
  const [error, setError] = useState('');
  const [toast, setToast] = useState('');
  const [pickBadge, setPickBadge] = useState(!badge);
  const [pickWc, setPickWc] = useState(false);
  const [stopRow, setStopRow] = useState<DispatchRow | null>(null);
  const [showDowntime, setShowDowntime] = useState(false);

  const flash = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(''), 3500);
  };

  const refresh = useCallback(async () => {
    try {
      const w = await api<{ work_centers: WcRow[] }>('/api/floor/workcenters');
      setWcs(w.work_centers);
      if (wc) {
        const d = await api<{ operations: DispatchRow[] }>(`/api/floor/dispatch/${encodeURIComponent(wc)}?limit=40`);
        setRows(d.operations);
      }
      setError('');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
    if (badge) {
      try {
        const st = await api<{ clocked_in: boolean }>(`/api/floor/clock/${encodeURIComponent(badge)}`);
        setClockedIn(st.clocked_in);
        const act = await api<{ jobs: Job[] }>('/api/floor/jobs/active');
        setMyJob(act.jobs.find((j) => j.badge_id === badge) || null);
      } catch {
        /* non-fatal */
      }
    }
  }, [wc, badge]);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 20000);
    return () => clearInterval(t);
  }, [refresh]);

  const chooseBadge = (e: Employee) => {
    setBadge(e.badge_id);
    setBadgeName(e.name);
    setRole(e.role || 'operator');
    localStorage.setItem('floor.badge', e.badge_id);
    localStorage.setItem('floor.badgeName', e.name);
    localStorage.setItem('floor.role', e.role || 'operator');
    setPickBadge(false);
    refresh();
  };

  // ---- barcode wedge support: fast keystrokes ending in Enter, anywhere
  // outside an input, are treated as a scan (badge or production order no.)
  const [scanHit, setScanHit] = useState('');
  const scanBuf = useRef('');
  const scanTs = useRef(0);
  const handleScan = useCallback(
    async (code: string) => {
      const c = code.trim().toUpperCase();
      if (!c) return;
      try {
        const r = await api<{ employees: Employee[] }>('/api/floor/employees');
        const emp = r.employees.find((e) => e.badge_id.toUpperCase() === c);
        if (emp) {
          chooseBadge(emp);
          flash(`Badge scan · ${emp.name}`);
          return;
        }
      } catch {
        /* employees unavailable — fall through to order lookup */
      }
      const row = rows.find((x) => x.order_id.toUpperCase() === c);
      if (row) {
        setScanHit(row.operation_id);
        setTimeout(() => setScanHit(''), 5000);
        document
          .getElementById(`op-${row.operation_id}`)
          ?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        flash(`Order ${row.order_id} · position ${row.position} at ${wc}`);
      } else {
        flash(`No match for scan "${c}"${wc ? ` at ${wc}` : ''}`);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [rows, wc],
  );
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT')) return;
      const now = Date.now();
      if (now - scanTs.current > 250) scanBuf.current = '';
      scanTs.current = now;
      if (e.key === 'Enter') {
        const code = scanBuf.current;
        scanBuf.current = '';
        if (code.length >= 3) handleScan(code);
      } else if (e.key.length === 1) {
        scanBuf.current += e.key;
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [handleScan]);

  const doClock = async (action: 'in' | 'out') => {
    try {
      await api('/api/floor/clock', { method: 'POST', body: JSON.stringify({ badge_id: badge, action }) });
      setClockedIn(action === 'in');
      flash(action === 'in' ? `Clocked in · ${badgeName}` : `Clocked out · ${badgeName}`);
    } catch (e) {
      flash(e instanceof Error ? e.message : String(e));
    }
  };

  const startJob = async (row: DispatchRow) => {
    if (!badge) {
      setPickBadge(true);
      return;
    }
    try {
      await api('/api/floor/jobs/start', {
        method: 'POST',
        body: JSON.stringify({
          badge_id: badge,
          order_id: row.order_id,
          operation_id: row.operation_id,
          work_center_id: wc,
        }),
      });
      flash(`Started ${row.order_id} · ${row.description || row.item_no}`);
      refresh();
    } catch (e) {
      flash(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="floor">
      <header className="fl-top">
        <div className="fl-brand">
          <img src="/takt.svg" alt="" />
          <span>Takt Floor</span>
        </div>
        <button className="fl-chip fl-wc" onClick={() => setPickWc(true)}>
          {wc || 'Pick work center'}
        </button>
        {wc && (
          <button
            className="fl-chip"
            title="Open a printable run sequence for this work center"
            onClick={() => window.open(`/print/schedule?work_center=${encodeURIComponent(wc)}`, '_blank')}
          >
            🖨 Print
          </button>
        )}
        <div className="fl-spacer" />
        {role === 'supervisor' && (
          <button
            className={`fl-chip fl-view ${view === 'supervisor' ? 'on' : ''}`}
            onClick={() => setView(view === 'dispatch' ? 'supervisor' : 'dispatch')}
          >
            {view === 'dispatch' ? 'Supervisor' : 'Dispatch'}
          </button>
        )}
        <button className="fl-chip fl-badge" onClick={() => setPickBadge(true)}>
          {badgeName || 'Who are you?'}
        </button>
        {badge && clockedIn !== null && (
          <button className={`fl-chip fl-clock ${clockedIn ? 'in' : ''}`} onClick={() => doClock(clockedIn ? 'out' : 'in')}>
            {clockedIn ? 'Clock out' : 'Clock in'}
          </button>
        )}
      </header>

      {toast && <div className="fl-toast">{toast}</div>}
      {error && <div className="fl-error">{error}</div>}

      {myJob && (
        <div className="fl-myjob">
          <span>
            Working on <b>{myJob.order_id}</b> at {myJob.work_center_id} since {fmtClock(myJob.started_ts)}
          </span>
          <button
            className="fl-btn stop"
            onClick={() => {
              const r = rows.find((x) => x.operation_id === myJob.operation_id);
              setStopRow(
                r || {
                  position: 0,
                  operation_id: myJob.operation_id,
                  order_id: myJob.order_id,
                  description: '',
                  item_no: '',
                  item_description: '',
                  quantity: 0,
                  due_date: null,
                  customers: [],
                  planned_start: '',
                  planned_end: '',
                  std_minutes: 0,
                  status: 'running',
                  qty_good: 0,
                  qty_scrap: 0,
                  actual_minutes: 0,
                  active_badges: [badge],
                },
              );
            }}
          >
            Stop / report
          </button>
        </div>
      )}

      {view === 'dispatch' || role !== 'supervisor' ? (
        <main className="fl-list">
          {!wc && <div className="fl-empty">Pick a work center to see its run sequence.</div>}
          {wc && rows.length === 0 && !error && <div className="fl-empty">Nothing scheduled at {wc}.</div>}
          {rows.map((r) => (
            <div key={r.operation_id} id={`op-${r.operation_id}`} className={`fl-card st-${r.status}${scanHit === r.operation_id ? ' scanned' : ''}`}>
              <div className="fl-pos">{r.position}</div>
              <div className="fl-main">
                <div className="fl-line1">
                  <b>{r.order_id}</b>
                  <span className="fl-item">{r.item_no}</span>
                  <span className={`fl-status st-${r.status}`}>{r.status}</span>
                </div>
                <div className="fl-desc">{r.description || r.item_description}</div>
                <div className="fl-meta">
                  <span>Qty {r.quantity}</span>
                  <span>Plan {fmtTime(r.planned_start)} → {fmtTime(r.planned_end)}</span>
                  <span>Std {Math.round(r.std_minutes)} min</span>
                  {r.customers.length > 0 && <span>{r.customers.join(', ')}</span>}
                  {r.qty_good + r.qty_scrap > 0 && (
                    <span>
                      Done {r.qty_good}{r.qty_scrap > 0 ? ` · scrap ${r.qty_scrap}` : ''}
                    </span>
                  )}
                  {r.active_badges.length > 0 && <span>Running: {r.active_badges.join(', ')}</span>}
                </div>
              </div>
              <div className="fl-actions">
                {r.status !== 'done' && r.active_badges.length === 0 && !myJob && (
                  <button className="fl-btn start" onClick={() => startJob(r)}>Start</button>
                )}
                {r.active_badges.includes(badge) && (
                  <button className="fl-btn stop" onClick={() => setStopRow(r)}>Stop</button>
                )}
              </div>
            </div>
          ))}
          {wc && (
            <button className="fl-downtime" onClick={() => setShowDowntime(true)}>
              ⚠ Report downtime at {wc}
            </button>
          )}
        </main>
      ) : (
        <SupervisorView badge={badge} flash={flash} />
      )}

      {pickBadge && (
        <BadgeModal
          viewerBadge={badge}
          viewerRole={role}
          onPick={chooseBadge}
          onClose={() => badge && setPickBadge(false)}
          flash={flash}
        />
      )}
      {pickWc && (
        <Modal title="Pick your work center" onClose={() => setPickWc(false)}>
          <div className="fl-grid">
            {wcs.map((w) => (
              <button
                key={w.id}
                className={`fl-tile ${w.id === wc ? 'sel' : ''}`}
                onClick={() => {
                  setWc(w.id);
                  localStorage.setItem('floor.wc', w.id);
                  setPickWc(false);
                }}
              >
                <b>{w.name}</b>
                <span>{w.queued_ops} queued{w.active_jobs ? ` · ${w.active_jobs} running` : ''}</span>
              </button>
            ))}
            {wcs.length === 0 && <div className="fl-empty">No schedule loaded yet.</div>}
          </div>
        </Modal>
      )}
      {stopRow && (
        <StopModal
          row={stopRow}
          jobId={myJob?.id || ''}
          onClose={() => setStopRow(null)}
          onDone={(msg) => {
            setStopRow(null);
            flash(msg);
            refresh();
          }}
        />
      )}
      {showDowntime && (
        <DowntimeModal
          wc={wc}
          badge={badge}
          onClose={() => setShowDowntime(false)}
          onDone={(msg) => {
            setShowDowntime(false);
            flash(msg);
          }}
        />
      )}
    </div>
  );
}

// ---- Modals ----------------------------------------------------------------
function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div className="fl-overlay" onClick={onClose}>
      <div className="fl-modal" onClick={(e) => e.stopPropagation()}>
        <div className="fl-modal-head">
          <h2>{title}</h2>
          <button className="fl-x" onClick={onClose}>✕</button>
        </div>
        {children}
      </div>
    </div>
  );
}

function BadgeModal({
  viewerBadge,
  viewerRole,
  onPick,
  onClose,
  flash,
}: {
  viewerBadge: string;
  viewerRole: string;
  onPick: (e: Employee) => void;
  onClose: () => void;
  flash: (m: string) => void;
}) {
  const [emps, setEmps] = useState<Employee[]>([]);
  const [newBadge, setNewBadge] = useState('');
  const [newName, setNewName] = useState('');
  const [newSupervisor, setNewSupervisor] = useState(false);
  const load = () =>
    api<{ employees: Employee[] }>('/api/floor/employees').then((r) => setEmps(r.employees)).catch(() => {});
  useEffect(() => {
    load();
  }, []);
  // first badge ever registered can self-declare supervisor (bootstrap); after that it's supervisor-only
  const canGrantRole = viewerRole === 'supervisor' || !emps.some((e) => e.role === 'supervisor');
  const register = async () => {
    try {
      const e = await api<Employee>('/api/floor/employees', {
        method: 'POST',
        body: JSON.stringify({
          badge_id: newBadge,
          name: newName,
          role: canGrantRole && newSupervisor ? 'supervisor' : 'operator',
        }),
      });
      onPick(e);
    } catch (err) {
      flash(err instanceof Error ? err.message : String(err));
    }
  };
  const deactivate = async (e: Employee) => {
    if (!window.confirm(`Deactivate badge ${e.badge_id} (${e.name})?`)) return;
    try {
      await api(`/api/floor/employees/${encodeURIComponent(e.badge_id)}?by=${encodeURIComponent(viewerBadge)}`, {
        method: 'DELETE',
      });
      flash(`Badge ${e.badge_id} deactivated`);
      load();
    } catch (err) {
      flash(err instanceof Error ? err.message : String(err));
    }
  };
  return (
    <Modal title="Who are you?" onClose={onClose}>
      <div className="fl-grid">
        {emps.map((e) => (
          <div key={e.badge_id} className="fl-tile-wrap">
            <button className="fl-tile" onClick={() => onPick(e)}>
              <b>{e.name}</b>
              <span>
                {e.badge_id}
                {e.role === 'supervisor' ? ' · supervisor' : ''}
              </span>
            </button>
            {viewerRole === 'supervisor' && e.badge_id !== viewerBadge && (
              <button className="fl-void fl-tile-x" title="Deactivate badge" onClick={() => deactivate(e)}>
                ✕
              </button>
            )}
          </div>
        ))}
      </div>
      <div className="fl-register">
        <input placeholder="Badge #" value={newBadge} onChange={(e) => setNewBadge(e.target.value)} />
        <input placeholder="Name" value={newName} onChange={(e) => setNewName(e.target.value)} />
        {canGrantRole && (
          <label className="fl-check">
            <input type="checkbox" checked={newSupervisor} onChange={(e) => setNewSupervisor(e.target.checked)} />
            Supervisor
          </label>
        )}
        <button className="fl-btn start" disabled={!newBadge.trim() || !newName.trim()} onClick={register}>
          Add
        </button>
      </div>
    </Modal>
  );
}

function StopModal({
  row,
  jobId,
  onClose,
  onDone,
}: {
  row: DispatchRow;
  jobId: string;
  onClose: () => void;
  onDone: (msg: string) => void;
}) {
  const [good, setGood] = useState('');
  const [scrap, setScrap] = useState('');
  const [reason, setReason] = useState('');
  const [complete, setComplete] = useState(false);
  const scrapQty = parseFloat(scrap) || 0;
  const submit = async () => {
    try {
      await api('/api/floor/jobs/stop', {
        method: 'POST',
        body: JSON.stringify({
          job_id: jobId,
          qty_good: parseFloat(good) || 0,
          qty_scrap: scrapQty,
          scrap_reason: reason,
          complete,
        }),
      });
      onDone(`Reported ${row.order_id}: ${good || 0} good${scrapQty ? `, ${scrapQty} scrap` : ''}${complete ? ' · op complete' : ''}`);
    } catch (e) {
      onDone(e instanceof Error ? e.message : String(e));
    }
  };
  return (
    <Modal title={`Report ${row.order_id}`} onClose={onClose}>
      <div className="fl-form">
        <label>
          Good qty
          <input type="number" inputMode="decimal" value={good} onChange={(e) => setGood(e.target.value)} autoFocus />
        </label>
        <label>
          Scrap qty
          <input type="number" inputMode="decimal" value={scrap} onChange={(e) => setScrap(e.target.value)} />
        </label>
        {scrapQty > 0 && (
          <div className="fl-reasons">
            {SCRAP_REASONS.map((r) => (
              <button key={r} className={`fl-chip ${reason === r ? 'on' : ''}`} onClick={() => setReason(r)}>
                {r}
              </button>
            ))}
          </div>
        )}
        <label className="fl-check">
          <input type="checkbox" checked={complete} onChange={(e) => setComplete(e.target.checked)} />
          Operation complete
        </label>
        <button className="fl-btn stop big" disabled={scrapQty > 0 && !reason} onClick={submit}>
          Stop &amp; report
        </button>
      </div>
    </Modal>
  );
}

function DowntimeModal({
  wc,
  badge,
  onClose,
  onDone,
}: {
  wc: string;
  badge: string;
  onClose: () => void;
  onDone: (msg: string) => void;
}) {
  const [reason, setReason] = useState('');
  const [minutes, setMinutes] = useState('');
  const submit = async () => {
    try {
      await api('/api/floor/downtime', {
        method: 'POST',
        body: JSON.stringify({ work_center_id: wc, reason, minutes: parseFloat(minutes) || 0, badge_id: badge }),
      });
      onDone(`Downtime logged: ${reason} · ${minutes} min`);
    } catch (e) {
      onDone(e instanceof Error ? e.message : String(e));
    }
  };
  return (
    <Modal title={`Downtime at ${wc}`} onClose={onClose}>
      <div className="fl-form">
        <div className="fl-reasons">
          {DOWNTIME_REASONS.map((r) => (
            <button key={r} className={`fl-chip ${reason === r ? 'on' : ''}`} onClick={() => setReason(r)}>
              {r}
            </button>
          ))}
        </div>
        <label>
          Minutes
          <input type="number" inputMode="numeric" value={minutes} onChange={(e) => setMinutes(e.target.value)} />
        </label>
        <button className="fl-btn stop big" disabled={!reason || !(parseFloat(minutes) > 0)} onClick={submit}>
          Log downtime
        </button>
      </div>
    </Modal>
  );
}

function SupervisorView({ badge, flash }: { badge: string; flash: (m: string) => void }) {
  const [tab, setTab] = useState<'today' | 'analytics' | 'post'>('today');
  const [day, setDay] = useState<string>(() => new Date().toISOString().slice(0, 10));
  const [summary, setSummary] = useState<Summary | null>(null);
  const [punches, setPunches] = useState<Punch[]>([]);
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  const [days, setDays] = useState(14);

  const load = useCallback(async () => {
    try {
      setSummary(await api<Summary>(`/api/floor/summary?day=${day}`));
      const p = await api<{ punches: Punch[] }>(`/api/floor/punches?day=${day}`);
      setPunches(p.punches);
    } catch {
      setSummary(null);
      setPunches([]);
    }
  }, [day]);

  useEffect(() => {
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [load]);

  useEffect(() => {
    if (tab !== 'analytics') return;
    api<Analytics>(`/api/floor/analytics?days=${days}`).then(setAnalytics).catch(() => setAnalytics(null));
  }, [tab, days]);

  const voidRec = async (kind: 'job' | 'clock' | 'downtime', id: string, label: string) => {
    if (!window.confirm(`Void this ${label}? This cannot be undone.`)) return;
    try {
      await api('/api/floor/void', { method: 'POST', body: JSON.stringify({ kind, id, badge_id: badge }) });
      flash(`${label} voided`);
      load();
    } catch (e) {
      flash(e instanceof Error ? e.message : String(e));
    }
  };

  const pct = (v: number | null) => (v == null ? '—' : `${Math.round(v * 100)}%`);

  return (
    <main className="fl-sup">
      <div className="fl-subtabs">
        <button className={`fl-chip ${tab === 'today' ? 'on' : ''}`} onClick={() => setTab('today')}>Day review</button>
        <button className={`fl-chip ${tab === 'analytics' ? 'on' : ''}`} onClick={() => setTab('analytics')}>Analytics</button>
        <button className={`fl-chip ${tab === 'post' ? 'on' : ''}`} onClick={() => setTab('post')}>Post to BC</button>
        {tab === 'today' && (
          <input
            type="date"
            className="fl-date"
            value={day}
            max={new Date().toISOString().slice(0, 10)}
            onChange={(e) => e.target.value && setDay(e.target.value)}
          />
        )}
        {tab === 'analytics' && (
          <select className="fl-date" value={days} onChange={(e) => setDays(parseInt(e.target.value, 10))}>
            <option value={7}>Last 7 days</option>
            <option value={14}>Last 14 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </select>
        )}
      </div>

      {tab === 'post' ? (
        <PostToBcView badge={badge} flash={flash} />
      ) : tab === 'analytics' ? (
        <AnalyticsView data={analytics} pct={pct} />
      ) : !summary ? (
        <div className="fl-empty">Loading floor data…</div>
      ) : (
        <>
          <div className="fl-kpis">
            <div className="fl-kpi"><b>{summary.totals.jobs}</b><span>jobs</span></div>
            <div className="fl-kpi"><b>{summary.totals.open_jobs}</b><span>running now</span></div>
            <div className="fl-kpi"><b>{(summary.totals.labor_minutes / 60).toFixed(1)}h</b><span>labor</span></div>
            <div className="fl-kpi"><b>{summary.totals.qty_good}</b><span>good</span></div>
            <div className="fl-kpi warn"><b>{summary.totals.qty_scrap}</b><span>scrap</span></div>
            <div className="fl-kpi warn"><b>{Math.round(summary.totals.downtime_minutes)}m</b><span>downtime</span></div>
          </div>

          <h3>Actual vs standard (completed ops)</h3>
          {summary.variances.length === 0 ? (
            <div className="fl-empty">No completed ops with standards on {summary.day}.</div>
          ) : (
            <table className="fl-table">
              <thead>
                <tr><th>Order</th><th>Operation</th><th>Std min</th><th>Actual</th><th>Δ</th></tr>
              </thead>
              <tbody>
                {summary.variances.map((v) => (
                  <tr key={v.operation_id}>
                    <td>{v.order_id}</td>
                    <td>{v.op_description}</td>
                    <td>{v.std_minutes}</td>
                    <td>{v.actual_minutes}</td>
                    <td className={v.variance_minutes > 0 ? 'bad' : 'good'}>
                      {v.variance_minutes > 0 ? '+' : ''}{v.variance_minutes}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <h3>Jobs</h3>
          <table className="fl-table">
            <thead>
              <tr><th>Badge</th><th>Order</th><th>Op</th><th>Start</th><th>End</th><th>Min</th><th>Good</th><th>Scrap</th><th /></tr>
            </thead>
            <tbody>
              {summary.jobs.map((j) => (
                <tr key={j.id}>
                  <td>{j.badge_id}</td>
                  <td>{j.order_id}</td>
                  <td>{j.op_description || j.item_no}</td>
                  <td>{fmtClock(j.started_ts)}</td>
                  <td>{j.ended_ts ? fmtClock(j.ended_ts) : 'running'}</td>
                  <td>{j.minutes ?? '—'}</td>
                  <td>{j.qty_good}</td>
                  <td>{j.qty_scrap}</td>
                  <td>
                    <button className="fl-void" title="Void job" onClick={() => voidRec('job', j.id, 'job')}>✕</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <h3>Time clock</h3>
          {punches.length === 0 ? (
            <div className="fl-empty">No punches on {day}.</div>
          ) : (
            <table className="fl-table">
              <thead><tr><th>Badge</th><th>Name</th><th>Punch</th><th>When</th><th /></tr></thead>
              <tbody>
                {punches.map((p) => (
                  <tr key={p.id}>
                    <td>{p.badge_id}</td>
                    <td>{p.name}</td>
                    <td className={p.action === 'in' ? 'good' : ''}>{p.action}</td>
                    <td>{fmtClock(p.ts)}</td>
                    <td>
                      <button className="fl-void" title="Void punch" onClick={() => voidRec('clock', p.id, 'punch')}>✕</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {summary.downtime.length > 0 && (
            <>
              <h3>Downtime</h3>
              <table className="fl-table">
                <thead><tr><th>WC</th><th>Reason</th><th>When</th><th>Min</th><th /></tr></thead>
                <tbody>
                  {summary.downtime.map((d) => (
                    <tr key={d.id}>
                      <td>{d.work_center_id}</td>
                      <td>{d.reason}</td>
                      <td>{fmtClock(d.ts)}</td>
                      <td>{d.minutes}</td>
                      <td>
                        <button className="fl-void" title="Void downtime" onClick={() => voidRec('downtime', d.id, 'downtime entry')}>✕</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </>
      )}
    </main>
  );
}

function PostToBcView({ badge, flash }: { badge: string; flash: (m: string) => void }) {
  const [groups, setGroups] = useState<PostGroup[] | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<{ groups: PostGroup[] }>('/api/floor/postable').then((r) => setGroups(r.groups)).catch(() => setGroups([]));
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  const post = async (jobIds: string[], label: string) => {
    if (!window.confirm(`Post ${label} to Business Central as output journal(s)?`)) return;
    setBusy(true);
    try {
      const r = await api<{ results: { order_id: string; sent: boolean; response: string }[]; jobs_marked_posted: number }>(
        '/api/floor/post-output',
        { method: 'POST', body: JSON.stringify({ badge_id: badge, job_ids: jobIds }) },
      );
      const failed = r.results.filter((x) => !x.sent);
      flash(
        failed.length
          ? `Posted ${r.results.length - failed.length}, failed ${failed.length}: ${failed[0].response.slice(0, 120)}`
          : `Posted ${r.results.length} output line(s) to BC`,
      );
      load();
    } catch (e) {
      flash(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  if (groups === null) return <div className="fl-empty">Loading postable output…</div>;
  if (groups.length === 0)
    return <div className="fl-empty">Nothing to post — completed jobs with quantities will queue here.</div>;
  const totalGood = groups.reduce((a, g) => a + g.qty_good, 0);
  const totalScrap = groups.reduce((a, g) => a + g.qty_scrap, 0);
  return (
    <>
      <div className="fl-kpis">
        <div className="fl-kpi"><b>{groups.length}</b><span>order·ops queued</span></div>
        <div className="fl-kpi"><b>{totalGood}</b><span>good to post</span></div>
        <div className="fl-kpi warn"><b>{totalScrap}</b><span>scrap to post</span></div>
      </div>
      <button className="fl-btn start big" disabled={busy} onClick={() => post([], 'ALL queued output')}>
        {busy ? 'Posting…' : 'Post all to BC'}
      </button>
      <table className="fl-table">
        <thead>
          <tr><th>Order</th><th>Op</th><th>Item</th><th>WC</th><th>Good</th><th>Scrap</th><th>Min</th><th>Badges</th><th /></tr>
        </thead>
        <tbody>
          {groups.map((g) => (
            <tr key={`${g.order_id}:${g.operation_no}`}>
              <td>{g.order_id}</td>
              <td>{g.operation_no}</td>
              <td>{g.item_no}</td>
              <td>{g.work_center_id}</td>
              <td>{g.qty_good}</td>
              <td className={g.qty_scrap > 0 ? 'bad' : ''}>{g.qty_scrap}</td>
              <td>{Math.round(g.run_minutes)}</td>
              <td>{g.badges.join(', ')}</td>
              <td>
                <button className="fl-void" title="Post this line" disabled={busy}
                  onClick={() => post(g.job_ids, `${g.order_id} op ${g.operation_no}`)}>
                  ⇧
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="fl-empty">Quantities post as BC output journal lines (validated, not backflushed). Times stay on standards.</div>
    </>
  );
}

function AnalyticsView({ data, pct }: { data: Analytics | null; pct: (v: number | null) => string }) {
  if (!data) return <div className="fl-empty">Loading analytics…</div>;
  const maxDt = Math.max(1, ...data.downtime_pareto.map((r) => r.minutes || 0));
  const maxScrap = Math.max(1, ...data.scrap_pareto.map((r) => r.qty || 0));
  const activeTrend = data.trend.filter((t) => t.jobs > 0 || t.downtime_minutes > 0);
  return (
    <>
      <h3>OEE by work center · {data.from_day} → {data.to_day}</h3>
      {data.oee.length === 0 ? (
        <div className="fl-empty">No completed floor data in this window yet.</div>
      ) : (
        <table className="fl-table">
          <thead>
            <tr>
              <th>Work center</th><th>Jobs</th><th>Run min</th><th>Down min</th>
              <th>Availability</th><th>Performance</th><th>Quality</th><th>OEE</th>
            </tr>
          </thead>
          <tbody>
            {data.oee.map((w) => (
              <tr key={w.work_center_id}>
                <td>{w.work_center_id}</td>
                <td>{w.jobs}</td>
                <td>{Math.round(w.run_minutes)}</td>
                <td>{Math.round(w.downtime_minutes)}</td>
                <td>{pct(w.availability)}</td>
                <td>{pct(w.performance)}</td>
                <td>{pct(w.quality)}</td>
                <td className={w.oee != null && w.oee < 0.6 ? 'bad' : w.oee != null ? 'good' : ''}>
                  <b>{pct(w.oee)}</b>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h3>Downtime Pareto</h3>
      {data.downtime_pareto.length === 0 ? (
        <div className="fl-empty">No downtime logged.</div>
      ) : (
        <div className="fl-pareto">
          {data.downtime_pareto.map((r) => (
            <div key={r.reason} className="fl-bar-row">
              <span className="fl-bar-label">{r.reason}</span>
              <div className="fl-bar-track">
                <div className="fl-bar dt" style={{ width: `${(100 * (r.minutes || 0)) / maxDt}%` }} />
              </div>
              <span className="fl-bar-val">{Math.round(r.minutes || 0)}m · {r.count}×</span>
            </div>
          ))}
        </div>
      )}

      <h3>Scrap Pareto</h3>
      {data.scrap_pareto.length === 0 ? (
        <div className="fl-empty">No scrap reported.</div>
      ) : (
        <div className="fl-pareto">
          {data.scrap_pareto.map((r) => (
            <div key={r.reason} className="fl-bar-row">
              <span className="fl-bar-label">{r.reason}</span>
              <div className="fl-bar-track">
                <div className="fl-bar scrap" style={{ width: `${(100 * (r.qty || 0)) / maxScrap}%` }} />
              </div>
              <span className="fl-bar-val">{r.qty} pcs · {r.count}×</span>
            </div>
          ))}
        </div>
      )}

      <h3>Daily trend</h3>
      {activeTrend.length === 0 ? (
        <div className="fl-empty">No activity in this window.</div>
      ) : (
        <table className="fl-table">
          <thead>
            <tr><th>Day</th><th>Jobs</th><th>Good</th><th>Scrap</th><th>Labor h</th><th>Downtime m</th></tr>
          </thead>
          <tbody>
            {activeTrend.map((t) => (
              <tr key={t.day}>
                <td>{t.day}</td>
                <td>{t.jobs}</td>
                <td>{t.qty_good}</td>
                <td className={t.qty_scrap > 0 ? 'bad' : ''}>{t.qty_scrap}</td>
                <td>{(t.labor_minutes / 60).toFixed(1)}</td>
                <td>{Math.round(t.downtime_minutes)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
