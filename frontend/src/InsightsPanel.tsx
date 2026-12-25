import { useEffect, useState } from 'react';

type Insights = {
  summary: {
    orders_total: number;
    orders_late: number;
    orders_material_gated: number;
    items_gating: number;
    top_bottleneck: string | null;
  };
  lateness_causes: Record<string, { orders: number; tardiness_hours: number; order_ids?: string[] }>;
  material_gated_order_ids?: string[];
  wc_dimensions?: string[];
  bottlenecks: {
    work_center: string;
    dimensions?: Record<string, string>;
    machines: number;
    cal_hours_week?: number | null;
    utilization_pct: number;
    busy_hours: number;
    queue_hours: number;
    avg_queue_days: number;
    operations: number;
    orders_through: number;
    late_orders_through: number;
    tardiness_through_hours: number;
  }[];
  weekly_load: {
    work_center: string;
    dimensions?: Record<string, string>;
    weekly_capacity_hours: number;
    weeks: { week_start: string; load_hours: number; load_pct: number }[];
  }[];
  material_gates: {
    item_no: string;
    orders_blocked: number;
    late_orders_blocked: number;
    ready: string | null;
    wait_days: number;
    reason: string;
    qty_short: number;
    description?: string | null;
    on_hand?: number | null;
    on_po?: number | null;
    next_receipt?: string | null;
    next_po?: string | null;
    lead_days?: number | null;
  }[];
  worst_orders: {
    order_id: string;
    item_no: string;
    due: string;
    completes: string;
    tardiness_days: number;
    cause: string;
    gating_items: string[];
    feeds_orders: string[];
    customers: string[];
    sales_orders: string[];
  }[];
  customer_impact?: {
    summary: {
      customers_total: number;
      customers_affected: number;
      sales_orders_total: number;
      sales_orders_late: number;
      revenue_total: number;
      revenue_at_risk: number;
    };
    customers: {
      customer: string;
      tier: string;
      sales_orders: number;
      late_sales_orders: number;
      orders: number;
      late_orders: number;
      revenue: number;
      revenue_at_risk: number;
      worst_slip_days: number;
    }[];
    late_sales_orders: {
      sales_order: string;
      customer: string;
      tier: string;
      ship: string | null;
      projected: string | null;
      slip_days: number;
      revenue: number;
      orders: string[];
    }[];
  };
  unsupplied_demand?: {
    summary: { lines: number; sales_orders: number; customers: number; revenue: number };
    lines: {
      sales_order: string;
      line_no: number;
      customer: string;
      tier: string;
      item_no: string;
      description: string;
      ship: string | null;
      days_until_ship: number | null;
      outstanding_qty: number;
      unsupplied_qty: number;
      revenue_at_risk: number;
    }[];
  };
};

type Modeling = {
  health_score: number;
  summary: { high: number; medium: number; info: number };
  suggestions: {
    id: string;
    severity: 'high' | 'medium' | 'info';
    category: string;
    title: string;
    detail: string;
    recommendation: string;
    count: number;
    total: number;
    pct: number;
    examples: string[];
  }[];
};

type Accuracy = {
  available: boolean;
  reason?: string;
  summary?: {
    lead_items_flagged: number;
    lead_items_under: number;
    lead_items_over: number;
    lead_worst_delta_days: number;
    routing_flagged: number;
    routing_understated: number;
    routing_overstated: number;
    routing_extra_hours: number;
  };
  lead_times?: {
    item_no: string;
    description: string;
    vendor: string;
    configured_days: number;
    actual_avg_days: number;
    min_days: number;
    max_days: number;
    receipts: number;
    last_receipt: string | null;
    delta_days: number;
    suggested_days: number;
    risk: 'under' | 'over';
  }[];
  routing_times?: {
    work_center: string;
    item_no: string;
    operations: number;
    std_minutes: number;
    actual_minutes: number;
    ratio: number;
    delta_minutes: number;
    output_qty: number;
    scrap_qty: number;
    suggestion: string;
  }[];
  floor?: {
    order_id: string;
    operation_id: string;
    op_description: string;
    item_no: string;
    work_center: string;
    std_minutes: number;
    actual_minutes: number;
    ratio: number;
    delta_minutes: number;
    flagged: boolean;
  }[];
};

