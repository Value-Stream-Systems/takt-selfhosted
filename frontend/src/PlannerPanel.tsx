import { Fragment, useCallback, useEffect, useState } from 'react';
import { Rich } from './AiPanel';

/** Takt Planner — what to buy, make and move, what to change on the orders that exist,
 *  and what needs a person, most costly first. */

type Peg = {
  kind: string; document_no: string; due: string | null; quantity: number; detail: string;
  amount: number; customer: string; order_no: string;
};
type Impact = {
  orders: number; revenue: number; customers: string[]; production_orders: string[]; first_due: string | null;
};
type Proposal = {
  id: string;
  type: 'prod' | 'purchase' | 'transfer';
  item_no: string;
  description: string;
  quantity: number;
  due_date: string;
  order_date: string;
  vendor_no: string;
  unit_cost: number;
  value: number;
  level: number;
  location: string;
  from_location: string;
  lead_days: number;
  late_days: number;
  expected: string | null;
  pegs: Peg[];
  trace: string[];
  warnings: string[];
  alternatives: string[];
  impact: Impact;
  feasible: boolean | null;
  projected_completion: string | null;
};
type Action = {
  id: string;
  action: 'reschedule' | 'change_qty' | 'reschedule_change' | 'cancel';
  kind: 'purchase' | 'prod_order' | 'transfer';
  document_no: string;
  line_no: number;
  status: string;
  item_no: string;
  description: string;
  location: string;
  vendor_no: string;
  quantity: number;
  new_quantity: number | null;
  due_date: string | null;
  new_due_date: string | null;
  days: number;
  value: number;
  pegs: Peg[];
  trace: string[];
  warnings: string[];
  impact: Impact;
  feasible: boolean | null;
  projected_completion: string | null;
};
type Exception = {
  id: string; kind: string; severity: 'high' | 'medium' | 'low'; item_no: string; description: string;
  location: string; title: string; detail: string; suggestion: string; ref_type: string; ref_id: string;
  document_no: string; days: number; value: number; impact: Impact;
};
type Summary = {
  proposals: number; production: number; purchase: number; transfer: number; value: number;
  with_warnings: number; capacity_infeasible: number; actions: number; reschedule: number;
  change_qty: number; cancel: number; cash_freed: number; exceptions: number; exceptions_high: number;
  overdue: number; orders_at_risk: number; revenue_at_risk: number; generated_at: string; approved: number;
};
type Comparison = {
  baseline: Summary; scenario: Summary; delta: Record<string, number>;
  changes: { id: string; type: string; item_no: string; description: string; quantity: number;
             due_date: string; value: number; change: string }[];
};
type Settings = {
  horizon_days: number; bucket_days: number; forecast_name: string; capacity_check: boolean;
  by_location: boolean | null; dampener_days: number; reschedule_days: number | null; lead_time_basis: string;
};
type Plan = {
  summary: Summary;
  capacity: { checked: number; solver_status?: string; note?: string; started_earlier?: number;
              existing_orders_made_late?: string[] } | null;
  settings: Partial<Settings>;
  by_location: boolean;
  notes: string[];
  proposals: Proposal[];
  actions: Action[];
  exceptions: Exception[];
  work_centers: { id: string; name: string; machines: number }[];
  whatif: { name: string; scenario: string[]; comparison: Comparison } | null;
};
type WhatIf = {
  name: string; scenario: string[]; comparison: Comparison; exceptions: Exception[];
  promises: { item_no: string; quantity: number; due: string | null; on_time: boolean; days_late: number; because: string[] }[];
};
type Preview = { id: string; what: string }[];

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...init });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body?.detail || `HTTP ${r.status}`);
  return body as T;
}

const money = (v: number) =>
  Math.abs(v) >= 1e6 ? `$${(v / 1e6).toFixed(2)}M`
    : Math.abs(v) >= 1000 ? `$${(v / 1000).toFixed(1)}k` : `$${v.toFixed(0)}`;
