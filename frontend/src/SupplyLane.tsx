import { useEffect, useMemo, useState } from 'react';

type LaneNode = {
  id: string;
  type: 'order' | 'material' | 'po' | 'demand';
  label: string;
  desc?: string;
  qty?: number;
  due?: string;
  completes?: string;
  late?: boolean;
  focus?: boolean;
  ops?: number;
  progress?: number;
  workCenters?: string[];
  onHand?: number;
  onPo?: number;
  nextDate?: string | null;
  nextPo?: string;
  leadDays?: number;
  state?: 'ok' | 'po' | 'short';
  ship?: string | null;
  kind?: string;
};

type LaneLink = { source: string; target: string; type: string; qty?: number };

const CARD_W = 210;
const CARD_H = 58;
const COL_W = 300;
const ROW_GAP = 16;
const PAD = 28;
const HEADER_H = 34;

const LINK_COLOR: Record<string, string> = {
  supply: '#ff8fa3',
  demand: '#c792ea',
  po: '#5aa9ff',
  flow: '#f5b84e',
};

const accent = (n: LaneNode): string => {
  switch (n.type) {
    case 'order':
      return n.late ? '#ff5a6e' : '#3ecf72';
    case 'material':
      return n.state === 'ok' ? '#7fd4a8' : n.state === 'po' ? '#ffd166' : '#ff8fa3';
    case 'po':
      return '#5aa9ff';
    case 'demand':
      return '#c792ea';
  }
};

const fmt = (n?: number) => (n == null ? '—' : n >= 1000 ? Math.round(n).toLocaleString() : String(n));
const trunc = (s: string | undefined, n: number) => (s && s.length > n ? s.slice(0, n - 1) + '…' : s || '');

function subLines(n: LaneNode): [string, string] {
  if (n.type === 'order') return [trunc(n.desc, 28), `qty ${fmt(n.qty)} · due ${n.due}${n.late ? ' · LATE' : ''}`];
  if (n.type === 'material') {
    const status =
      n.state === 'ok'
        ? `on hand ${fmt(n.onHand)}`
        : n.state === 'po'
          ? `PO due ${n.nextDate ?? '—'}`
          : `SHORT · lead ${n.leadDays}d`;
    return [trunc(n.desc, 28), status];
  }
  if (n.type === 'po') return [trunc(n.desc, 28), `qty ${fmt(n.qty)}`];
  return [trunc(n.desc, 28), `qty ${fmt(n.qty)}${n.ship ? ` · ship ${n.ship}` : ''}`];
}

function tooltipLines(n: LaneNode): string[] {
  const rows: string[] = [];
  if (n.type === 'order') {
    rows.push(`Qty ${fmt(n.qty)} · ${n.ops} ops · ${n.progress || 0}% complete`);
    rows.push((n.workCenters || []).join(' → '));
    rows.push(`Due ${n.due} · completes ${n.completes ?? '—'}${n.late ? ' · LATE' : ''}`);
  } else if (n.type === 'material') {
    rows.push(`On hand ${fmt(n.onHand)} · on PO ${fmt(n.onPo)}`);
    if (n.nextDate) rows.push(`Next receipt ${n.nextDate}${n.nextPo ? ` (${n.nextPo})` : ''}`);
    else if (n.state === 'short') rows.push(`Short — lead ${n.leadDays}d, nothing on order`);
  } else if (n.type === 'po') {
    rows.push(`Purchase order · qty ${fmt(n.qty)} · ${n.desc}`);
  } else {
    rows.push(`${n.kind === 'transfer' ? 'Transfer' : 'Sales order'} · qty ${fmt(n.qty)}${n.ship ? ` · ship ${n.ship}` : ''}`);
  }
  return rows.filter(Boolean);
}

type Column = { title: string; nodes: LaneNode[] };

