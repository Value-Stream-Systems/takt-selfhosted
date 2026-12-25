// Plant flow: the whole plant on one page. Problem materials and POs on the left,
// work centers in lanes in the middle, customers on the right; the bands between
// them are sized by hours or orders and coloured by how much of that work is late.
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  FOLD_ABOVE,
  NO_LANE,
  defaultLane,
  hrs,
  lateColor,
  lateShare,
  layoutFlow,
  money,
  plural,
  valueOf,
  type Band,
  type FlowData,
  type FlowLink,
  type FlowNode,
  type Metric,
} from './model';
import './flow.css';

const PlantMap = lazy(() => import('./PlantMap'));

export type PlantFlowActions = {
  onClose(): void;
  /** open one order's supply lane */
  onDrill(orderId: string): void;
  onFilterWorkCenter(wcId: string): void;
  onPlanWorkCenter(wcId: string): void;
  onFilterOrders(ids: string[], label: string): void;
  onFilterDimension(code: string, value: string): void;
};

const trunc = (s: string, n: number) => (s.length > n ? `${s.slice(0, Math.max(n - 1, 1))}…` : s);

/** Rough rendered width: capitals and digits run about a third wider than lower case. */
const textWidth = (s: string, size: number) => [...s].reduce((w, ch) => w + (/[A-Z0-9&@#%MW]/.test(ch) ? 0.68 : /[ .,·:il'|]/.test(ch) ? 0.3 : 0.52) * size, 0);

/** The text cut to fit `px`, with an ellipsis when it had to be cut. */
function fit(s: string, px: number, size: number): string {
  if (textWidth(s, size) <= px) return s;
  let out = s;
  while (out.length > 1 && textWidth(`${out}…`, size) > px) out = out.slice(0, -1);
  return `${out.trimEnd()}…`;
}

function accent(n: FlowNode): string {
  if (n.type === 'material') return n.state === 'short' ? '#ff8fa3' : '#ffd166';
  return lateColor(lateShare(n, 'orders'));
}

export const poLabel = (po: string) => (/^p\.?o/i.test(po) ? po : `PO ${po}`);

/** second and third card lines, and the tone of the third */
function cardLines(n: FlowNode): [string, string, 'bad' | 'good' | ''] {
  if (n.type === 'material') {
    const status = n.po ? `${poLabel(n.po)}${n.poDate ? ` · due ${n.poDate}` : ''}` : n.state === 'short' ? 'SHORT · nothing on order' : 'Waiting on a PO';
    return [status, `holds up ${plural(n.orders, 'order')}${n.lateOrders ? ` · ${n.lateOrders} late` : ''}`, n.lateOrders ? 'bad' : ''];
  }
  const load = `${hrs(n.hours)} · ${plural(n.orders, 'order')}`;
  if (!n.lateOrders) return [load, 'on time', 'good'];
  return [load, `${n.lateOrders} late${n.revenueAtRisk ? ` · ${money(n.revenueAtRisk)} at risk` : ''}`, 'bad'];
}

function capacityBadge(n: FlowNode): { text: string; warn: boolean } | null {
  if (n.type === 'lane') return { text: `▸ ${plural(n.wcCount ?? 0, 'work center')}`, warn: false };
  if (n.type !== 'wc') return null;
  if (n.infinite) return { text: '∞', warn: false };
  return { text: n.machines === 1 ? '1 machine' : `${n.machines} machines`, warn: n.machines === 1 && n.lateOrders > 0 };
}

const bandPath = (b: Band) => {
  const mx = (b.x1 + b.x2) / 2;
  return `M ${b.x1} ${b.y1} C ${mx} ${b.y1}, ${mx} ${b.y2}, ${b.x2} ${b.y2}`;
};

export default function PlantFlow(actions: PlantFlowActions) {
  const { onClose } = actions;
  const [data, setData] = useState<FlowData | null>(null);
  const [error, setError] = useState('');
  const [tab, setTab] = useState<'flow' | 'map'>('flow');
  const [metric, setMetric] = useState<Metric>('hours');
  const [laneBy, setLaneBy] = useState('');
  const [lateOnly, setLateOnly] = useState(false);
  const [open, setOpen] = useState<Set<string> | 'all'>('all'); // lanes shown work center by work center
  const [selected, setSelected] = useState<string | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [width, setWidth] = useState(0);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const r = await fetch('/api/schedule/flow');
      if (cancelled) return;
      if (!r.ok) return setError(r.status === 404 ? 'No schedule loaded — run the schedule first.' : `Could not load the plant flow (${r.status})`);
      const d: FlowData = await r.json();
      if (cancelled) return;
      setData(d);
      const lane = defaultLane(d.dimensions);
      const big = d.nodes.filter((n) => n.type === 'wc').length > FOLD_ABOVE;
      setLaneBy(lane);
      // a big plant opens with each lane folded into one card, or on its problems if it has no lanes
      setOpen(big && lane ? new Set() : 'all');
      setLateOnly(big && !lane && d.meta.lateOrders > 0);
    })().catch(() => !cancelled && setError('Could not load the plant flow.'));
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [data, tab]);

  const layout = useMemo(
    () => (data && width ? layoutFlow(data, { metric, laneBy, lateOnly, width, open }) : null),
    [data, metric, laneBy, lateOnly, width, open]
  );
  const byId = useMemo(() => new Map([...(data?.nodes ?? []), ...(layout?.nodes.values() ?? [])].map((n) => [n.id, n])), [data, layout]);
  const big = (data?.nodes.filter((n) => n.type === 'wc').length ?? 0) > FOLD_ABOVE;
  const laneNames = useMemo(() => (data && laneBy ? (data.sites[laneBy]?.values ?? []).map((v) => v.value) : []), [data, laneBy]);
  const anyFolded = open !== 'all' && laneNames.some((v) => !open.has(v));

  const changeLanes = (code: string) => {
    setLaneBy(code);
    setSelected(null);
    setOpen(big && code ? new Set() : 'all');
  };
  const toggleLane = useCallback(
    (value: string, show?: boolean) =>
      setOpen((cur) => {
        const next = new Set(cur === 'all' ? laneNames : cur);
        if (show ?? !next.has(value)) next.add(value);
        else next.delete(value);
        return next;
      }),
    [laneNames]
  );

  const select = useCallback(
    (id: string | null) => {
      setSelected(id);
      const box = id ? layout?.boxes.get(id) : null;
      const el = scrollRef.current;
      if (box && el && (box.y < el.scrollTop + 40 || box.y + box.h > el.scrollTop + el.clientHeight - 20)) {
        el.scrollTo({ top: Math.max(box.y - el.clientHeight / 3, 0), behavior: 'smooth' });
      }
    },
    [layout]
  );

  // a callout can point at a work center inside a folded lane, or one "problems only" hides
  const reveal = useCallback(
    (id: string) => {
      setTab('flow');
      if (layout && !layout.boxes.has(id)) {
        const lane = byId.get(id)?.dimensions?.[laneBy];
        if (lane && open !== 'all' && !open.has(lane)) toggleLane(lane, true);
        else setLateOnly(false);
      }
      select(id);
    },
    [layout, select, byId, laneBy, open, toggleLane]
  );
  useEffect(() => {
    if (selected) select(selected);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layout]);

  const active = selected ?? hover;
  const near = useMemo(() => {
    if (!active || !layout) return null;
    const ids = new Set([active]);
    for (const b of layout.bands) {
      if (b.link.source === active) ids.add(b.link.target);
      if (b.link.target === active) ids.add(b.link.source);
    }
    return ids;
  }, [active, layout]);

  const node = selected ? byId.get(selected) : undefined;

  return (
    <div className="sc3d-overlay pf-overlay">
      <div className="sc3d-header">
        <b>Plant flow</b>
        <span className="pf-seg">
          <button className={tab === 'flow' ? 'on' : ''} onClick={() => setTab('flow')}>
            Flow
          </button>
          <button className={tab === 'map' ? 'on' : ''} onClick={() => setTab('map')} title="Plants on a map, with the work that moves between them">
            Map
          </button>
        </span>
        {data && (
          <span className="sc3d-counts">
            {plural(data.meta.workCenters, 'work center')} · {plural(data.meta.orders, 'order')} ·{' '}
            <span style={{ color: '#ff8fa3' }}>{data.meta.lateOrders} late</span>
            {data.meta.revenueAtRisk > 0 && ` · ${money(data.meta.revenueAtRisk)} at risk`}
          </span>
        )}
        <span style={{ flex: 1 }} />
        {tab === 'flow' && data && (
          <>
            {data.dimensions.length > 0 && (
              <select className="sc3d-filter" value={laneBy} onChange={(e) => changeLanes(e.target.value)} title="Split the work centers into lanes">
                <option value="">Lanes: none</option>
                {data.dimensions.map((d) => (
                  <option key={d} value={d}>
                    Lanes: {d}
                  </option>
                ))}
              </select>
            )}
            {laneNames.length > 0 && (
              <button onClick={() => setOpen(anyFolded ? 'all' : new Set())} title="A folded lane is one card for all of its work centers">
                {anyFolded ? 'Open all lanes' : 'Fold lanes'}
              </button>
            )}
            <span className="pf-seg" title="What the bands and cards are sized by">
              <button className={metric === 'hours' ? 'on' : ''} onClick={() => setMetric('hours')}>
                Hours
              </button>
              <button className={metric === 'orders' ? 'on' : ''} onClick={() => setMetric('orders')}>
                Orders
              </button>
            </span>
            <button className={lateOnly ? 'on' : ''} onClick={() => setLateOnly((v) => !v)} title="Only work centers with late orders or held-up material">
              Problems only
            </button>
            <span className="sc3d-legend pf-legend" title="Band and card colour: the share of that work that is late">
              on time <span className="pf-ramp" /> late
            </span>
          </>
        )}
        <button onClick={onClose}>✕ Close</button>
      </div>
      {error ? (
        <div className="sc3d-error">{error}</div>
      ) : !data ? (
        <div className="sc3d-error" style={{ color: '#8a94a6' }}>
          Loading…
        </div>
      ) : tab === 'map' ? (
        <Suspense
          fallback={
            <div className="sc3d-error" style={{ color: '#8a94a6' }}>
              Loading the map…
            </div>
          }
        >
          <PlantMap
            data={data}
            onFilterDimension={(code, value) => {
              actions.onFilterDimension(code, value);
              onClose();
            }}
          />
        </Suspense>
      ) : (
        <div className="pf-body">
          <div className="pf-scroll" ref={scrollRef} onClick={() => setSelected(null)}>
            {layout && (
              <svg width={layout.width} height={layout.height} className="pf-svg">
                {layout.lanes.map((l) => (
                  <g key={l.name} className="pf-lane-g">
                    <rect className="pf-lane" x={layout.cols[1].x - 14} y={l.y} width={layout.cols[1].w + 28} height={l.h + 8} rx={8} />
                    {l.canClose && (
                      <rect
                        className="pf-lane-head"
                        x={layout.cols[1].x - 14}
                        y={l.y}
                        width={layout.cols[1].w + 28}
                        height={24}
                        rx={8}
                        onClick={(e) => {
                          e.stopPropagation();
                          toggleLane(l.name, false);
                        }}
                      >
                        <title>Fold this lane into one card</title>
                      </rect>
                    )}
                    <text className="pf-lane-name" x={layout.cols[1].x - 4} y={l.y + 16}>
                      {l.canClose ? '▾ ' : ''}
                      {trunc(l.name === NO_LANE ? `No ${laneBy}` : l.name, 22)}
                    </text>
                    <text className="pf-lane-meta" x={layout.cols[1].x + layout.cols[1].w + 4} y={l.y + 16} textAnchor="end">
                      {plural(l.count, 'work center')}
                      {l.late ? ` · ${plural(l.late, 'late order')}` : ''}
                    </text>
                  </g>
                ))}
                {layout.cols.map((c) => (
                  <text key={c.title} x={c.x} y={22} className="pf-col-title">
                    {c.title}
                  </text>
                ))}
                {layout.bands.map((b) => {
                  const on = !active || b.link.source === active || b.link.target === active;
                  const a = byId.get(b.link.source)!;
                  const z = byId.get(b.link.target)!;
                  return (
                    <path key={`${b.link.source}>${b.link.target}`} className={on ? 'pf-band' : 'pf-band dim'} d={bandPath(b)} stroke={lateColor(b.share)} strokeWidth={b.t}>
                      <title>
                        {`${a.label} → ${z.label}\n${hrs(Math.round(b.link.hours * 10) / 10)} · ${plural(b.link.orders, 'order')}${
                          b.link.lateOrders ? ` · ${b.link.lateOrders} late` : ''
                        }`}
                      </title>
                    </path>
                  );
                })}
                {[...layout.boxes.values()].map((box) => {
                  const n = box.node;
                  const [l1, l2, tone] = cardLines(n);
                  const badge = capacityBadge(n);
                  const cls = ['pf-card', n.id === selected ? 'sel' : '', near && !near.has(n.id) ? 'dim' : ''].join(' ');
                  return (
                    <g
                      key={n.id}
                      className={cls}
                      transform={`translate(${box.x},${box.y})`}
                      onMouseEnter={() => setHover(n.id)}
                      onMouseLeave={() => setHover(null)}
                      onClick={(e) => {
                        e.stopPropagation();
                        select(n.id === selected ? null : n.id);
                      }}
                    >
                      <rect className="pf-card-bg" width={box.w} height={box.h} rx={6} />
                      <rect width={4} height={box.h} rx={2} fill={accent(n)} />
                      <text x={14} y={19} className="pf-card-label">
                        {fit(n.label, box.w - 26 - (badge ? textWidth(badge.text, 10.5) + 10 : 0), 13)}
                      </text>
                      {badge && (
                        <text x={box.w - 10} y={19} textAnchor="end" className={badge.warn ? 'pf-card-badge warn' : 'pf-card-badge'}>
                          {badge.text}
                        </text>
                      )}
                      <text x={14} y={34} className="pf-card-sub">
                        {fit(l1, box.w - 24, 11.5)}
                      </text>
                      <text x={14} y={48} className={`pf-card-sub ${tone}`}>
                        {fit(l2, box.w - 24, 11.5)}
                      </text>
                    </g>
                  );
                })}
              </svg>
            )}
            {layout && layout.hidden > 0 && (
              <div className="pf-note">
                {plural(layout.hidden, 'work center')} with nothing late {layout.hidden === 1 ? 'is' : 'are'} hidden.{' '}
                <a onClick={() => setLateOnly(false)}>Show all</a>
              </div>
            )}
          </div>
          <aside className="pf-panel">
            {node ? (
              <Inspector
                node={node}
                byId={byId}
                links={layout?.links ?? data.links}
                metric={metric}
                onBack={() => setSelected(null)}
                onSelect={reveal}
                onOpenLane={(value) => {
                  setSelected(null);
                  toggleLane(value, true);
                }}
                actions={actions}
              />
            ) : (
              <Risks data={data} onSelect={reveal} />
            )}
          </aside>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- risk callouts
function Risks({ data, onSelect }: { data: FlowData; onSelect(id: string): void }) {
  const { singleMachine, poGates, customers } = data.risks;
  const empty = !singleMachine.length && !poGates.length && !customers.length;
  return (
    <>
      <div className="pf-title">Where the risk is</div>
      <div className="pf-muted">Click a line to find it in the flow.</div>
      {empty && <div className="pf-empty">Nothing stands out: no late single-machine work centers, no PO holding up several orders, no revenue at risk.</div>}
      {singleMachine.length > 0 && (
        <section>
          <h4>Single-machine work centers with the most late orders</h4>
          {singleMachine.map((r) => (
            <a key={r.id} className="pf-row" onClick={() => onSelect(r.id)}>
              <b>{r.label}</b>
              <span className="bad">{r.lateOrders} late</span>
              <span>{hrs(r.hours)}</span>
            </a>
          ))}
        </section>
      )}
      {poGates.length > 0 && (
        <section>
          <h4>One purchase order holding up many orders</h4>
          {poGates.map((r) => (
            <a key={r.id} className="pf-row" onClick={() => onSelect(r.id)}>
              <b>{r.label}</b>
              <span className="warn">{plural(r.orders, 'order')}</span>
              <span>
                {poLabel(r.po)}
                {r.poDate ? ` · due ${r.poDate}` : ''}
              </span>
            </a>
          ))}
        </section>
      )}
      {customers.length > 0 && (
        <section>
          <h4>Customers with the most revenue at risk</h4>
          {customers.map((r) => (
            <a key={r.id} className="pf-row" onClick={() => onSelect(r.id)}>
              <b>{r.label}</b>
              <span className="bad">{money(r.revenueAtRisk)}</span>
              <span>{r.lateOrders} late</span>
            </a>
          ))}
        </section>
      )}
      <section>
        <h4>How to read this</h4>
        <div className="pf-muted">
          Left: materials that are short or waiting on a purchase order. Middle: work centers. Right: who the work is for. A band is the work that
          connects two of them; the thicker it is, the more work, and the redder, the more of it is late.
        </div>
      </section>
    </>
  );
}

// ---------------------------------------------------------------- inspector
function Inspector({
  node,
  byId,
  links,
  metric,
  onBack,
  onSelect,
  onOpenLane,
  actions,
}: {
  node: FlowNode;
  byId: Map<string, FlowNode>;
  /** the bands as drawn: folded lanes are one end, not their work centers */
  links: FlowLink[];
  metric: Metric;
  onBack(): void;
  onSelect(id: string): void;
  onOpenLane(value: string): void;
  actions: PlantFlowActions;
}) {
  const middle = node.type === 'wc' || node.type === 'lane';
  const ends = (side: 'source' | 'target') =>
    links
      .filter((l) => l[side === 'source' ? 'target' : 'source'] === node.id)
      .map((l) => ({ l, other: byId.get(l[side])! }))
      .filter((x) => x.other)
      .sort((a, b) => valueOf(b.l, metric) - valueOf(a.l, metric));
  const upstream = ends('source'); // what feeds this
  const downstream = ends('target'); // what this feeds
  const go = (fn: () => void) => () => {
    fn();
    actions.onClose();
  };

  const linkRows = (title: string, rows: ReturnType<typeof ends>) =>
    rows.length > 0 && (
      <section>
        <h4>{title}</h4>
        {rows.slice(0, 8).map(({ l, other }) => (
          <a key={other.id} className="pf-row" onClick={() => onSelect(other.id)}>
            <b>{other.label}</b>
            <span className={l.lateOrders ? 'bad' : ''}>{l.lateOrders ? `${l.lateOrders} late` : 'on time'}</span>
            <span>
              {hrs(Math.round(l.hours * 10) / 10)} · {plural(l.orders, 'order')}
            </span>
          </a>
        ))}
        {rows.length > 8 && <div className="pf-muted">… and {rows.length - 8} more</div>}
      </section>
    );

  return (
    <>
      <a className="pf-back" onClick={onBack}>
        ‹ Risks
      </a>
      <div className="pf-kind">
        {node.type === 'wc' ? 'Work center' : node.type === 'lane' ? node.laneCode : node.type === 'material' ? 'Material' : 'Customer'}
      </div>
      <div className="pf-title">{node.label}</div>
      {node.type === 'lane' && <div className="pf-muted">{plural(node.wcCount ?? 0, 'work center')}, shown as one card</div>}
      {node.type === 'wc' && (
        <div className="pf-muted">
          {node.wcId} · {node.infinite ? 'unlimited capacity' : plural(node.machines ?? 1, 'machine')}
          {Object.entries(node.dimensions ?? {}).map(([k, v]) => (
            <span key={k} className="pf-chip">
              {k}: {v}
            </span>
          ))}
        </div>
      )}
      {node.type === 'material' && node.desc && <div className="pf-muted">{node.desc}</div>}

      <div className="pf-stats">
        {node.type === 'material' ? (
          <>
            <Stat label="Status" value={node.state === 'short' && !node.po ? 'Short' : 'Waiting on PO'} tone={node.state === 'short' ? 'bad' : 'warn'} />
            <Stat label={node.po ? poLabel(node.po) : 'Next receipt'} value={node.poDate ?? node.ready ?? (node.leadDays ? `lead ${node.leadDays}d` : '—')} />
            {node.onHand != null && <Stat label="On hand" value={node.onHand.toLocaleString()} />}
            {node.onPo != null && <Stat label="On order" value={node.onPo.toLocaleString()} />}
            <Stat label="Orders held up" value={String(node.orders)} />
          </>
        ) : (
          <>
            <Stat label="Load" value={hrs(node.hours)} sub={node.type === 'wc' && node.utilizationPct ? `${node.utilizationPct}% utilized` : undefined} />
            <Stat label="Orders" value={String(node.orders)} sub={node.type === 'wc' ? `${node.ops} operations` : undefined} />
            {node.type === 'customer' && node.revenue !== undefined && <Stat label="Open revenue" value={money(node.revenue)} />}
          </>
        )}
        <Stat label="Late orders" value={String(node.lateOrders)} tone={node.lateOrders ? 'bad' : 'good'} />
        <Stat label="Revenue at risk" value={money(node.revenueAtRisk)} tone={node.revenueAtRisk ? 'bad' : undefined} />
      </div>

      <div className="pf-actions">
        {node.type === 'wc' ? (
          <>
            <button onClick={go(() => actions.onFilterWorkCenter(node.wcId!))}>Filter the board to this</button>
            <button className="primary" onClick={go(() => actions.onPlanWorkCenter(node.wcId!))}>
              Plan this work center
            </button>
          </>
        ) : node.type === 'lane' ? (
          <>
            <button onClick={go(() => actions.onFilterDimension(node.laneCode!, node.laneValue!))}>Filter the board to this</button>
            <button className="primary" onClick={() => onOpenLane(node.laneValue!)}>
              Show its work centers
            </button>
          </>
        ) : (
          <button disabled={!node.orderIds?.length} onClick={go(() => actions.onFilterOrders(node.orderIds!, node.label))}>
            Filter the board to {node.type === 'material' ? 'the orders it holds up' : 'this customer'}
          </button>
        )}
      </div>

      {middle && linkRows('Held up by', upstream)}
      {middle && linkRows('Work is for', downstream)}
      {node.type === 'material' && linkRows('Holds up work at', downstream)}
      {node.type === 'customer' && linkRows('Made at', upstream)}

      {node.late.length > 0 && (
        <section>
          <h4>Late orders{node.lateOrders > node.late.length ? ` (worst ${node.late.length} of ${node.lateOrders})` : ', worst first'}</h4>
          {node.late.map((o) => (
            <a key={o.id} className="pf-order" onClick={() => actions.onDrill(o.id)} title="Open this order's supply lane">
              <b>{o.id}</b>
              <span className="bad">{o.daysLate}d late</span>
              <span>
                {o.item} · due {o.due}
                {o.customer && node.type !== 'customer' ? ` · ${o.customer}` : ''}
              </span>
            </a>
          ))}
        </section>
      )}
    </>
  );
}

export function Stat({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: 'bad' | 'warn' | 'good' }) {
  return (
    <div className="pf-stat">
      <span>{label}</span>
      <b className={tone}>{value}</b>
      {sub && <i>{sub}</i>}
    </div>
  );
}
