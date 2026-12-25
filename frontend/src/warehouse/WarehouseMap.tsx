import { useMemo, useState } from 'react';
import type { Json } from './api';
import { num } from './api';

export type MapMode = 'occupancy' | 'velocity' | 'age' | 'replen' | 'cost' | 'role';

export const MAP_MODES: { id: MapMode; label: string; hint: string }[] = [
  { id: 'occupancy', label: 'Occupancy', hint: 'How full each bin is' },
  { id: 'velocity', label: 'Pick heat', hint: 'Pick lines per face over the history window' },
  { id: 'replen', label: 'Replenishment', hint: 'Faces below minimum or on count hold' },
  { id: 'age', label: 'Stock age', hint: 'Days since the newest receipt into the bin' },
  { id: 'cost', label: 'Travel cost', hint: 'Round trip from the dock, plus reach penalty' },
  { id: 'role', label: 'Bin role', hint: 'What Business Central lets each bin do' },
];

const EMPTY = '#222935';
const ROLE_COLOR: Record<string, string> = {
  pick: '#4fc17a', bulk: '#5aa2e0', receive: '#b58cf0', ship: '#f0a638', qc: '#e4645f',
  adjust: '#8a94a6', blocked: '#e4645f', dedicated: '#d98bd0', production: '#48c6c0',
};
const ROLE_LABEL: Record<string, string> = {
  pick: 'Pick face', bulk: 'Reserve', receive: 'Receiving', ship: 'Shipping', qc: 'Quality hold',
  adjust: 'Adjustment', blocked: 'Blocked', dedicated: 'Dedicated', production: 'To production',
};

function mix(a: [number, number, number], b: [number, number, number], t: number): string {
  const k = Math.max(0, Math.min(1, t));
  const c = a.map((v, i) => Math.round(v + (b[i] - v) * k));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}
const COLD: [number, number, number] = [38, 58, 82];
const TEAL: [number, number, number] = [72, 198, 192];
const HOT: [number, number, number] = [240, 166, 56];
const RED: [number, number, number] = [228, 100, 95];
const GREEN: [number, number, number] = [79, 193, 122];

function color(b: Json, mode: MapMode, maxPicks: number, maxCost: number): string {
  switch (mode) {
    case 'occupancy':
      return b.qty > 0 ? mix(COLD, TEAL, 0.25 + 0.75 * b.fill) : EMPTY;
    case 'velocity':
      if (!b.picks) return b.role === 'pick' && b.qty > 0 ? '#2a3442' : EMPTY;
      return b.picks / maxPicks < 0.5
        ? mix(COLD, HOT, (b.picks / maxPicks) * 2)
        : mix(HOT, RED, (b.picks / maxPicks - 0.5) * 2);
    case 'replen':
      if (b.hold) return '#d98bd0';
      if (b.below_min) return '#e4645f';
      if (b.role === 'pick' && b.qty > 0) return '#2f6f4a';
      if (b.role === 'bulk' && b.qty > 0) return '#2f5478';
      return EMPTY;
    case 'age':
      if (b.age == null) return EMPTY;
      return b.age < 30 ? '#2f6f4a' : b.age < 90 ? '#8a8f3a' : b.age < 180 ? '#c98a2e' : '#e4645f';
    case 'cost':
      if (!b.racked || b.role !== 'pick') return EMPTY;
      return mix(GREEN, RED, maxCost > 0 ? b.cost / maxCost : 0);
    case 'role':
      return ROLE_COLOR[b.role] ? `${ROLE_COLOR[b.role]}${b.qty > 0 ? '' : '55'}` : EMPTY;
  }
}

function Legend({ mode, maxPicks }: { mode: MapMode; maxPicks: number }) {
  const sw = (c: string, label: string) => (
    <span className="wm-key" key={label}>
      <i style={{ background: c }} />
      {label}
    </span>
  );
  const ramp = (from: string, to: string, lo: string, hi: string) => (
    <span className="wm-key">
      {lo}
      <i className="wm-ramp" style={{ background: `linear-gradient(90deg, ${from}, ${to})` }} />
      {hi}
    </span>
  );
  if (mode === 'occupancy') return <>{sw(EMPTY, 'Empty')}{ramp(mix(COLD, TEAL, 0.25), mix(COLD, TEAL, 1), 'Light', 'Full')}</>;
  if (mode === 'velocity') return <>{sw(EMPTY, 'No picks')}{ramp(mix(COLD, HOT, 0.2), mix(HOT, RED, 1), '1', `${num(maxPicks)} picks`)}</>;
  if (mode === 'replen') return <>{sw('#e4645f', 'Below minimum')}{sw('#d98bd0', 'Count hold')}{sw('#2f6f4a', 'Pick face OK')}{sw('#2f5478', 'Reserve stock')}</>;
  if (mode === 'age') return <>{sw('#2f6f4a', '< 30 days')}{sw('#8a8f3a', '30–90')}{sw('#c98a2e', '90–180')}{sw('#e4645f', '180+')}</>;
  if (mode === 'cost') return <>{ramp(mix(GREEN, RED, 0), mix(GREEN, RED, 1), 'Near dock', 'Far')}{sw(EMPTY, 'Not a pick face')}</>;
  return <>{Object.keys(ROLE_COLOR).map((r) => sw(ROLE_COLOR[r], ROLE_LABEL[r]))}</>;
}