function buildColumns(nodes: LaneNode[], links: LaneLink[]): { columns: Column[]; pos: Map<string, { x: number; y: number }> } {
  const orders = nodes.filter((n) => n.type === 'order');
  const flow = links.filter((l) => l.type === 'flow');

  // longest-path layering of the order chain
  const level = new Map<string, number>(orders.map((o) => [o.id, 0]));
  for (let i = 0; i < orders.length; i++) {
    let changed = false;
    for (const l of flow) {
      const want = (level.get(l.source) ?? 0) + 1;
      if (want > (level.get(l.target) ?? 0)) {
        level.set(l.target, want);
        changed = true;
      }
    }
    if (!changed) break;
  }
  const maxLevel = Math.max(0, ...level.values());

  const byDue = (a: LaneNode, b: LaneNode) => (a.due || '').localeCompare(b.due || '') || a.label.localeCompare(b.label);
  const orderCols: Column[] = [];
  for (let lv = 0; lv <= maxLevel; lv++) {
    const col = orders.filter((o) => level.get(o.id) === lv).sort(byDue);
    if (col.length) orderCols.push({ title: maxLevel > 0 ? `PRODUCTION · STEP ${orderCols.length + 1}` : 'PRODUCTION', nodes: col });
  }

  // helper: average y-rank of linked nodes already placed, for straighter edges
  const rank = new Map<string, number>();
  const rankOf = (ids: string[]) => {
    const vals = ids.map((id) => rank.get(id)).filter((v): v is number => v != null);
    return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 1e9;
  };
  orderCols.forEach((c) => c.nodes.forEach((n, i) => rank.set(n.id, i)));

  const materials = nodes
    .filter((n) => n.type === 'material')
    .sort((a, b) => {
      const consumers = (id: string) => links.filter((l) => l.type === 'supply' && l.source === id).map((l) => l.target);
      return rankOf(consumers(a.id)) - rankOf(consumers(b.id)) || (a.state === 'short' ? -1 : 1);
    });
  materials.forEach((n, i) => rank.set(n.id, i));

  const pos = nodes
    .filter((n) => n.type === 'po')
    .sort((a, b) => {
      const mat = (id: string) => links.filter((l) => l.type === 'po' && l.source === id).map((l) => l.target);
      return rankOf(mat(a.id)) - rankOf(mat(b.id));
    });

  const demands = nodes
    .filter((n) => n.type === 'demand')
    .sort((a, b) => {
      const src = (id: string) => links.filter((l) => l.type === 'demand' && l.target === id).map((l) => l.source);
      return rankOf(src(a.id)) - rankOf(src(b.id)) || (a.ship || '').localeCompare(b.ship || '');
    });

  const columns: Column[] = [];
  if (pos.length) columns.push({ title: 'PURCHASE ORDERS', nodes: pos });
  if (materials.length) columns.push({ title: 'MATERIALS', nodes: materials });
  columns.push(...orderCols);
  if (demands.length) columns.push({ title: 'SALES / TRANSFER', nodes: demands });

  const posMap = new Map<string, { x: number; y: number }>();
  columns.forEach((col, ci) => {
    col.nodes.forEach((n, ri) => {
      posMap.set(n.id, { x: PAD + ci * COL_W, y: PAD + HEADER_H + ri * (CARD_H + ROW_GAP) });
    });
  });
  return { columns, pos: posMap };
}

