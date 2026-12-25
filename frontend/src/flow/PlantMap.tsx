// Plants on a US map, with arcs for the work that moves between them.
// A plant is a value of one work-center dimension; where it sits is set by the planner.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { geoAlbers, geoAlbersUsa, geoPath } from 'd3-geo';
import { feature } from 'topojson-client';
import statesUrl from 'us-atlas/states-albers-10m.json?url';
import { guessLocation } from './cities';
import { Stat } from './PlantFlow';
import { hrs, lateColor, money, plural, type FlowData, type SiteValue, type Transfer } from './model';

const W = 975; // us-atlas "albers" files are already projected to this box
const H = 610;
const usa = geoAlbersUsa().scale(1300).translate([W / 2, H / 2]);
const lower48 = geoAlbers().scale(1300).translate([W / 2, H / 2]); // also places Mexico and Canada

type Loc = { lat: number; lon: number };
type Settings = { dimension: string; locations: Record<string, Loc> };

const project = (l: Loc): [number, number] | null => usa([l.lon, l.lat]) ?? lower48([l.lon, l.lat]);
const unproject = (x: number, y: number): Loc | null => {
  const p = usa.invert?.([x, y]) ?? lower48.invert?.([x, y]);
  return p ? { lon: Math.round(p[0] * 1000) / 1000, lat: Math.round(p[1] * 1000) / 1000 } : null;
};

const PLANT_DIMS = ['FACILITY', 'PLANT', 'SITE', 'LOCATION'];

