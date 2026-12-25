// Plant flow data and layout: three columns (materials, work centers, customers)
// joined by bands sized by hours or orders and coloured by how much of it is late.

export type LateRow = { id: string; item: string; due: string; daysLate: number; customer: string };

export type FlowNode = {
  id: string;
  type: 'wc' | 'lane' | 'material' | 'customer';
  label: string;
  hours: number;
  orders: number;
  lateOrders: number;
  revenueAtRisk: number;
  late: LateRow[];
  // work center
  wcId?: string;
  machines?: number;
  infinite?: boolean;
  dimensions?: Record<string, string>;
  ops?: number;
  utilizationPct?: number;
  // lane: every work center sharing one value of a dimension, shown as one card
  laneCode?: string;
  laneValue?: string;
  wcCount?: number;
  // material
  desc?: string;
  state?: 'po' | 'short';
  po?: string;
  poDate?: string | null;
  ready?: string | null;
  onHand?: number | null;
  onPo?: number | null;
  leadDays?: number | null;
  ordersOnPo?: number;
  // material + customer
  orderIds?: string[];
  // customer
  revenue?: number;
};

export type FlowLink = { source: string; target: string; hours: number; lateHours: number; orders: number; lateOrders: number };

export type SiteValue = { value: string; workCenters: string[]; hours: number; orders: number; lateOrders: number; revenueAtRisk: number; late: LateRow[] };
export type Transfer = { from: string; to: string; orders: number; lateOrders: number };
export type Site = { values: SiteValue[]; transfers: Transfer[] };

export type Risks = {
  singleMachine: { id: string; label: string; lateOrders: number; hours: number }[];
  poGates: { id: string; label: string; po: string; poDate: string | null; orders: number; lateOrders: number }[];
  customers: { id: string; label: string; revenueAtRisk: number; lateOrders: number }[];
};

export type FlowData = {
  dimensions: string[];
  nodes: FlowNode[];
  links: FlowLink[];
  /** the same bands with a whole lane as the middle card, per dimension code */
  laneLinks: Record<string, FlowLink[]>;
  risks: Risks;
  sites: Record<string, Site>;
  meta: { orders: number; lateOrders: number; workCenters: number; materials: number; customers: number; revenueAtRisk: number };
};

export type Metric = 'hours' | 'orders';

export const NO_LANE = '(none)';
const PAD = 24;
const TOP = 46; // room for the column titles
const MIN_H = 54;
const MAX_H = 150;
const GAP = 10;
const LANE_HEAD = 24;
const LANE_GAP = 16;
const MIN_BAND = 1.5;

export type Box = { node: FlowNode; x: number; y: number; w: number; h: number };
export type Band = { link: FlowLink; x1: number; y1: number; x2: number; y2: number; t: number; share: number };
export type Lane = { name: string; y: number; h: number; late: number; count: number; canClose: boolean };
export type Layout = {
  /** every card on screen, including lanes folded into one card */
  nodes: Map<string, FlowNode>;
  links: FlowLink[];
  boxes: Map<string, Box>;
  bands: Band[];
  lanes: Lane[];
  cols: { title: string; x: number; w: number }[];
  width: number;
  height: number;
  hidden: number; // work centers left out by "late only"
};

export const valueOf = (x: { hours: number; orders: number }, m: Metric) => (m === 'hours' ? x.hours : x.orders);
export const lateShare = (x: { hours?: number; lateHours?: number; orders: number; lateOrders: number }, m: Metric) =>
  m === 'hours' && x.lateHours !== undefined ? (x.hours ? x.lateHours / x.hours : 0) : x.orders ? x.lateOrders / x.orders : 0;

/** green (nothing late) -> amber -> red (all late) */
export function lateColor(share: number): string {
  const stops: [number, number[]][] = [
    [0, [62, 207, 114]],
    [0.5, [255, 209, 102]],
    [1, [255, 90, 110]],
  ];
  const s = Math.min(Math.max(share, 0), 1);
  const i = s <= 0.5 ? 0 : 1;
  const [a, ca] = stops[i];
  const [b, cb] = stops[i + 1];
  const k = (s - a) / (b - a);
  return `rgb(${ca.map((v, j) => Math.round(v + (cb[j] - v) * k)).join(',')})`;
}