const qty = (v: number) => v.toLocaleString(undefined, { maximumFractionDigits: 2 });
const day = (iso: string | null) => {
  if (!iso) return '—';
  const d = new Date(`${iso}T00:00:00`);
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
};
const signed = (v: number, fmt: (n: number) => string = String) => (v > 0 ? `+${fmt(v)}` : v < 0 ? `−${fmt(-v)}` : '0');

const DEFAULTS: Settings = {
  horizon_days: 90, bucket_days: 7, forecast_name: '', capacity_check: true,
  by_location: null, dampener_days: 5, reschedule_days: null, lead_time_basis: 'observed',
};

const TYPE_LABEL = { prod: 'Make', purchase: 'Buy', transfer: 'Transfer' } as const;
const KIND_LABEL = { purchase: 'Purchase order', prod_order: 'Production order', transfer: 'Transfer order' } as const;
const EXC_LABEL: Record<string, string> = {
  late: 'Too late to order', stockout: 'Runs out', capacity: 'No capacity', behind: 'Behind schedule', expedite: 'Expedite',
  overdue: 'Overdue', setup: 'Item setup', expiry: 'Expiring stock', unusable: 'Stock on hold',
};

function actionLabel(a: Action): string {
  if (a.action === 'cancel') return 'Call off';
  const move = a.new_due_date ? (a.days < 0 ? 'Move up' : 'Push out') : '';
  const size = a.new_quantity != null && a.action !== 'reschedule' ? 'Reduce' : '';
  return [move, size].filter(Boolean).join(' + ');
}

function holds(im: Impact): string {
  const bits: string[] = [];
  if (im.orders) bits.push(`${im.orders} sales order${im.orders > 1 ? 's' : ''}`);
  if (im.revenue) bits.push(money(im.revenue));
  if (im.production_orders.length) bits.push(`${im.production_orders.length} production order${im.production_orders.length > 1 ? 's' : ''}`);
  return bits.join(' · ');
}

function Why({ trace, pegs, warnings, alternatives, span }: {
  trace: string[]; pegs: Peg[]; warnings: string[]; alternatives?: string[]; span: number;
}) {
  return (
    <tr className="planner-detail">
      <td colSpan={span}>
        <b>Reasoning:</b> {trace.join(' → ') || '—'}
        {pegs.length > 0 && (
          <>
            <br /><b>Serves:</b>{' '}
            {pegs.map((g) =>
              `${g.kind} ${g.document_no || ''} ${qty(g.quantity)}${g.due ? ` due ${day(g.due)}` : ''}`
              + `${g.detail ? ` (${g.detail})` : ''}${g.amount ? ` ${money(g.amount)}` : ''}`).join(' · ')}
          </>
        )}
        {alternatives && alternatives.length > 0 && (
          <><br /><b>Instead:</b> {alternatives.join(' · ')}</>
        )}
        {warnings.length > 0 && (
          <><br /><b className="bad">Warnings:</b> {warnings.join(' · ')}</>
        )}
      </td>
    </tr>
  );
}