export default function SupplyLane({
  orderId,
  onClose,
  onDrill,
}: {
  orderId: string;
  onClose: () => void;
  onDrill: (orderId: string) => void;
}) {
  const [data, setData] = useState<{ nodes: LaneNode[]; links: LaneLink[] } | null>(null);
  const [error, setError] = useState('');
  const [hover, setHover] = useState<{ node: LaneNode; x: number; y: number } | null>(null);

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setError('');
    (async () => {
      const r = await fetch(`/api/order/${encodeURIComponent(orderId)}/graph`);
      if (!r.ok) {
        if (!cancelled) setError(`Could not load supply chain (${r.status})`);
        return;
      }
      const d = await r.json();
      if (!cancelled) setData(d);
    })();
    return () => {
      cancelled = true;
    };
  }, [orderId]);

  const layout = useMemo(() => (data ? buildColumns(data.nodes, data.links) : null), [data]);

  const counts = useMemo(() => {
    if (!data) return null;
    return {
      orders: data.nodes.filter((n) => n.type === 'order').length,
      materials: data.nodes.filter((n) => n.type === 'material').length,
      demands: data.nodes.filter((n) => n.type === 'demand').length,
    };
  }, [data]);

  const width = layout ? PAD * 2 + layout.columns.length * COL_W - (COL_W - CARD_W) : 0;
  const height = layout
    ? PAD * 2 + HEADER_H + Math.max(...layout.columns.map((c) => c.nodes.length)) * (CARD_H + ROW_GAP)
    : 0;

  return (
    <div className="sc3d-overlay">
      <div className="sc3d-header">
        <b>Supply lane · {orderId}</b>
        {counts && (
          <span className="sc3d-counts">
            {counts.orders} orders · {counts.materials} materials · {counts.demands} demand docs
          </span>
        )}
        <span className="sc3d-legend">
          <i style={{ background: '#3ecf72' }} /> order <i style={{ background: '#ff5a6e' }} /> late
          <i style={{ background: '#ffd166' }} /> material (PO due) <i style={{ background: '#ff8fa3' }} /> short
          <i style={{ background: '#5aa9ff' }} /> PO <i style={{ background: '#c792ea' }} /> sales/transfer
        </span>
        <span className="spacer" />
        <span className="sc3d-hint">hover for detail · click an order to re-center</span>
        <button onClick={onClose}>✕ Close</button>
      </div>
      {error ? (
        <div className="sc3d-error">{error}</div>
      ) : !layout || !data ? (
        <div className="sc3d-error" style={{ color: '#8a94a6' }}>
          Loading…
        </div>
      ) : (
        <div className="lane-scroll">
          <svg width={width} height={height} className="lane-svg">
            {/* edges under nodes */}
            {data.links.map((l, i) => {
              const s = layout.pos.get(l.source);
              const t = layout.pos.get(l.target);
              if (!s || !t) return null;
              const x1 = s.x + CARD_W;
              const y1 = s.y + CARD_H / 2;
              const x2 = t.x;
              const y2 = t.y + CARD_H / 2;
              const mx = (x1 + x2) / 2;
              return (
                <path
                  key={i}
                  className="lane-edge"
                  d={`M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`}
                  stroke={LINK_COLOR[l.type] || '#5d6678'}
                />
              );
            })}
            {/* column headers */}
            {layout.columns.map((c, ci) => (
              <text key={c.title + ci} x={PAD + ci * COL_W} y={PAD + 12} className="lane-col-title">
                {c.title}
              </text>
            ))}
            {/* node cards */}
            {data.nodes.map((n) => {
              const p = layout.pos.get(n.id);
              if (!p) return null;
              const [l1, l2] = subLines(n);
              const col = accent(n);
              const clickable = n.type === 'order' && !n.focus;
              return (
                <g
                  key={n.id}
                  transform={`translate(${p.x},${p.y})`}
                  className={`lane-card${n.focus ? ' focus' : ''}${clickable ? ' clickable' : ''}`}
                  onMouseMove={(e) => setHover({ node: n, x: e.clientX, y: e.clientY })}
                  onMouseLeave={() => setHover(null)}
                  onClick={() => clickable && onDrill(n.id)}
                >
                  <rect width={CARD_W} height={CARD_H} rx={6} className="lane-card-bg" style={n.focus ? { stroke: '#fff' } : { stroke: '#2a3040' }} />
                  <rect width={3} height={CARD_H} rx={1.5} fill={col} />
                  <text x={12} y={17} className="lane-card-label" fill={n.focus ? '#fff' : col}>
                    {n.label}
                  </text>
                  <text x={12} y={32} className="lane-card-sub">
                    {l1}
                  </text>
                  <text x={12} y={46} className="lane-card-sub" fill={n.type === 'material' && n.state !== 'ok' ? col : undefined}>
                    {l2}
                  </text>
                  {n.type === 'order' && (n.progress || 0) > 0 && (
                    <>
                      <rect x={12} y={CARD_H - 7} width={CARD_W - 54} height={3} rx={1.5} fill="#2a3040" />
                      <rect x={12} y={CARD_H - 7} width={(CARD_W - 54) * Math.min(n.progress!, 100) / 100} height={3} rx={1.5} fill="#7fd4a8" />
                      <text x={CARD_W - 12} y={CARD_H - 4} className="lane-card-pct" textAnchor="end">
                        {n.progress}%
                      </text>
                    </>
                  )}
                </g>
              );
            })}
          </svg>
          {hover && (
            <div className="lane-tooltip" style={{ left: hover.x + 14, top: hover.y + 14 }}>
              <b>{hover.node.label}</b>
              {hover.node.desc ? ` — ${hover.node.desc}` : ''}
              {tooltipLines(hover.node).map((t, i) => (
                <div key={i}>{t}</div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