const SEVERITY_LABEL: Record<string, string> = {
  high: 'High impact',
  medium: 'Medium',
  info: 'Model note',
};

function healthColor(score: number): string {
  if (score >= 80) return '#1e8449';
  if (score >= 55) return '#b9770e';
  return '#c0392b';
}

const CAUSE_LABELS: Record<string, string> = {
  past_due_backlog: 'Past-due backlog',
  material: 'Material',
  capacity: 'Capacity',
};

function loadColor(pct: number): string {
  if (pct > 100) return '#c0392b';
  if (pct > 80) return '#b9770e';
  if (pct > 0) return '#1e8449';
  return '#232936';
}

export const money = (n: number) =>
  Math.abs(n) >= 1e6
    ? `$${(n / 1e6).toFixed(1)}M`
    : Math.abs(n) >= 1e3
      ? `$${Math.round(n / 1e3).toLocaleString()}k`
      : `$${Math.round(n)}`;

export default function InsightsPanel({
  refreshKey,
  onLocateOrder,
  onFilterBoard,
  onFilterOrders,
  onFilterWorkCenter,
}: {
  refreshKey: number;
  onLocateOrder: (orderId: string) => void;
  onFilterBoard?: (term: string) => void;
  onFilterOrders?: (ids: string[], label: string) => void;
  onFilterWorkCenter?: (wc: string) => void;
}) {
  const [data, setData] = useState<Insights | null>(null);
  const [modeling, setModeling] = useState<Modeling | null>(null);
  const [accuracy, setAccuracy] = useState<Accuracy | null>(null);
  const [infiniteWcs, setInfiniteWcs] = useState<string[]>([]);
  const [wcNote, setWcNote] = useState(false);
  const [tab, setTab] = useState<'bottlenecks' | 'load' | 'materials' | 'late' | 'customers' | 'unsupplied' | 'standards' | 'model'>('bottlenecks');
  const [open, setOpen] = useState(true);

  useEffect(() => {
    (async () => {
      try {
        const r = await fetch('/api/schedule/insights');
        if (r.ok) setData(await r.json());
        // capacity settings before the slow history call, so rows never flash "finite"
        const s = await fetch('/api/settings/workcenters');
        if (s.ok) setInfiniteWcs((await s.json()).infinite ?? []);
        const m = await fetch('/api/schedule/modeling');
        if (m.ok) setModeling(await m.json());
        const a = await fetch('/api/schedule/accuracy');
        if (a.ok) setAccuracy(await a.json());
      } catch {
        /* backend not ready */
      }
    })();
  }, [refreshKey]);

  if (!data) return null;
  const { summary, lateness_causes } = data;
  const ci = data.customer_impact;
  const ud = data.unsupplied_demand;

  const toggleInfinite = async (wc: string) => {
    const id = wc.toUpperCase();
    const next = infiniteWcs.includes(id)
      ? infiniteWcs.filter((w) => w !== id)
      : [...infiniteWcs, id];
    setInfiniteWcs(next);
    setWcNote(true);
    try {
      await fetch('/api/settings/workcenters', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ work_centers: next }),
      });
    } catch {
      /* backend not up */
    }
  };

  return (
    <div className={`insights ${open ? '' : 'collapsed'}`}>
      <div className="insights-header" onClick={() => setOpen(!open)}>
        <b>Insights</b>
        <span
          className={summary.top_bottleneck ? 'chip clickable' : 'chip'}
          title="Click to show only this work center on the board"
          onClick={(e) => {
            if (!summary.top_bottleneck) return;
            e.stopPropagation();
            onFilterWorkCenter?.(summary.top_bottleneck);
            setTab('bottlenecks');
          }}
        >
          Top bottleneck: <b>{summary.top_bottleneck ?? '—'}</b>
        </span>
        <span
          className="chip clickable"
          title="Click to filter the board to material-gated orders"
          onClick={(e) => {
            e.stopPropagation();
            onFilterOrders?.(data.material_gated_order_ids || [], 'Material-gated');
            setTab('materials');
          }}
        >
          Material-gated orders: <b>{summary.orders_material_gated}</b>
        </span>
        {Object.entries(lateness_causes).map(([k, v]) => (
          <span
            key={k}
            className={v.orders > 0 ? 'chip clickable' : 'chip'}
            title="Click to filter the board to these late orders"
            onClick={(e) => {
              if (!v.orders) return;
              e.stopPropagation();
              onFilterOrders?.(v.order_ids || [], `Late · ${CAUSE_LABELS[k] ?? k}`);
              setTab('late');
            }}
          >
            {CAUSE_LABELS[k] ?? k}: <b>{v.orders}</b> late
          </span>
        ))}
        {ci && ci.summary.sales_orders_total > 0 && (
          <span
            className="chip clickable"
            title="Sales value on late orders — click to filter the board to them"
            onClick={(e) => {
              e.stopPropagation();
              const ids = [...new Set(ci.late_sales_orders.flatMap((so) => so.orders || []))];
              onFilterOrders?.(ids, 'Revenue at risk');
              setTab('customers');
            }}
          >
            Revenue at risk: <b className="bad">{money(ci.summary.revenue_at_risk)}</b> ·{' '}
            <b>{ci.summary.customers_affected}</b> customers
          </span>
        )}
        {ud && ud.summary.lines > 0 && (
          <span
            className="chip clickable"
            title="Open sales demand with no stock, reservation, or production order behind it"
            onClick={(e) => {
              e.stopPropagation();
              setOpen(true);
              setTab('unsupplied');
            }}
          >
            Unsupplied demand: <b className="bad">{ud.summary.lines}</b> lines ·{' '}
            <b className="bad">{money(ud.summary.revenue)}</b>
          </span>
        )}
        {accuracy?.available && accuracy.summary && (accuracy.summary.lead_items_flagged > 0 || accuracy.summary.routing_flagged > 0) && (
          <span
            className="chip clickable"
            title="Configured standards vs actual history — see the Standards tab"
            onClick={(e) => {
              e.stopPropagation();
              setOpen(true);
              setTab('standards');
            }}
          >
            Standards drift: <b className="bad">{accuracy.summary.lead_items_flagged}</b> lead times ·{' '}
            <b className="bad">{accuracy.summary.routing_flagged}</b> routings
          </span>
        )}
        {modeling && (
          <span
            className="chip clickable"
            title="Data & model fidelity — see the Model health tab"
            onClick={(e) => {
              e.stopPropagation();
              setOpen(true);
              setTab('model');
            }}
          >
            Model health:{' '}
            <b style={{ color: healthColor(modeling.health_score) }}>{modeling.health_score}</b>
            {modeling.summary.high > 0 && <b className="bad"> · {modeling.summary.high} high</b>}
          </span>
        )}
        <span className="spacer" />
        <span>{open ? '▾' : '▴'}</span>
      </div>
      {open && (
        <>
          <div className="insights-tabs">
            {(
              [
                ['bottlenecks', 'Bottlenecks'],
                ['load', 'Weekly load'],
                ['materials', 'Material gates'],
                ['late', 'Worst orders'],
                ['customers', 'Customers'],
                ['unsupplied', 'Unsupplied'],
                ['standards', 'Standards'],
                ['model', 'Model health'],
              ] as const
            ).map(([id, label]) => (
              <button key={id} className={tab === id ? 'active' : ''} onClick={() => setTab(id)}>
                {label}
                {id === 'unsupplied' && ud && ud.summary.lines > 0 && (
                  <span className="tab-badge">{ud.summary.lines}</span>
                )}
                {id === 'model' && modeling && modeling.summary.high > 0 && (
                  <span className="tab-badge">{modeling.summary.high}</span>
                )}
              </button>
            ))}
          </div>
          <div className="insights-body">
            {tab === 'bottlenecks' && (
              <div>
                {wcNote && (
                  <div className="wc-note">
                    Capacity settings saved — <b>re-run the schedule</b> to apply ∞ capacity.
                  </div>
                )}
                <table>
                  <thead>
                    <tr>
                      <th>Work center</th>
                      {(data.wc_dimensions ?? []).map((c) => (
                        <th key={c} title="Work-center dimension or group from Business Central">{c}</th>
                      ))}
                      <th>Mach.</th>
                      <th title="Working hours per week from the BC shop calendar">Cal. h/wk</th>
                      <th>Capacity</th>
                      <th>Utilization</th>
                      <th>Busy h</th>
                      <th>Queue h</th>
                      <th>Avg wait (d)</th>
                      <th>Ops</th>
                      <th>Orders</th>
                      <th>Late through</th>
                      <th>Tardiness h</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.bottlenecks.map((b) => {
                      const isInf = infiniteWcs.includes(b.work_center.toUpperCase());
                      return (
                        <tr key={b.work_center}>
                          <td>{b.work_center}</td>
                          {(data.wc_dimensions ?? []).map((c) => (
                            <td key={c}>{b.dimensions?.[c] ?? '—'}</td>
                          ))}
                          <td>{isInf ? '∞' : b.machines}</td>
                          <td>{b.cal_hours_week != null ? b.cal_hours_week : '—'}</td>
                          <td>
                            <button
                              className={isInf ? 'inf-btn on' : 'inf-btn'}
                              title={
                                isInf
                                  ? 'Treated as unlimited capacity — click to restore the machine limit'
                                  : 'Treat as unlimited capacity (e.g. outside service / hand work)'
                              }
                              onClick={() => toggleInfinite(b.work_center)}
                            >
                              {isInf ? '∞ unlimited' : 'finite'}
                            </button>
                          </td>
                          <td>
                            <div className="util-bar">
                              <div
                                style={{
                                  width: `${Math.min(b.utilization_pct, 100)}%`,
                                  background: loadColor(b.utilization_pct),
                                }}
                              />
                              <span>{b.utilization_pct}%</span>
                            </div>
                          </td>
                          <td>{b.busy_hours}</td>
                          <td>{b.queue_hours}</td>
                          <td>{b.avg_queue_days}</td>
                          <td>{b.operations}</td>
                          <td>{b.orders_through}</td>
                          <td className={b.late_orders_through ? 'bad' : ''}>{b.late_orders_through}</td>
                          <td>{b.tardiness_through_hours}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            {tab === 'load' && (
              <table className="heat">
                <thead>
                  <tr>
                    <th>Work center</th>
                    {(data.wc_dimensions ?? []).map((c) => (
                      <th key={c} title="Work-center dimension or group from Business Central">{c}</th>
                    ))}
                    <th>Cap h/wk</th>
                    {data.weekly_load[0]?.weeks.map((w) => (
                      <th key={w.week_start}>{w.week_start.slice(5)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.weekly_load.map((r) => (
                    <tr key={r.work_center}>
                      <td>{r.work_center}</td>
                      {(data.wc_dimensions ?? []).map((c) => (
                        <td key={c}>{r.dimensions?.[c] ?? '—'}</td>
                      ))}
                      <td>{r.weekly_capacity_hours}</td>
                      {r.weeks.map((w) => (
                        <td
                          key={w.week_start}
                          className="heat-cell"
                          style={{ background: loadColor(w.load_pct) }}
                          title={`${w.load_hours}h (${w.load_pct}%)`}
                        >
                          {w.load_pct > 0 ? `${w.load_pct}%` : ''}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {tab === 'materials' && (
              <table>
                <thead>
                  <tr>
                    <th>Item</th>
                    <th>Orders blocked</th>
                    <th>Late blocked</th>
                    <th>On hand</th>
                    <th>On PO</th>
                    <th>Next receipt</th>
                    <th>Lead (d)</th>
                    <th>Available</th>
                    <th>Wait (d)</th>
                    <th>Reason</th>
                    <th>Qty short</th>
                  </tr>
                </thead>
                <tbody>
                  {data.material_gates.map((g) => (
                    <tr key={g.item_no}>
                      <td title={g.description ?? ''}>{g.item_no}</td>
                      <td>{g.orders_blocked}</td>
                      <td className={g.late_orders_blocked ? 'bad' : ''}>{g.late_orders_blocked}</td>
                      <td>{g.on_hand != null ? Math.round(g.on_hand).toLocaleString() : '—'}</td>
                      <td>{g.on_po ? Math.round(g.on_po).toLocaleString() : '—'}</td>
                      <td>
                        {g.next_receipt ? `${g.next_receipt}${g.next_po ? ` (${g.next_po})` : ''}` : '—'}
                      </td>
                      <td>{g.lead_days ?? '—'}</td>
                      <td>{g.ready ?? '—'}</td>
                      <td>{g.wait_days}</td>
                      <td>{g.reason}</td>
                      <td>{g.qty_short}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {tab === 'model' && modeling && (
              <div className="model-health">
                <div className="model-score">
                  <div className="score-ring" style={{ borderColor: healthColor(modeling.health_score) }}>
                    <b>{modeling.health_score}</b>
                    <span>/ 100</span>
                  </div>
                  <div>
                    <b>Planning data health</b>
                    <div className="muted">
                      {modeling.summary.high} high · {modeling.summary.medium} medium ·{' '}
                      {modeling.summary.info} model notes. Fixing the items below makes the
                      schedule more trustworthy — recomputed every run from live data.
                    </div>
                  </div>
                </div>
                {modeling.suggestions.map((s) => (
                  <div key={s.id} className={`suggestion sev-${s.severity}`}>
                    <div className="suggestion-head">
                      <span className={`sev-badge sev-${s.severity}`}>{SEVERITY_LABEL[s.severity]}</span>
                      <b>{s.title}</b>
                      {s.total > 0 && (
                        <span className="muted">
                          {s.count.toLocaleString()} / {s.total.toLocaleString()} ({s.pct}%)
                        </span>
                      )}
                      <span className="chip cat">{s.category}</span>
                    </div>
                    <div className="suggestion-detail">{s.detail}</div>
                    <div className="suggestion-fix">
                      <b>Fix:</b> {s.recommendation}
                    </div>
                    {s.examples.length > 0 && (
                      <div className="suggestion-examples">
                        e.g.{' '}
                        {s.examples.map((ex, i) => (
                          <span key={i}>
                            {i > 0 && ', '}
                            <a onClick={() => onLocateOrder(ex.split(' ')[0])}>{ex}</a>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
            {tab === 'customers' && (
              <div className="customers-tab">
                {!ci || ci.summary.sales_orders_total === 0 ? (
                  <div className="muted" style={{ padding: 12 }}>
                    No sales-order pegging in this dataset — customer impact needs demand links
                    (reservations or open sales lines) from Business Central.
                  </div>
                ) : (
                  <>
                    <div className="cust-section">
                      Customers by revenue at risk — {ci.summary.customers_affected} of{' '}
                      {ci.summary.customers_total} affected · {ci.summary.sales_orders_late} of{' '}
                      {ci.summary.sales_orders_total} sales orders late ·{' '}
                      {money(ci.summary.revenue_at_risk)} of {money(ci.summary.revenue_total)} at risk
                      <a
                        className="export-link"
                        href="/api/schedule/export/sales-dates?format=csv"
                        title="Download the sales lines whose promised dates the optimized plan cannot meet, with proposed new dates"
                      >
                        ⤓ Export date changes (CSV)
                      </a>
                    </div>
                    <table>
                      <thead>
                        <tr>
                          <th>Customer</th>
                          <th>Tier</th>
                          <th>SOs</th>
                          <th>Late SOs</th>
                          <th>Prod. orders</th>
                          <th>Late</th>
                          <th>Revenue</th>
                          <th>At risk</th>
                          <th>Worst slip (d)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {ci.customers.map((c) => (
                          <tr key={c.customer}>
                            <td>
                              <a
                                title="Filter the board to this customer's orders"
                                onClick={() => (onFilterBoard ? onFilterBoard(c.customer) : onLocateOrder(c.customer))}
                              >
                                {c.customer}
                              </a>
                            </td>
                            <td>{c.tier || '—'}</td>
                            <td>{c.sales_orders}</td>
                            <td className={c.late_sales_orders ? 'bad' : ''}>{c.late_sales_orders}</td>
                            <td>{c.orders}</td>
                            <td className={c.late_orders ? 'bad' : ''}>{c.late_orders}</td>
                            <td>{money(c.revenue)}</td>
                            <td className={c.revenue_at_risk ? 'bad' : ''}>{money(c.revenue_at_risk)}</td>
                            <td>{c.worst_slip_days || '—'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <div className="cust-section">Late sales orders (worst revenue first)</div>
                    <table>
                      <thead>
                        <tr>
                          <th>Sales order</th>
                          <th>Customer</th>
                          <th>Tier</th>
                          <th>Ship date</th>
                          <th>Projected</th>
                          <th>Slip (d)</th>
                          <th>Revenue</th>
                          <th>Production orders</th>
                        </tr>
                      </thead>
                      <tbody>
                        {ci.late_sales_orders.map((so) => (
                          <tr key={so.sales_order}>
                            <td>
                              <a onClick={() => onLocateOrder(so.sales_order)}>{so.sales_order}</a>
                            </td>
                            <td>{so.customer}</td>
                            <td>{so.tier || '—'}</td>
                            <td>{so.ship ?? '—'}</td>
                            <td>{so.projected ?? '—'}</td>
                            <td className="bad">{so.slip_days}</td>
                            <td>{money(so.revenue)}</td>
                            <td>
                              {so.orders.map((o, i) => (
                                <span key={o}>
                                  {i > 0 && ', '}
                                  <a onClick={() => onLocateOrder(o)}>{o}</a>
                                </span>
                              ))}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </>
                )}
              </div>
            )}
            {tab === 'unsupplied' && (
              <div className="customers-tab">
                {!ud || ud.summary.lines === 0 ? (
                  <div className="muted" style={{ padding: 12 }}>
                    Every open sales line is covered by stock on hand, a reservation, or a
                    production order in the current schedule. New demand without supply will
                    appear here after the next solve.
                  </div>
                ) : (
                  <>
                    <div className="cust-section">
                      Open sales demand with nothing supplying it — no stock on hand, no
                      reservation, no production order: {ud.summary.lines} lines on{' '}
                      {ud.summary.sales_orders} sales orders · {ud.summary.customers} customers ·{' '}
                      {money(ud.summary.revenue)} unsupplied. These need production released (or
                      purchases) to ship.
                    </div>
                    <table>
                      <thead>
                        <tr>
                          <th>Sales order</th>
                          <th>Customer</th>
                          <th>Tier</th>
                          <th>Item</th>
                          <th>Description</th>
                          <th>Ship date</th>
                          <th title="Days from today until the promised ship date">Days</th>
                          <th>Open qty</th>
                          <th title="Quantity with no stock, reservation, or production order behind it">Unsupplied</th>
                          <th>Revenue</th>
                        </tr>
                      </thead>
                      <tbody>
                        {ud.lines.map((l) => (
                          <tr key={`${l.sales_order}:${l.line_no}`}>
                            <td>
                              <a onClick={() => onLocateOrder(l.sales_order)}>{l.sales_order}</a>
                            </td>
                            <td>{l.customer || '—'}</td>
                            <td>{l.tier || '—'}</td>
                            <td>{l.item_no}</td>
                            <td>{l.description}</td>
                            <td className={l.days_until_ship != null && l.days_until_ship < 0 ? 'bad' : ''}>
                              {l.ship ?? '—'}
                            </td>
                            <td className={l.days_until_ship != null && l.days_until_ship <= 7 ? 'bad' : ''}>
                              {l.days_until_ship ?? '—'}
                            </td>
                            <td>{l.outstanding_qty}</td>
                            <td className="bad">{l.unsupplied_qty}</td>
                            <td>{money(l.revenue_at_risk)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </>
                )}
              </div>
            )}
            {tab === 'standards' && (
              <div>
                <StandardsProposals onLocateOrder={onLocateOrder} />
                {accuracy?.floor && accuracy.floor.length > 0 && (
                  <>
                    <div className="cust-section">
                      Floor actuals vs routing standards — live Takt Floor capture on completed
                      operations. Flagged rows are more than ±25% off standard.
                    </div>
                    <table>
                      <thead>
                        <tr>
                          <th>Order</th>
                          <th>Operation</th>
                          <th>Item</th>
                          <th>Work center</th>
                          <th>Std (min)</th>
                          <th>Actual (min)</th>
                          <th>Ratio</th>
                          <th>Δ (min)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {accuracy.floor.map((r) => (
                          <tr key={r.operation_id}>
                            <td>
                              <a onClick={() => onLocateOrder(r.order_id)}>{r.order_id}</a>
                            </td>
                            <td>{r.op_description || '—'}</td>
                            <td>{r.item_no || '—'}</td>
                            <td>{r.work_center}</td>
                            <td>{r.std_minutes}</td>
                            <td className={r.flagged ? 'bad' : ''}>{r.actual_minutes}</td>
                            <td className={r.flagged ? 'bad' : ''}>{r.ratio}×</td>
                            <td className={r.delta_minutes > 0 ? 'bad' : ''}>
                              {r.delta_minutes > 0 ? '+' : ''}
                              {r.delta_minutes}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </>
                )}
                {!accuracy || !accuracy.available ? (
                  <div className="muted" style={{ padding: 12 }}>
                    Standards accuracy needs purchase-receipt and capacity-ledger history from the
                    nightly BC sync{accuracy?.reason ? ` (${accuracy.reason})` : ''}. It appears
                    after the next sync completes.
                  </div>
                ) : (
                  <>
                    <div className="cust-section">
                      Item lead times — configured vs actual (last 2 years of receipts).{' '}
                      {accuracy.summary!.lead_items_under} items configured shorter than reality
                      (late-risk) · {accuracy.summary!.lead_items_over} longer (excess inventory).
                    </div>
                    {accuracy.lead_times!.length === 0 ? (
                      <div className="muted" style={{ padding: 8 }}>
                        All configured lead times are within {3}d of actuals — nothing to fix.
                      </div>
                    ) : (
                      <table>
                        <thead>
                          <tr>
                            <th>Item</th>
                            <th>Description</th>
                            <th>Vendor</th>
                            <th>Configured (d)</th>
                            <th>Actual avg (d)</th>
                            <th>Min–max</th>
                            <th>Receipts</th>
                            <th>Last receipt</th>
                            <th>Δ (d)</th>
                            <th>Suggested</th>
                          </tr>
                        </thead>
                        <tbody>
                          {accuracy.lead_times!.map((r) => (
                            <tr key={r.item_no + r.vendor}>
                              <td>
                                <a onClick={() => onLocateOrder(r.item_no)}>{r.item_no}</a>
                              </td>
                              <td>{r.description}</td>
                              <td>{r.vendor || '—'}</td>
                              <td>{r.configured_days}</td>
                              <td className={r.risk === 'under' ? 'bad' : ''}>{r.actual_avg_days}</td>
                              <td>
                                {r.min_days}–{r.max_days}
                              </td>
                              <td>{r.receipts}</td>
                              <td>{r.last_receipt ?? '—'}</td>
                              <td className={r.risk === 'under' ? 'bad' : ''}>
                                {r.delta_days > 0 ? '+' : ''}
                                {r.delta_days}
                              </td>
                              <td>
                                <b>{r.suggested_days}d</b>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                    <div className="cust-section">
                      Routing times — standard vs posted actuals on finished orders.{' '}
                      {accuracy.summary!.routing_understated} understated standards cost ~
                      {accuracy.summary!.routing_extra_hours}h of unplanned capacity.
                    </div>
                    {accuracy.routing_times!.length === 0 ? (
                      <div className="muted" style={{ padding: 8 }}>
                        All routing standards are within ±25% of actuals — nothing to fix.
                      </div>
                    ) : (
                      <table>
                        <thead>
                          <tr>
                            <th>Work center</th>
                            <th>Item</th>
                            <th>Finished ops</th>
                            <th>Std (h)</th>
                            <th>Actual (h)</th>
                            <th>Ratio</th>
                            <th>Output qty</th>
                            <th>Scrap</th>
                            <th>Suggestion</th>
                          </tr>
                        </thead>
                        <tbody>
                          {accuracy.routing_times!.map((r) => (
                            <tr key={r.work_center + r.item_no}>
                              <td>{r.work_center}</td>
                              <td>
                                <a onClick={() => onLocateOrder(r.item_no)}>{r.item_no}</a>
                              </td>
                              <td>{r.operations}</td>
                              <td>{Math.round(r.std_minutes / 60)}</td>
                              <td className={r.ratio > 1 ? 'bad' : ''}>
                                {Math.round(r.actual_minutes / 60)}
                              </td>
                              <td className={r.ratio > 1 ? 'bad' : ''}>{r.ratio}×</td>
                              <td>{r.output_qty.toLocaleString()}</td>
                              <td>{r.scrap_qty ? r.scrap_qty.toLocaleString() : '—'}</td>
                              <td>
                                <b>{r.suggestion}</b>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </>
                )}
              </div>
            )}
            {tab === 'late' && (
              <table>
                <thead>
                  <tr>
                    <th>Order</th>
                    <th>Item</th>
                    <th>Due</th>
                    <th>Completes</th>
                    <th>Late (d)</th>
                    <th>Cause</th>
                    <th>Gating items</th>
                    <th>Feeds orders</th>
                    <th>Customers affected</th>
                  </tr>
                </thead>
                <tbody>
                  {data.worst_orders.map((o) => (
                    <tr key={o.order_id}>
                      <td>
                        <a onClick={() => onLocateOrder(o.order_id)}>{o.order_id}</a>
                      </td>
                      <td>{o.item_no}</td>
                      <td>{o.due}</td>
                      <td>{o.completes}</td>
                      <td className="bad">{o.tardiness_days}</td>
                      <td>{CAUSE_LABELS[o.cause] ?? o.cause}</td>
                      <td>{o.gating_items.join(', ')}</td>
                      <td>
                        {(o.feeds_orders || []).slice(0, 3).map((f, i) => (
                          <span key={f}>
                            {i > 0 && ', '}
                            <a onClick={() => onLocateOrder(f)}>{f}</a>
                          </span>
                        ))}
                        {(o.feeds_orders || []).length > 3 && ` +${o.feeds_orders.length - 3}`}
                        {(o.feeds_orders || []).length === 0 && '—'}
                      </td>
                      <td title={(o.sales_orders || []).join(', ')}>
                        {(o.customers || []).slice(0, 2).join(', ')}
                        {(o.customers || []).length > 2 && ` +${o.customers.length - 2}`}
                        {(o.customers || []).length === 0 && '—'}
                        {(o.sales_orders || []).length > 0 && (
                          <span className="dim"> · {o.sales_orders.length} SO{o.sales_orders.length > 1 ? 's' : ''}</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}
    </div>
  );
}

type StdProposal = {
  order_id: string;
  operation_id: string;
  operation_no: string;
  op_description: string;
  item_no: string;
  work_center: string;
  quantity: number;
  std_minutes: number;
  actual_minutes: number;
  ratio: number;
  current_run_minutes_per_unit: number;
  proposed_run_minutes_per_unit: number;
};

function StandardsProposals({ onLocateOrder }: { onLocateOrder: (id: string) => void }) {
  const [rows, setRows] = useState<StdProposal[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = () => {
    fetch('/api/standards/proposals')
      .then((r) => (r.ok ? r.json() : { proposals: [] }))
      .then((d) => setRows(d.proposals || []))
      .catch(() => setRows([]));
  };
  useEffect(load, []);

  const apply = async (items: StdProposal[]) => {
    if (!items.length) return;
    if (!window.confirm(`Write ${items.length} routing time update(s) to Business Central master routings?`)) return;
    setBusy(true);
    setNote('');
    try {
      const r = await fetch('/api/standards/apply', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          items: items.map((p) => ({
            item_no: p.item_no,
            operation_no: p.operation_no,
            new_run_minutes: p.proposed_run_minutes_per_unit,
          })),
        }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d?.detail || `HTTP ${r.status}`);
      const failed = (d.results || []).filter((x: { sent: boolean }) => !x.sent);
      setNote(
        failed.length
          ? `Applied ${d.applied}, failed ${failed.length}: ${String(failed[0].response).slice(0, 140)}`
          : `Applied ${d.applied} routing update(s) to BC`,
      );
      load();
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  if (!rows || rows.length === 0) return null;
  return (
    <>
      <div className="cust-section">
        Floor-measured standards ready to write back — proposed per-unit run times from completed
        Takt Floor captures (setup unchanged).
        <a className="export-link" onClick={() => !busy && apply(rows)} style={{ cursor: 'pointer' }}>
          {busy ? 'Applying…' : `⇧ Apply all ${rows.length} to BC`}
        </a>
        {note && <span style={{ marginLeft: 10 }}>{note}</span>}
      </div>
      <table>
        <thead>
          <tr>
            <th>Item</th>
            <th>Op</th>
            <th>Work center</th>
            <th>Measured on</th>
            <th>Qty</th>
            <th>Run min/unit (now)</th>
            <th>Proposed</th>
            <th>Ratio</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((p) => (
            <tr key={p.operation_id}>
              <td>{p.item_no || '—'}</td>
              <td>{p.operation_no}</td>
              <td>{p.work_center}</td>
              <td>
                <a onClick={() => onLocateOrder(p.order_id)}>{p.order_id}</a>
              </td>
              <td>{p.quantity}</td>
              <td>{p.current_run_minutes_per_unit}</td>
              <td>
                <b>{p.proposed_run_minutes_per_unit}</b>
              </td>
              <td className={p.ratio > 1 ? 'bad' : ''}>{p.ratio}x</td>
              <td>
                <button disabled={busy} onClick={() => apply([p])}>Apply</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