export default function PlannerPanel({ onClose }: { onClose: () => void }) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string>('');
  const [tab, setTab] = useState<'attention' | 'new' | 'existing' | 'whatif'>('attention');
  const [ai, setAi] = useState('');
  const [aiBusy, setAiBusy] = useState(false);
  const [settings, setSettings] = useState<Settings>(DEFAULTS);
  const [showSettings, setShowSettings] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [whatIf, setWhatIf] = useState<WhatIf | null>(null);
  const [showLow, setShowLow] = useState(false);
  const [within, setWithin] = useState(0); // new orders to place within this many days; 0 = all
  const [q, setQ] = useState({
    forecast_pct: '', lead_time_days: '', vendor_no: '', safety_stock_pct: '',
    slip_doc: '', slip_days: '', item_no: '', item_qty: '', item_due: '', item_amount: '',
    wc: '', machines: '', hours: '',
  });

  const adopt = (p: Plan) => {
    setPlan(p);
    setSettings({ ...DEFAULTS, ...p.settings });
    setTab(p.exceptions.length ? 'attention' : p.proposals.length ? 'new' : p.actions.length ? 'existing' : 'attention');
  };
  const load = useCallback(async () => {
    try {
      const p = await api<Plan>('/api/planner/proposals');
      setPlan(p);
      setSettings({ ...DEFAULTS, ...p.settings });
    } catch {
      setPlan(null);
    }
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  const run = async () => {
    setBusy(true);
    setNote('');
    setAi('');
    setPreview(null);
    setWhatIf(null);
    try {
      const p = await api<Plan>('/api/planner/run', { method: 'POST', body: JSON.stringify(settings) });
      adopt(p);
      setSel(new Set());
      setShowSettings(false);
      setNote(`Planned ${p.summary.proposals} new, ${p.summary.actions} changes to existing orders, `
        + `${p.summary.exceptions_high} needing attention`);
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const approve = async (execute: boolean) => {
    if (sel.size === 0) return;
    setBusy(true);
    try {
      if (!execute) {
        const r = await api<{ actions: Preview }>('/api/planner/approve', {
          method: 'POST', body: JSON.stringify({ ids: [...sel], execute: false }),
        });
        setPreview(r.actions);
        return;
      }
      const r = await api<{ results: { sent: boolean; response: string; what: string }[]; created: number; changed: number }>(
        '/api/planner/approve', { method: 'POST', body: JSON.stringify({ ids: [...sel], execute: true }) },
      );
      const failed = r.results.filter((x) => !x.sent);
      setNote(`Created ${r.created}, changed ${r.changed} in Business Central`
        + (failed.length ? ` · ${failed.length} failed: ${failed[0].what} — ${failed[0].response.slice(0, 140)}` : ''));
      setSel(new Set());
      setPreview(null);
      load();
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const askAi = async (path: string) => {
    setAiBusy(true);
    setAi('');
    try {
      const r = await api<{ answer: string }>(path, { method: 'POST', body: '{}' });
      setAi(r.answer);
    } catch (e) {
      setAi(e instanceof Error ? e.message : String(e));
    } finally {
      setAiBusy(false);
    }
  };

  const ask = async () => {
    const num = (s: string) => (s.trim() === '' ? 0 : Number(s));
    const body: Record<string, unknown> = {
      forecast_pct: num(q.forecast_pct), lead_time_days: num(q.lead_time_days), vendor_no: q.vendor_no.trim(),
      safety_stock_pct: num(q.safety_stock_pct),
      supply_slips: q.slip_doc.trim() && num(q.slip_days)
        ? [{ document_no: q.slip_doc.trim(), days: num(q.slip_days) }] : [],
      extra_demand: q.item_no.trim() && num(q.item_qty) > 0
        ? [{ item_no: q.item_no.trim().toUpperCase(), quantity: num(q.item_qty), due: q.item_due || null, amount: num(q.item_amount) }] : [],
      extra_machines: q.wc && num(q.machines) ? { [q.wc]: num(q.machines) } : {},
      extra_hours: q.wc && num(q.hours) ? { [q.wc]: num(q.hours) } : {},
    };
    setBusy(true);
    setNote('');
    try {
      setWhatIf(await api<WhatIf>('/api/planner/whatif', { method: 'POST', body: JSON.stringify(body) }));
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const adoptWhatIf = async () => {
    setBusy(true);
    try {
      adopt(await api<Plan>('/api/planner/whatif/adopt', { method: 'POST', body: '{}' }));
      setNote(`The plan now assumes: ${whatIf?.scenario.join('; ')}`);
      setWhatIf(null);
      setSel(new Set());
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const toggle = (id: string) => {
    const next = new Set(sel);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSel(next);
    setPreview(null);
  };
  const toggleAll = (ids: string[]) => {
    const all = ids.length > 0 && ids.every((i) => sel.has(i));
    const next = new Set(sel);
    ids.forEach((i) => (all ? next.delete(i) : next.add(i)));
    setSel(next);
    setPreview(null);
  };
  const show = (x: Exception) => {
    if (!x.ref_id) return;
    setWithin(0);
    setTab(x.ref_type === 'action' ? 'existing' : 'new');
    setOpen(x.ref_id);
  };

  const s = plan?.summary;
  const byLoc = !!plan?.by_location;
  const quiet = plan ? plan.exceptions.filter((x) => x.severity === 'low').length : 0;
  const exceptions = plan ? plan.exceptions.filter((x) => showLow || x.severity !== 'low') : [];
  const cutoff = s && within
    ? new Date(new Date(`${s.generated_at.slice(0, 10)}T00:00:00`).getTime() + within * 86400000).toISOString().slice(0, 10)
    : '';
  const proposals = plan ? plan.proposals.filter((p) => !cutoff || p.order_date <= cutoff) : [];
  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => setSettings({ ...settings, [k]: v });
  const field = (k: keyof typeof q, label: string, props: Record<string, unknown> = {}) => (
    <label>{label}
      <input value={q[k]} onChange={(e) => setQ({ ...q, [k]: e.target.value })} {...props} />
    </label>
  );

  return (
    <div className="changes-overlay" onClick={onClose}>
      <div className="changes-modal planner-panel" onClick={(e) => e.stopPropagation()}>
        <div className="changes-header">
          <b>Takt Planner</b>
          {s && <span className="chg-note">planned {s.generated_at.replace('T', ' ').slice(0, 16)}{byLoc ? ' · by location' : ''}</span>}
          <span className="spacer" />
          <button onClick={run} disabled={busy} className="primary">
            {busy ? 'Working…' : plan ? 'Re-plan' : 'Run plan'}
          </button>
          <button onClick={() => setShowSettings(!showSettings)}>Settings</button>
          <button onClick={() => askAi('/api/planner/ai/explain')} disabled={aiBusy || !plan}>
            {aiBusy ? 'Thinking…' : 'AI briefing'}
          </button>
          <button onClick={() => askAi('/api/planner/ai/critique')} disabled={aiBusy || !plan}>
            Parameter critic
          </button>
          <button className="chg-x" onClick={onClose}>✕</button>
        </div>

        {showSettings && (
          <div className="planner-settings">
            <label>Horizon (days)
              <input type="number" min={7} value={settings.horizon_days} onChange={(e) => set('horizon_days', Number(e.target.value))} />
            </label>
            <label title="Demand this close together becomes one order, for items that do not set their own lot accumulation period">
              Combine demand within (days)
              <input type="number" min={0} value={settings.bucket_days} onChange={(e) => set('bucket_days', Number(e.target.value))} />
            </label>
            <label title="An order that arrives this many days early or less is left alone">
              Leave orders early by up to (days)
              <input type="number" min={0} value={settings.dampener_days} onChange={(e) => set('dampener_days', Number(e.target.value))} />
            </label>
            <label>Lead times
              <select value={settings.lead_time_basis} onChange={(e) => set('lead_time_basis', e.target.value)}>
                <option value="observed">What vendors delivered in, when longer</option>
                <option value="card">The item card only</option>
              </select>
            </label>
            <label>Locations
              <select value={settings.by_location == null ? 'auto' : settings.by_location ? 'on' : 'off'}
                onChange={(e) => set('by_location', e.target.value === 'auto' ? null : e.target.value === 'on')}>
                <option value="auto">Each location on its own, if there are several</option>
                <option value="on">Each location on its own</option>
                <option value="off">All stock as one pool</option>
              </select>
            </label>
            <label>Forecast
              <input value={settings.forecast_name} placeholder="all" onChange={(e) => set('forecast_name', e.target.value)} />
            </label>
            <label className="check">
              <input type="checkbox" checked={settings.capacity_check} onChange={(e) => set('capacity_check', e.target.checked)} />
              Date production against the schedule
            </label>
          </div>
        )}

        {s && (
          <div className="planner-kpis">
            <div className={s.exceptions_high ? 'kpi bad' : 'kpi'} onClick={() => setTab('attention')}>
              <b>{s.exceptions_high}</b><span>need attention</span>
              <i>{s.exceptions - s.exceptions_high} more worth a look</i>
            </div>
            <div className={s.revenue_at_risk ? 'kpi bad' : 'kpi'} onClick={() => setTab('attention')}>
              <b>{money(s.revenue_at_risk)}</b><span>revenue held up</span>
              <i>{s.orders_at_risk} sales order{s.orders_at_risk === 1 ? '' : 's'}</i>
            </div>
            <div className="kpi" onClick={() => setTab('new')}>
              <b>{s.proposals}</b><span>new orders · {money(s.value)}</span>
              <i>{s.production} make · {s.purchase} buy{s.transfer ? ` · ${s.transfer} transfer` : ''}</i>
            </div>
            <div className="kpi" onClick={() => setTab('existing')}>
              <b>{s.actions}</b><span>changes to existing orders</span>
              <i>{s.reschedule} move · {s.change_qty} reduce · {s.cancel} call off{s.cash_freed ? ` · frees ${money(s.cash_freed)}` : ''}</i>
            </div>
            <div className={s.capacity_infeasible ? 'kpi bad' : 'kpi'} onClick={() => setTab('new')}>
              <b>{plan?.capacity ? `${(plan.capacity.checked ?? 0) - s.capacity_infeasible}/${plan.capacity.checked ?? 0}` : '—'}</b>
              <span>production fits the plant</span>
              <i>{plan?.capacity
                ? (plan.capacity.started_earlier ? `${plan.capacity.started_earlier} started earlier to make it` : plan.capacity.note || '')
                : 'no schedule loaded to check against'}</i>
            </div>
          </div>
        )}

        {note && <div className="chg-note" style={{ padding: '4px 14px' }}>{note}</div>}
        {plan?.notes.map((n) => <div key={n} className="chg-note" style={{ padding: '2px 14px' }}>ⓘ {n}</div>)}
        {plan?.capacity?.existing_orders_made_late && plan.capacity.existing_orders_made_late.length > 0 && (
          <div className="chg-note bad" style={{ padding: '4px 14px' }}>
            Approving every production proposal would make {plan.capacity.existing_orders_made_late.length} live
            order(s) late: {plan.capacity.existing_orders_made_late.slice(0, 8).join(', ')}
          </div>
        )}
        {ai && (
          <div className="planner-ai">
            <Rich text={ai} />
          </div>
        )}

        {plan && (
          <div className="planner-tabs">
            <button className={tab === 'attention' ? 'on' : ''} onClick={() => setTab('attention')}>
              Needs attention <em>{plan.exceptions.length}</em>
            </button>
            <button className={tab === 'new' ? 'on' : ''} onClick={() => setTab('new')}>
              New orders <em>{plan.proposals.length}</em>
            </button>
            <button className={tab === 'existing' ? 'on' : ''} onClick={() => setTab('existing')}>
              Existing orders <em>{plan.actions.length}</em>
            </button>
            <button className={tab === 'whatif' ? 'on' : ''} onClick={() => setTab('whatif')}>What if…</button>
          </div>
        )}

        <div className="changes-body">
          {!plan ? (
            <div className="chg-empty">
              No plan yet. <b>Run plan</b> reads your Business Central planning parameters, nets open demand
              (sales, forecast and the components of production orders already out there) against usable stock
              and inbound supply, says which existing orders to move, reduce or call off, proposes what is still
              missing, dates production against the schedule, and ranks what needs you by the revenue it holds up.
            </div>
          ) : tab === 'attention' ? (
            plan.exceptions.length === 0 ? (
              <div className="chg-empty">Nothing needs you: demand in the horizon is covered in time. ✨</div>
            ) : (
              <div className="planner-exceptions">
                {exceptions.map((x, i) => (
                  <div key={x.id} className={`exc ${x.severity}`}>
                    <span className="rank">{i + 1}</span>
                    <div className="body">
                      <div className="title">
                        <span className="tag">{EXC_LABEL[x.kind] || x.kind}</span> {x.title}
                        {x.location && <span className="chg-note"> · {x.location}</span>}
                      </div>
                      <div className="detail">{x.description && <i>{x.description} — </i>}{x.detail}</div>
                      {holds(x.impact) && (
                        <div className="holds">
                          Holds up {holds(x.impact)}
                          {x.impact.customers.length > 0 && <> · {x.impact.customers.join(', ')}</>}
                          {x.impact.first_due && <> · first ships {day(x.impact.first_due)}</>}
                          {x.impact.production_orders.length > 0 && <> · {x.impact.production_orders.slice(0, 6).join(', ')}</>}
                        </div>
                      )}
                      {x.suggestion && <div className="do">→ {x.suggestion}</div>}
                    </div>
                    <div className="side">
                      {x.value > 0 && <span className="chg-note">{money(x.value)}</span>}
                      {x.ref_id && <a onClick={() => show(x)}>show line</a>}
                    </div>
                  </div>
                ))}
                {quiet > 0 && (
                  <a className="chg-note" onClick={() => setShowLow(!showLow)}>
                    {showLow ? 'Hide' : 'Show'} {quiet} more that nobody is waiting on
                  </a>
                )}
              </div>
            )
          ) : tab === 'new' ? (
            plan.proposals.length === 0 ? (
              <div className="chg-empty">Nothing new to order — demand in the horizon is covered. ✨</div>
            ) : (
              <>
              <div className="planner-filter">
                Show
                {[[0, 'everything'], [7, 'to order this week'], [30, 'to order within 30 days']].map(([n, label]) => (
                  <a key={n} className={within === n ? 'on' : ''} onClick={() => setWithin(n as number)}>{label}</a>
                ))}
                <span className="chg-note">{proposals.length} of {plan.proposals.length} · {money(proposals.reduce((t, p) => t + p.value, 0))}</span>
              </div>
              <table className="planner-table">
                <thead>
                  <tr>
                    <th><input type="checkbox" checked={proposals.length > 0 && proposals.every((p) => sel.has(p.id))}
                      onChange={() => toggleAll(proposals.map((p) => p.id))} /></th>
                    <th>Order</th><th>Item</th><th>Description</th>
                    {byLoc && <th>Location</th>}
                    <th style={{ textAlign: 'right' }}>Qty</th>
                    <th>Start / order by</th><th>Due</th><th>Vendor</th>
                    <th style={{ textAlign: 'right' }}>Value</th><th>In time?</th><th>Serves</th><th></th>
                  </tr>
                </thead>
                <tbody>
                  {proposals.map((p) => (
                    <Fragment key={p.id}>
                      <tr className={p.late_days > 0 ? 'late' : p.warnings.length ? 'warn' : ''}>
                        <td><input type="checkbox" checked={sel.has(p.id)} onChange={() => toggle(p.id)} /></td>
                        <td>{TYPE_LABEL[p.type]}{p.level > 0 ? ` · L${p.level}` : ''}</td>
                        <td><b>{p.item_no}</b></td>
                        <td>{p.description}</td>
                        {byLoc && <td>{p.type === 'transfer' ? `${p.from_location} → ${p.location}` : p.location || '—'}</td>}
                        <td style={{ textAlign: 'right' }}>{qty(p.quantity)}</td>
                        <td>{day(p.order_date)}</td>
                        <td>{day(p.due_date)}</td>
                        <td>{p.vendor_no || '—'}</td>
                        <td style={{ textAlign: 'right' }}>{p.value ? money(p.value) : '—'}</td>
                        <td>
                          {p.late_days > 0
                            ? <span className="pill-bad">{p.late_days}d late · {day(p.expected)}</span>
                            : p.feasible === true
                              ? <span className="pill-ok">✓ done {day(p.projected_completion)}</span>
                              : <span className="pill-ok">✓</span>}
                        </td>
                        <td>{holds(p.impact) || '—'}</td>
                        <td><a onClick={() => setOpen(open === p.id ? '' : p.id)}>{open === p.id ? 'hide' : 'why?'}</a></td>
                      </tr>
                      {open === p.id && (
                        <Why trace={p.trace} pegs={p.pegs} warnings={p.warnings} alternatives={p.alternatives} span={byLoc ? 13 : 12} />
                      )}
                    </Fragment>
                  ))}
                </tbody>
              </table>
              </>
            )
          ) : tab === 'existing' ? (
            plan.actions.length === 0 ? (
              <div className="chg-empty">The purchase and production orders already out there are right as they stand.</div>
            ) : (
              <table className="planner-table">
                <thead>
                  <tr>
                    <th><input type="checkbox" checked={plan.actions.every((a) => sel.has(a.id))}
                      onChange={() => toggleAll(plan.actions.map((a) => a.id))} /></th>
                    <th>Do</th><th>Order</th><th>Item</th><th>Description</th>
                    <th style={{ textAlign: 'right' }}>Qty</th><th>Date</th>
                    <th style={{ textAlign: 'right' }}>Value</th><th>Serves</th><th></th>
                  </tr>
                </thead>
                <tbody>
                  {plan.actions.map((a) => (
                    <Fragment key={a.id}>
                      <tr className={a.warnings.length ? 'warn' : ''}>
                        <td><input type="checkbox" checked={sel.has(a.id)} onChange={() => toggle(a.id)} /></td>
                        <td><b className={a.action === 'cancel' || a.days < 0 ? 'bad' : ''}>{actionLabel(a)}</b></td>
                        <td>{KIND_LABEL[a.kind]} {a.document_no}{a.vendor_no ? ` · ${a.vendor_no}` : ''}</td>
                        <td><b>{a.item_no}</b></td>
                        <td>{a.description}</td>
                        <td style={{ textAlign: 'right' }}>
                          {qty(a.quantity)}{a.action === 'cancel' ? ' → 0' : a.new_quantity != null ? ` → ${qty(a.new_quantity)}` : ''}
                        </td>
                        <td>
                          {day(a.due_date)}
                          {a.new_due_date && <> → <b>{day(a.new_due_date)}</b> ({signed(a.days)}d)</>}
                          {a.feasible === false && <span className="pill-bad"> · plant: {day(a.projected_completion)}</span>}
                        </td>
                        <td style={{ textAlign: 'right' }}>{a.value ? money(a.value) : '—'}</td>
                        <td>{holds(a.impact) || '—'}</td>
                        <td><a onClick={() => setOpen(open === a.id ? '' : a.id)}>{open === a.id ? 'hide' : 'why?'}</a></td>
                      </tr>
                      {open === a.id && <Why trace={a.trace} pegs={a.pegs} warnings={a.warnings} span={10} />}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            )
          ) : (
            <div className="planner-whatif">
              <p className="chg-note">
                Ask the plan a question before you commit to anything. Nothing is written to Business Central and
                the plan on the other tabs stays as it is unless you adopt the answer.
              </p>
              <div className="grid">
                <fieldset><legend>Demand</legend>
                  {field('forecast_pct', 'Forecast changes by (%)', { type: 'number', placeholder: '+20' })}
                  {field('item_no', 'A new order for item', { placeholder: 'item no.' })}
                  {field('item_qty', 'Quantity', { type: 'number' })}
                  {field('item_due', 'Wanted', { type: 'date' })}
                  {field('item_amount', 'Worth ($)', { type: 'number' })}
                </fieldset>
                <fieldset><legend>Supply</legend>
                  {field('lead_time_days', 'Purchased lead times change by (days)', { type: 'number', placeholder: '+14' })}
                  {field('vendor_no', '… for vendor only', { placeholder: 'all vendors' })}
                  {field('slip_doc', 'Purchase or production order', { placeholder: 'order no.' })}
                  {field('slip_days', '… arrives later by (days)', { type: 'number', placeholder: '+21' })}
                  {field('safety_stock_pct', 'Safety stock changes by (%)', { type: 'number' })}
                </fieldset>
                <fieldset><legend>Capacity</legend>
                  <label>Work center
                    <select value={q.wc} onChange={(e) => setQ({ ...q, wc: e.target.value })}>
                      <option value="">—</option>
                      {plan.work_centers.map((w) => <option key={w.id} value={w.id}>{w.name} ({w.machines})</option>)}
                    </select>
                  </label>
                  {field('machines', 'Machines added', { type: 'number', placeholder: '+1' })}
                  {field('hours', 'Hours a day added', { type: 'number', placeholder: '+2' })}
                </fieldset>
              </div>
              <button className="primary" onClick={ask} disabled={busy}>{busy ? 'Working…' : 'Ask'}</button>

              {whatIf && (
                <div className="answer">
                  <h4>If {whatIf.scenario.join('; ')}</h4>
                  {whatIf.promises.map((pr) => (
                    <div key={pr.item_no + pr.due} className={pr.on_time ? 'promise good' : 'promise bad'}>
                      {pr.on_time
                        ? `✓ ${qty(pr.quantity)} × ${pr.item_no} can ship ${day(pr.due)} as asked.`
                        : `${qty(pr.quantity)} × ${pr.item_no} cannot ship ${day(pr.due)} as things stand`
                          + `${pr.days_late ? ` — about ${pr.days_late} days late` : ''}: ${pr.because.join('; ')}.`}
                    </div>
                  ))}
                  <table className="planner-table compare">
                    <thead><tr><th></th><th>Plan now</th><th>In this case</th><th>Change</th></tr></thead>
                    <tbody>
                      {([
                        ['Sales orders held up', 'orders_at_risk', String],
                        ['Revenue held up', 'revenue_at_risk', money],
                        ['Needing attention', 'exceptions_high', String],
                        ['Production that does not fit', 'capacity_infeasible', String],
                        ['New orders', 'proposals', String],
                        ['Value of new orders', 'value', money],
                        ['Changes to existing orders', 'actions', String],
                      ] as [string, keyof Summary, (n: number) => string][]).map(([label, k, fmt]) => {
                        const d = whatIf.comparison.delta[k as string] ?? 0;
                        const worse = ['orders_at_risk', 'revenue_at_risk', 'exceptions_high', 'capacity_infeasible'].includes(k as string);
                        return (
                          <tr key={k as string}>
                            <td>{label}</td>
                            <td>{fmt(whatIf.comparison.baseline[k] as number)}</td>
                            <td>{fmt(whatIf.comparison.scenario[k] as number)}</td>
                            <td className={d === 0 ? '' : worse ? (d > 0 ? 'bad' : 'good') : ''}>{signed(d, fmt)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  {whatIf.comparison.changes.length > 0 && (
                    <>
                      <h4>What changes ({whatIf.comparison.changes.length})</h4>
                      <table className="planner-table">
                        <tbody>
                          {whatIf.comparison.changes.slice(0, 40).map((c) => (
                            <tr key={c.id + c.change}>
                              <td>{TYPE_LABEL[c.type as keyof typeof TYPE_LABEL] || c.type}</td>
                              <td><b>{c.item_no}</b></td><td>{c.description}</td>
                              <td style={{ textAlign: 'right' }}>{qty(c.quantity)}</td>
                              <td>due {day(c.due_date)}</td><td>{c.change}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </>
                  )}
                  {whatIf.exceptions.length > 0 && (
                    <>
                      <h4>What would need you most</h4>
                      {whatIf.exceptions.slice(0, 6).map((x) => (
                        <div key={x.id} className="chg-note">
                          <b>{EXC_LABEL[x.kind] || x.kind}:</b> {x.title}{holds(x.impact) ? ` — holds up ${holds(x.impact)}` : ''}
                        </div>
                      ))}
                    </>
                  )}
                  <div style={{ marginTop: 10, display: 'flex', gap: 8 }}>
                    <button onClick={adoptWhatIf} disabled={busy}>Plan on this</button>
                    <button onClick={() => setWhatIf(null)}>Discard</button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        {preview && (
          <div className="planner-preview">
            <b>This will be written to Business Central:</b>
            <ul>{preview.map((r) => <li key={r.id}>{r.what}</li>)}</ul>
            <button className="primary" onClick={() => approve(true)} disabled={busy}>
              {busy ? 'Writing…' : `Write ${preview.length} to Business Central`}
            </button>
            <button onClick={() => setPreview(null)}>Cancel</button>
          </div>
        )}

        <div className="changes-footer">
          <span className="chg-note">{sel.size} selected{s?.approved ? ` · ${s.approved} written this plan` : ''}</span>
          <span className="spacer" />
          <button className="primary" onClick={() => approve(false)} disabled={busy || sel.size === 0 || !!preview}>
            Approve…
          </button>
        </div>
      </div>
    </div>
  );
}