export default function PlantMap({ data, onFilterDimension }: { data: FlowData; onFilterDimension(code: string, value: string): void }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [states, setStates] = useState<string[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [placing, setPlacing] = useState<string | null>(null);
  const [drag, setDrag] = useState<{ value: string; x: number; y: number; moved: boolean } | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);

  useEffect(() => {
    fetch('/api/settings/plants')
      .then((r) => (r.ok ? r.json() : { dimension: '', locations: {} }))
      .then(setSettings)
      .catch(() => setSettings({ dimension: '', locations: {} }));
    fetch(statesUrl)
      .then((r) => r.json())
      .then((topo) => {
        const path = geoPath();
        const fc = feature(topo, topo.objects.states) as unknown as { features: GeoJSON.Feature[] };
        setStates(fc.features.map((f) => path(f) || ''));
      })
      .catch(() => setStates([]));
  }, []);

  const save = useCallback((next: Settings) => {
    setSettings(next);
    fetch('/api/settings/plants', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(next) }).catch(() => undefined);
  }, []);

  const dimension = useMemo(() => {
    if (!settings) return '';
    if (settings.dimension && data.dimensions.includes(settings.dimension)) return settings.dimension;
    return PLANT_DIMS.find((d) => data.dimensions.includes(d)) ?? '';
  }, [settings, data]);

  const site = dimension ? data.sites[dimension] : undefined;
  const plants = useMemo(() => {
    const values = site?.values ?? [];
    return values.map((v) => {
      const saved = settings?.locations[v.value];
      const loc = saved ?? guessLocation(v.value);
      const moving = drag?.moved && drag.value === v.value ? ([drag.x, drag.y] as [number, number]) : null;
      return { v, guessed: !saved && !!loc, xy: moving ?? (loc ? project(loc) : null) };
    });
  }, [site, settings, drag]);
  const at = useMemo(() => new Map(plants.filter((p) => p.xy).map((p) => [p.v.value, p.xy!])), [plants]);
  const unplaced = plants.filter((p) => !p.xy);
  const maxHours = Math.max(1, ...plants.map((p) => p.v.hours));
  const transfers = (site?.transfers ?? []).filter((t) => at.has(t.from) && at.has(t.to));
  const maxMove = Math.max(1, ...transfers.map((t) => t.orders));
  const radius = (v: SiteValue) => 8 + 18 * Math.sqrt(v.hours / maxHours);

  const svgPoint = (e: { clientX: number; clientY: number }): [number, number] | null => {
    const svg = svgRef.current;
    const ctm = svg?.getScreenCTM();
    if (!svg || !ctm) return null;
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(ctm.inverse());
    return [p.x, p.y];
  };

  const placeAt = (value: string, x: number, y: number) => {
    const loc = unproject(x, y);
    if (loc && settings) save({ dimension, locations: { ...settings.locations, [value]: loc } });
  };

  const sel = selected ? plants.find((p) => p.v.value === selected)?.v : undefined;

  return (
    <div className="pf-body">
      <div className="pf-map-holder">
        <svg
          ref={svgRef}
          className={placing ? 'pf-map placing' : 'pf-map'}
          viewBox={`-12 -8 ${W + 24} ${H + 16}`}
          preserveAspectRatio="xMidYMid meet"
          onClick={(e) => {
            const p = svgPoint(e);
            if (placing && p) {
              placeAt(placing, p[0], p[1]);
              setSelected(placing);
              setPlacing(null);
            } else setSelected(null);
          }}
          onPointerMove={(e) => {
            const p = drag && svgPoint(e);
            // a click is not a move: only a real drag changes where the plant is
            if (drag && p && (drag.moved || Math.hypot(p[0] - drag.x, p[1] - drag.y) > 3)) setDrag({ value: drag.value, x: p[0], y: p[1], moved: true });
          }}
          onPointerUp={() => {
            if (drag?.moved) placeAt(drag.value, drag.x, drag.y);
            setDrag(null);
          }}
        >
          {states.map((d, i) => (
            <path key={i} className="pf-state" d={d} />
          ))}
          {transfers.map((t) => (
            <Arc key={`${t.from}>${t.to}`} t={t} a={at.get(t.from)!} b={at.get(t.to)!} width={1.5 + (8 * t.orders) / maxMove} dim={!!selected && t.from !== selected && t.to !== selected} />
          ))}
          {plants.map(
            (p) =>
              p.xy && (
                <g
                  key={p.v.value}
                  className={`pf-plant${p.v.value === selected ? ' sel' : ''}${p.guessed ? ' guessed' : ''}`}
                  transform={`translate(${p.xy[0]},${p.xy[1]})`}
                  onClick={(e) => {
                    e.stopPropagation();
                    setSelected(p.v.value);
                  }}
                  onPointerDown={(e) => {
                    (e.currentTarget as Element).setPointerCapture(e.pointerId);
                    setDrag({ value: p.v.value, x: p.xy![0], y: p.xy![1], moved: false });
                  }}
                >
                  <title>Drag to move this plant</title>
                  <circle r={radius(p.v)} fill={lateColor(p.v.orders ? p.v.lateOrders / p.v.orders : 0)} />
                  <text className="pf-plant-name" y={-radius(p.v) - 6} textAnchor="middle">
                    {p.v.value}
                  </text>
                  <text className="pf-plant-sub" y={radius(p.v) + 14} textAnchor="middle">
                    {hrs(p.v.hours)}
                    {p.v.lateOrders ? ` · ${p.v.lateOrders} late` : ''}
                  </text>
                </g>
              )
          )}
        </svg>
        {placing && <div className="pf-map-hint">Click the map where {placing} is.</div>}
      </div>
      <aside className="pf-panel">
        <div className="pf-title">Plants</div>
        {data.dimensions.length === 0 ? (
          <div className="pf-empty">
            No work-center dimensions are synced, so Takt cannot tell which plant a work center is in. Give work centers a default dimension for the
            plant and it will appear here.
          </div>
        ) : (
          <>
            <label className="pf-field">
              A plant is a value of
              <select
                className="sc3d-filter"
                value={dimension}
                onChange={(e) => {
                  setSelected(null);
                  save({ dimension: e.target.value, locations: settings?.locations ?? {} });
                }}
              >
                <option value="">Choose a dimension…</option>
                {data.dimensions.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </label>
            {!dimension && <div className="pf-empty">Pick the work-center dimension that says which plant a work center is in.</div>}
            {dimension && plants.length < 2 && (
              <div className="pf-empty">
                {plants.length === 1 ? `Only one plant (${plants[0].v.value}), so` : 'No work center carries this dimension, so'} there is no work moving
                between plants to draw.
              </div>
            )}
            {unplaced.length > 0 && (
              <section>
                <h4>Not on the map yet</h4>
                <div className="pf-muted">Pick a plant, then click the map where it is.</div>
                <div className="pf-tray">
                  {unplaced.map((p) => (
                    <button key={p.v.value} className={placing === p.v.value ? 'on' : ''} onClick={() => setPlacing(placing === p.v.value ? null : p.v.value)}>
                      {p.v.value}
                    </button>
                  ))}
                </div>
              </section>
            )}
            {plants.some((p) => p.guessed) && <div className="pf-muted">Plants with a dashed ring were placed by their name. Drag one to move it.</div>}

            {sel ? (
              <>
                <a className="pf-back" onClick={() => setSelected(null)}>
                  ‹ All plants
                </a>
                <div className="pf-kind">
                  {dimension}
                </div>
                <div className="pf-title">{sel.value}</div>
                <div className="pf-stats">
                  <Stat label="Load" value={hrs(sel.hours)} sub={plural(sel.workCenters.length, 'work center')} />
                  <Stat label="Orders" value={String(sel.orders)} />
                  <Stat label="Late orders" value={String(sel.lateOrders)} tone={sel.lateOrders ? 'bad' : 'good'} />
                  <Stat label="Revenue at risk" value={money(sel.revenueAtRisk)} tone={sel.revenueAtRisk ? 'bad' : undefined} />
                </div>
                <div className="pf-actions">
                  <button onClick={() => onFilterDimension(dimension, sel.value)}>Filter the board to this plant</button>
                </div>
                <Moves title="Sends work to" rows={(site?.transfers ?? []).filter((t) => t.from === sel.value)} other={(t) => t.to} onSelect={setSelected} />
                <Moves title="Receives work from" rows={(site?.transfers ?? []).filter((t) => t.to === sel.value)} other={(t) => t.from} onSelect={setSelected} />
                <section>
                  <h4>Work centers</h4>
                  <div className="pf-muted">{sel.workCenters.join(' · ')}</div>
                </section>
              </>
            ) : (
              dimension && (
                <>
                  <section>
                    <h4>{plural(plants.length, 'plant')}</h4>
                    {plants.map((p) => (
                      <a key={p.v.value} className="pf-row" onClick={() => setSelected(p.v.value)}>
                        <b>{p.v.value}</b>
                        <span className={p.v.lateOrders ? 'bad' : ''}>{p.v.lateOrders ? `${p.v.lateOrders} late` : 'on time'}</span>
                        <span>
                          {hrs(p.v.hours)} · {plural(p.v.orders, 'order')}
                        </span>
                      </a>
                    ))}
                  </section>
                  <Moves
                    title="Work moving between plants"
                    rows={[...(site?.transfers ?? [])].sort((a, b) => b.orders - a.orders)}
                    other={(t) => `${t.from} → ${t.to}`}
                    onSelect={(v) => setSelected(v.split(' → ')[0])}
                  />
                </>
              )
            )}
          </>
        )}
      </aside>
    </div>
  );
}