/** The dimension to split work centers into lanes by, when the planner has not picked one. */
export function defaultLane(dims: string[]): string {
  const wanted = ['FACILITY', 'PLANT', 'SITE', 'WCTRCATEGORY', 'WCTR CAT', 'WC GROUP', 'DEPARTMENT'];
  return wanted.find((w) => dims.includes(w)) ?? dims[0] ?? '';
}

export const laneId = (code: string, value: string) => `lane:${code}:${value}`;

/** Past this many work centers the lanes open folded, one card each. */
export const FOLD_ABOVE = 16;

export function layoutFlow(
  data: FlowData,
  opts: { metric: Metric; laneBy: string; lateOnly: boolean; width: number; open: Set<string> | 'all' }
): Layout {
  const { metric, laneBy, lateOnly, open } = opts;
  const all = new Map(data.nodes.map((n) => [n.id, n]));
  const gated = new Set(data.links.filter((l) => all.get(l.source)?.type === 'material').map((l) => l.target));

  const wcsAll = data.nodes.filter((n) => n.type === 'wc');
  const visible = lateOnly ? wcsAll.filter((n) => n.lateOrders > 0 || gated.has(n.id)) : wcsAll;
  const laneOf = (n: FlowNode) => (laneBy ? n.dimensions?.[laneBy] || NO_LANE : '');

  // a folded lane is one card, with bands the server counted per order
  const site = laneBy ? data.sites[laneBy] : undefined;
  const folded = new Map<string, FlowNode>();
  if (site && open !== 'all') {
    for (const v of site.values) {
      if (open.has(v.value) || !visible.some((n) => laneOf(n) === v.value)) continue;
      folded.set(v.value, {
        id: laneId(laneBy, v.value), type: 'lane', label: v.value, laneCode: laneBy, laneValue: v.value, wcCount: v.workCenters.length,
        hours: v.hours, orders: v.orders, lateOrders: v.lateOrders, revenueAtRisk: v.revenueAtRisk, late: v.late,
      });
    }
  }
  const wcs = visible.filter((n) => !folded.has(laneOf(n)));
  const shown = new Set([...wcs.map((n) => n.id), ...[...folded.values()].map((n) => n.id)]);
  const links = [...data.links, ...(laneBy ? data.laneLinks[laneBy] ?? [] : [])].filter((l) => shown.has(l.source) || shown.has(l.target));
  const linked = new Set(links.flatMap((l) => [l.source, l.target]));
  const materials = data.nodes.filter((n) => n.type === 'material' && linked.has(n.id));
  const customers = data.nodes.filter((n) => n.type === 'customer' && linked.has(n.id));

  // one scale for cards and bands, so a band is as thick as the share of the card it carries
  const maxValue = Math.max(1, ...[...wcs, ...folded.values(), ...materials, ...customers].map((n) => valueOf(n, metric)));
  const k = MAX_H / maxValue;
  const heightOf = (n: FlowNode) => Math.max(MIN_H, valueOf(n, metric) * k);

  const cardW = Math.min(250, Math.max(180, (opts.width - PAD * 2) * 0.22));
  const width = Math.max(opts.width, PAD * 2 + cardW * 3 + 240);
  const xs = [PAD, (width - cardW) / 2, width - PAD - cardW];
  const boxes = new Map<string, Box>();

  // ---- middle: work centers in lanes ----
  const groups = new Map<string, FlowNode[]>();
  for (const n of wcs) groups.set(laneOf(n), [...(groups.get(laneOf(n)) ?? []), n]);
  for (const name of folded.keys()) groups.set(name, []);
  const names = [...groups.keys()].sort((a, b) => (a === NO_LANE ? 1 : b === NO_LANE ? -1 : a.localeCompare(b)));
  const lanes: Lane[] = [];
  let y = TOP;
  for (const name of names) {
    const one = folded.get(name);
    if (one) {
      const h = heightOf(one);
      boxes.set(one.id, { node: one, x: xs[1], y, w: cardW, h });
      y += h + LANE_GAP;
      continue;
    }
    const members = groups.get(name)!.sort((a, b) => b.lateOrders - a.lateOrders || valueOf(b, metric) - valueOf(a, metric));
    const top = y;
    if (laneBy) y += LANE_HEAD;
    for (const n of members) {
      const h = heightOf(n);
      boxes.set(n.id, { node: n, x: xs[1], y, w: cardW, h });
      y += h + GAP;
    }
    // late orders counted once per lane, however many of its work centers they pass through
    const late = site?.values.find((v) => v.value === name)?.lateOrders ?? Math.max(0, ...members.map((n) => n.lateOrders));
    lanes.push({ name, y: top, h: y - GAP - top, late, count: members.length, canClose: name !== NO_LANE && !!site });
    y += LANE_GAP - GAP;
  }
  const midBottom = Math.max(y - LANE_GAP, TOP);

  // ---- sides: stacked from the top, in the order of the work centers they connect to ----
  const place = (nodes: FlowNode[], x: number, otherEnd: (l: FlowLink) => string, mine: (l: FlowLink) => string) => {
    const ranked = nodes
      .map((n) => {
        let sum = 0;
        let weight = 0;
        for (const l of links) {
          const b = mine(l) === n.id ? boxes.get(otherEnd(l)) : undefined;
          if (b) {
            const v = Math.max(valueOf(l, metric), 0.01);
            sum += (b.y + b.h / 2) * v;
            weight += v;
          }
        }
        return { n, h: heightOf(n), cy: weight ? sum / weight : 0 };
      })
      .sort((a, b) => a.cy - b.cy);
    // a short column sits level with the middle one; a long one starts at the top so it stays in view
    const total = ranked.reduce((s, p) => s + p.h + GAP, 0) - GAP;
    let at = TOP + Math.max(0, Math.min((midBottom - TOP - total) / 2, 60));
    for (const p of ranked) {
      boxes.set(p.n.id, { node: p.n, x, y: at, w: cardW, h: p.h });
      at += p.h + GAP;
    }
  };
  place(materials, xs[0], (l) => l.target, (l) => l.source);
  place(customers, xs[2], (l) => l.source, (l) => l.target);

  // ---- bands: stacked along each card edge, ordered to avoid crossings ----
  const thickness = (l: FlowLink) => Math.max(MIN_BAND, valueOf(l, metric) * k);
  const slot = new Map<FlowLink, { out?: number; in?: number; t: number }>();
  const stack = (nodeId: string, side: 'out' | 'in') => {
    const box = boxes.get(nodeId);
    if (!box) return;
    const mine = links
      .filter((l) => (side === 'out' ? l.source : l.target) === nodeId && boxes.has(side === 'out' ? l.target : l.source))
      .sort((a, b) => {
        const ya = boxes.get(side === 'out' ? a.target : a.source)!;
        const yb = boxes.get(side === 'out' ? b.target : b.source)!;
        return ya.y + ya.h / 2 - (yb.y + yb.h / 2);
      });
    const total = mine.reduce((s, l) => s + thickness(l), 0);
    const fit = Math.min(1, (box.h - 6) / Math.max(total, 1));
    let at = box.y + box.h / 2 - (total * fit) / 2;
    for (const l of mine) {
      const t = thickness(l) * fit;
      const s = slot.get(l) ?? { t };
      s[side] = at + t / 2;
      s.t = Math.min(s.t, t);
      slot.set(l, s);
      at += t;
    }
  };
  for (const id of boxes.keys()) {
    stack(id, 'out');
    stack(id, 'in');
  }
  const bands: Band[] = [];
  for (const [link, s] of slot) {
    const a = boxes.get(link.source);
    const b = boxes.get(link.target);
    if (!a || !b || s.out === undefined || s.in === undefined) continue;
    bands.push({ link, x1: a.x + a.w, y1: s.out, x2: b.x, y2: s.in, t: Math.max(s.t, MIN_BAND), share: lateShare(link, metric) });
  }
  bands.sort((p, q) => q.t - p.t); // thin bands on top, so they stay clickable

  const height = Math.max(...[...boxes.values()].map((b) => b.y + b.h), TOP + 80) + PAD;
  return {
    nodes: new Map([...boxes.values()].map((b) => [b.node.id, b.node])),
    links,
    boxes,
    bands,
    lanes: laneBy ? lanes : [],
    cols: [
      { title: 'PROBLEM MATERIALS & POs', x: xs[0], w: cardW },
      { title: laneBy ? `WORK CENTERS · BY ${laneBy}` : 'WORK CENTERS', x: xs[1], w: cardW },
      { title: 'CUSTOMERS', x: xs[2], w: cardW },
    ],
    width,
    height,
    hidden: wcsAll.length - visible.length,
  };
}

export const money = (n: number) => (n >= 1e6 ? `$${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `$${Math.round(n / 1e3)}k` : `$${Math.round(n)}`);
export const hrs = (n: number) => `${n >= 100 ? Math.round(n).toLocaleString() : n}h`;
export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;