type Props = {
  data: Json;
  mode: MapMode;
  route?: string[]; // pick walk: bins in visiting order
  moves?: { from: string; to: string }[]; // re-slotting / replenishment arrows
  compact?: boolean;
};

export default function WarehouseMap({ data, mode, route, moves, compact }: Props) {
  const [tip, setTip] = useState<{ b: Json; x: number; y: number } | null>(null);
  const geo = useMemo(() => {
    const L = data.layout;
    const aisles: string[] = L.aisles;
    // one column per level and, where bin codes carry one, per position in the bay
    const perLevel = Math.max(L.max_position ?? 1, 1);
    const levels = Math.max(L.max_level, 1) * perLevel;
    const s = 16; // cell size
    const g = 1;
    const pad = 26;
    const block = levels * (s + g) - g;
    const gap = 22;
    const rackH = L.max_bay * (s + g);
    const top = 30;
    const rowH = rackH + 34;
    // a long building (many aisles, several positions per bay) would be a thin unreadable strip:
    // run the aisles on over as many rows as it takes to keep the drawing a usable shape
    const wide = (n: number) => n * block + Math.max(n - 1, 0) * gap;
    let rows = 1;
    while (rows < aisles.length && wide(Math.ceil(aisles.length / rows)) / (rows * rowH) > 3.2) rows += 1;
    const perRow = Math.max(Math.ceil(aisles.length / rows), 1);
    const rackW = wide(perRow);
    const inner = Math.max(rackW, 360);
    const dockY = top + rows * rowH;
    const width = inner + pad * 2;
    const aisleX = (a: string) => pad + (aisles.indexOf(a) % perRow) * (block + gap);
    const aisleY = (a: string) => top + Math.floor(Math.max(aisles.indexOf(a), 0) / perRow) * rowH;
    const pos = new Map<string, { x: number; y: number; w: number; h: number; cx: number; cy: number }>();
    const staging = data.bins.filter((b: Json) => !b.racked);
    // floor and staging bins: one spread row when they fit, otherwise a grid under the dock wall
    const fits = staging.length * 84 <= inner + 8;
    const k = rows > 1 || !fits ? Math.min(Math.max(width / 1100, 1), 2.2) : 1; // keeps text legible on a big drawing
    const chipW = fits ? 76 : 96 * k;
    const chipH = 26 * k;
    const perLine = fits ? Math.max(staging.length, 1) : Math.max(Math.floor((inner + 8 * k) / (chipW + 8 * k)), 1);
    const lines = Math.max(Math.ceil(staging.length / perLine), 1);
    for (const b of data.bins as Json[]) {
      if (b.racked) {
        const x = aisleX(b.aisle) + ((b.level - 1) * perLevel + Math.max(b.position ?? 1, 1) - 1) * (s + g);
        const y = aisleY(b.aisle) + (L.max_bay - b.bay) * (s + g);
        pos.set(b.code, { x, y, w: s, h: s, cx: x + s / 2, cy: y + s / 2 });
      } else {
        const i = staging.indexOf(b);
        const col = i % perLine;
        const x = pad + (perLine > 1 ? (col / (perLine - 1)) * (inner - chipW) : (inner - chipW) / 2);
        const y = dockY + Math.floor(i / perLine) * (chipH + 8 * k);
        pos.set(b.code, { x, y, w: chipW, h: chipH, cx: x + chipW / 2, cy: y + chipH / 2 });
      }
    }
    const height = dockY + lines * (chipH + 8 * k) + 12;
    const maxCost = Math.max(...(data.bins as Json[]).map((b) => (b.role === 'pick' ? b.cost : 0)), 1);
    const chars = Math.floor(chipW / (5.4 * k)); // what fits on a chip at this text size
    return { aisles, block, width, height, top, rackH, dockY, pad, aisleX, aisleY, pos, maxCost, rackW, rows, k, chars };
  }, [data]);

  const maxPicks = Math.max(data.summary.max_picks, 1);
  const routePts = (route ?? []).map((c) => geo.pos.get(c)).filter(Boolean) as { cx: number; cy: number }[];
  const dock = geo.pos.get(
    (data.bins as Json[]).find((b) => b.role === 'ship')?.code ?? '',
  ) ?? { cx: geo.width / 2, cy: geo.dockY };
  const path = routePts.length
    ? `M ${dock.cx} ${dock.cy} ` + routePts.map((p) => `L ${p.cx} ${p.cy}`).join(' ') + ` L ${dock.cx} ${dock.cy}`
    : '';
  const dim = routePts.length > 0 || (moves?.length ?? 0) > 0;
  const lit = new Set<string>([...(route ?? []), ...(moves ?? []).flatMap((m) => [m.from, m.to])]);

  return (
    <div className={`wm ${compact ? 'compact' : ''}`}>
      <svg viewBox={`0 0 ${geo.width} ${geo.height}`} className="wm-svg" style={geo.rows > 1 ? { maxHeight: 'none' } : undefined} onMouseLeave={() => setTip(null)}>
        <defs>
          <marker id="wm-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" fill="#f0a638" />
          </marker>
        </defs>
        {geo.aisles.map((a) => (
          <g key={a}>
            <rect x={geo.aisleX(a) - 3} y={geo.aisleY(a) - 3} width={geo.block + 6} height={geo.rackH + 5} rx={4} className="wm-rack" />
            <text x={geo.aisleX(a) + geo.block / 2} y={geo.aisleY(a) - 10} className="wm-aisle" style={{ fontSize: 10 * geo.k }}>{a}</text>
          </g>
        ))}
        <line x1={geo.pad - 8} x2={geo.width - geo.pad + 8} y1={geo.dockY - 12} y2={geo.dockY - 12} className="wm-wall" />
        <text x={geo.pad - 8} y={geo.dockY - 17} className="wm-walltext" style={{ fontSize: 8.5 * geo.k }}>{geo.rows > 1 ? 'FLOOR AND STAGING BINS' : 'DOCK WALL'}</text>
        {(data.bins as Json[]).map((b) => {
          const p = geo.pos.get(b.code)!;
          const fill = color(b, mode, maxPicks, geo.maxCost);
          const faded = dim && !lit.has(b.code);
          return (
            <g key={b.code} opacity={faded ? 0.28 : 1}
              onMouseMove={(e) => setTip({ b, x: e.clientX, y: e.clientY })}>
              <rect x={p.x} y={p.y} width={p.w} height={p.h} rx={b.racked ? 2 : 5} fill={fill}
                className={`wm-bin ${b.racked ? '' : 'stage'} ${lit.has(b.code) ? 'lit' : ''}`} />
              {!b.racked && (
                <text x={p.cx} y={p.cy + 3.5 * geo.k} className="wm-stage" style={{ fontSize: 9 * geo.k }}>
                  {b.code.length > geo.chars ? `${b.code.slice(0, geo.chars - 1)}…` : b.code}
                </text>
              )}
            </g>
          );
        })}
        {path && <path d={path} className="wm-route" />}
        {routePts.map((p, i) => (
          <g key={i}>
            <circle cx={p.cx} cy={p.cy} r={7} className="wm-stop" />
            <text x={p.cx} y={p.cy + 3} className="wm-stopn">{i + 1}</text>
          </g>
        ))}
        {(moves ?? []).map((m, i) => {
          const a = geo.pos.get(m.from);
          const b = geo.pos.get(m.to);
          if (!a || !b) return null;
          const mx = (a.cx + b.cx) / 2;
          const my = Math.min(a.cy, b.cy) - 18 - (i % 3) * 6;
          return <path key={i} d={`M ${a.cx} ${a.cy} Q ${mx} ${my} ${b.cx} ${b.cy}`} className="wm-move" markerEnd="url(#wm-arrow)" />;
        })}
      </svg>
      {!compact && (
        <div className="wm-legend">
          <Legend mode={mode} maxPicks={maxPicks} />
          <span className="wm-key hint">
            {geo.rows > 1
              ? `Aisles run on over ${geo.rows} rows. Each rack shows its levels left to right, floor level first; bay 1 is at the bottom.`
              : 'Each rack shows its levels left to right, floor level first. Bay 1 is at the dock wall.'}
          </span>
        </div>
      )}
      {tip && (
        <div className="wm-tip" style={{ left: Math.min(tip.x + 14, window.innerWidth - 300), top: tip.y + 14 }}>
          <div className="wm-tip-h">
            <b>{tip.b.code}</b>
            <span>{ROLE_LABEL[tip.b.role] ?? tip.b.role} · {tip.b.zone || 'no zone'}</span>
          </div>
          {tip.b.racked && <div className="wm-tip-sub">Ranking {tip.b.ranking} · {num(tip.b.cost, 0)} m round trip</div>}
          {tip.b.items.length === 0 && <div className="wm-tip-sub">Empty</div>}
          {tip.b.items.slice(0, 6).map((it: Json) => (
            <div className="wm-tip-row" key={it.item_no}>
              <span>{it.item_no}{it.abc ? ` · ${it.abc}` : ''}{it.fixed ? ' · fixed' : ''}</span>
              <b>{num(it.qty)}{it.max > 0 ? ` / ${num(it.max)}` : ''}</b>
              <em>{it.description}</em>
            </div>
          ))}
          {tip.b.items.length > 6 && <div className="wm-tip-sub">+{tip.b.items.length - 6} more items</div>}
          {tip.b.picks > 0 && <div className="wm-tip-sub">{num(tip.b.picks)} picks in the history window</div>}
          {tip.b.age != null && <div className="wm-tip-sub">Newest receipt {tip.b.age} days ago</div>}
          {tip.b.below_min && <div className="wm-tip-warn">Below minimum</div>}
          {tip.b.hold && <div className="wm-tip-warn">On count hold after a short pick</div>}
        </div>
      )}
    </div>
  );
}