function Moves({ title, rows, other, onSelect }: { title: string; rows: Transfer[]; other(t: Transfer): string; onSelect(v: string): void }) {
  if (!rows.length) return null;
  return (
    <section>
      <h4>{title}</h4>
      {rows.slice(0, 10).map((t) => (
        <a key={`${t.from}>${t.to}`} className="pf-row" onClick={() => onSelect(other(t))}>
          <b>{other(t)}</b>
          <span className={t.lateOrders ? 'bad' : ''}>{t.lateOrders ? `${t.lateOrders} late` : 'on time'}</span>
          <span>{plural(t.orders, 'order')}</span>
        </a>
      ))}
    </section>
  );
}

/** A curved arrow from plant a to plant b; the two directions bow opposite ways. */
function Arc({ t, a, b, width, dim }: { t: Transfer; a: [number, number]; b: [number, number]; width: number; dim: boolean }) {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const len = Math.hypot(dx, dy) || 1;
  const bow = Math.min(len * 0.22, 70);
  const cx = (a[0] + b[0]) / 2 - (dy / len) * bow;
  const cy = (a[1] + b[1]) / 2 + (dx / len) * bow;
  // point and direction at 60% along the curve, for the arrowhead and the label
  const k = 0.6;
  const px = (1 - k) * (1 - k) * a[0] + 2 * (1 - k) * k * cx + k * k * b[0];
  const py = (1 - k) * (1 - k) * a[1] + 2 * (1 - k) * k * cy + k * k * b[1];
  const angle = (Math.atan2(2 * (1 - k) * (cy - a[1]) + 2 * k * (b[1] - cy), 2 * (1 - k) * (cx - a[0]) + 2 * k * (b[0] - cx)) * 180) / Math.PI;
  const color = lateColor(t.orders ? t.lateOrders / t.orders : 0);
  const head = 5 + width;
  return (
    <g className={dim ? 'pf-arc dim' : 'pf-arc'}>
      <path d={`M ${a[0]} ${a[1]} Q ${cx} ${cy} ${b[0]} ${b[1]}`} stroke={color} strokeWidth={width} />
      <path d={`M ${head} 0 L ${-head} ${-head * 0.7} L ${-head} ${head * 0.7} Z`} fill={color} transform={`translate(${px},${py}) rotate(${angle})`} />
      <text x={px - (dy / len) * (head + 8)} y={py + (dx / len) * (head + 8) + 4} textAnchor="middle">
        {t.orders}
      </text>
      <title>{`${t.from} → ${t.to}\n${plural(t.orders, 'order')}${t.lateOrders ? ` · ${t.lateOrders} late` : ''}`}</title>
    </g>
  );
}
