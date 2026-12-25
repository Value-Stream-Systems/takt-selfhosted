// Takt board data model + pure layout/time helpers (no DOM, no canvas).

export const HOUR = 36e5;
export const DAY = 864e5;

export const LANE_H = 22;
export const ROW_PAD = 4;
export const GROUP_H = 30;
const FULL_LANES = 5; // rows taller than this squeeze their lanes into thin stripes
const MAX_LANES = 36; // beyond this an overloaded row stops growing and bars share lanes

export type BoardRow = {
  id: string;
  name: string;
  machines: number;
  infinite: boolean;
  capacity: number; // parallel slots on the plant timeline
  dimensions: Record<string, string>;
};

export type BoardEvent = {
  id: string;
  name: string;
  orderId: string;
  wc: string;
  start: number;
  end: number;
  late: boolean;
  progress: number;
  orderProgress: number;
  pinned: boolean;
  pinMode: string;
  pinConflict: string;
  material: string; // none | covered | waiting | short
  navStart: number | null;
  navEnd: number | null;
  due: number | null;
  hours: number; // setup + run working hours
  search: string; // upper-cased haystack for the text filter
  raw: Record<string, any>;
  lane: number;
};

export type BoardLink = { from: string; to: string; cross: boolean };
export type BoardCalendar = { shiftStartHour: number; shiftHours: number; workDays: number[] };

export type BoardData = {
  mode: string; // 'nav' = NAV's own plan, otherwise solved
  calendar: BoardCalendar;
  rows: BoardRow[];
  events: BoardEvent[];
  links: BoardLink[];
  tMin: number;
  tMax: number;
  axis: DayAxis;
  load: Map<string, Float32Array>; // work center -> busy hours per day
  overview: { onTime: Float32Array; late: Float32Array; max: number };
};

export type BoardFilter =
  | { kind: 'text'; term: string }
  | { kind: 'orders'; ids: string[] }
  | { kind: 'wc'; term: string };

/** Local-midnight day index (DST-safe: days are not always 24h apart). */
export class DayAxis {
  starts: number[] = [];
  constructor(from: number, to: number) {
    const d = new Date(from);
    d.setHours(0, 0, 0, 0);
    while (d.getTime() <= to || this.starts.length < 2) {
      this.starts.push(d.getTime());
      d.setDate(d.getDate() + 1);
    }
    this.starts.push(d.getTime()); // sentinel end of the last day
  }
  get days(): number {
    return this.starts.length - 1;
  }
  index(t: number): number {
    const s = this.starts;
    let i = Math.floor((t - s[0]) / DAY);
    i = Math.max(0, Math.min(i, this.days - 1));
    while (i > 0 && s[i] > t) i--;
    while (i < this.days - 1 && s[i + 1] <= t) i++;
    return i;
  }
  isWorkDay(i: number, cal: BoardCalendar): boolean {
    return cal.workDays.includes((new Date(this.starts[i]).getDay() + 6) % 7); // Monday = 0
  }
}

const ms = (v: unknown): number | null => (v ? new Date(v as string).getTime() : null);

export function parseBoard(json: any): BoardData {
  const calendar: BoardCalendar = json.calendar;
  const rows: BoardRow[] = json.rows;
  const events: BoardEvent[] = (json.events as any[]).map((e) => {
    const start = ms(e.startDate)!;
    return {
      id: String(e.id),
      name: String(e.name),
      orderId: String(e.orderId || e.name),
      wc: String(e.workCenter),
      start,
      end: Math.max(ms(e.endDate)!, start),
      late: !!e.late,
      progress: e.progress || 0,
      orderProgress: e.orderProgress || 0,
      pinned: !!e.pinned,
      pinMode: e.pinMode || '',
      pinConflict: e.pinConflict || '',
      material: e.material || 'none',
      navStart: ms(e.navStart),
      navEnd: ms(e.navEnd),
      due: ms(e.dueDate),
      hours: ((e.setupMinutes || 0) + (e.runMinutes || 0)) / 60,
      search: [e.name, e.orderId, e.itemNo, e.customer, ...(e.feeds || [])].join('\u0001').toUpperCase(),
      raw: e,
      lane: 0,
    };
  });

  let tMin = Infinity;
  let tMax = -Infinity;
  for (const e of events) {
    if (e.start < tMin) tMin = e.start;
    if (e.end > tMax) tMax = e.end;
  }
  if (!events.length) {
    tMin = Date.now();
    tMax = tMin + 30 * DAY;
  }
  const axis = new DayAxis(tMin - DAY, tMax + DAY);

  const load = new Map<string, Float32Array>();
  const onTime = new Float32Array(axis.days);
  const late = new Float32Array(axis.days);
  for (const e of events) {
    let arr = load.get(e.wc);
    if (!arr) load.set(e.wc, (arr = new Float32Array(axis.days)));
    const first = axis.index(e.start);
    const last = axis.index(e.end);
    // spread the op's working hours over the shift windows its wall-clock span covers
    const overlaps: number[] = [];
    let total = 0;
    for (let i = first; i <= last; i++) {
      let o = 0;
      if (axis.isWorkDay(i, calendar)) {
        const ws = axis.starts[i] + calendar.shiftStartHour * HOUR;
        o = Math.max(0, Math.min(e.end, ws + calendar.shiftHours * HOUR) - Math.max(e.start, ws));
      }
      overlaps.push(o);
      total += o;
    }
    for (let i = first; i <= last; i++) {
      const share = total > 0 ? overlaps[i - first] / total : i === first ? 1 : 0;
      if (!share) continue;
      arr[i] += e.hours * share;
      (e.late ? late : onTime)[i] += e.hours * share;
    }
  }
  let max = 0;
  for (let i = 0; i < axis.days; i++) max = Math.max(max, onTime[i] + late[i]);

  return { mode: json.mode, calendar, rows, events, links: json.links, tMin, tMax, axis, load, overview: { onTime, late, max } };
}

export function boardDimensions(data: BoardData): Record<string, string[]> {
  const found: Record<string, Set<string>> = {};
  for (const r of data.rows) {
    for (const [code, value] of Object.entries(r.dimensions || {})) (found[code] = found[code] || new Set()).add(value);
  }
  return Object.fromEntries(Object.keys(found).sort().map((c) => [c, [...found[c]].sort()]));
}

// ---------------------------------------------------------------- layout

export type WcLayout = {
  kind: 'wc';
  key: string;
  row: BoardRow;
  y: number;
  h: number;
  lanes: number;
  laneH: number;
  events: BoardEvent[];
  late: number;
};
export type GroupLayout = {
  kind: 'group';
  key: string;
  label: string;
  y: number;
  h: number;
  members: BoardRow[];
  ops: number;
  late: number;
  collapsed: boolean;
};
export type RowLayout = WcLayout | GroupLayout;
export type Layout = {
  rows: RowLayout[];
  totalH: number;
  where: Map<string, { row: WcLayout; ev: BoardEvent }>;
  ops: number;
  late: number;
  wcs: number;
};

export type LayoutOpts = {
  filter: BoardFilter | null;
  lateOnly: boolean;
  groupBy: string;
  dimFilter: string; // "CODE::VALUE"
  collapsed: Set<string>;
};

function packLanes(events: BoardEvent[]): number {
  events.sort((a, b) => a.start - b.start || a.end - b.end);
  const ends: number[] = [];
  for (const ev of events) {
    let lane = ends.findIndex((end) => end <= ev.start);
    if (lane < 0) lane = ends.length < MAX_LANES ? ends.push(0) - 1 : ends.indexOf(Math.min(...ends));
    ends[lane] = Math.max(ends[lane], ev.end);
    ev.lane = lane;
  }
  return Math.max(ends.length, 1);
}

export function buildLayout(data: BoardData, o: LayoutOpts): Layout {
  const f = o.filter;
  const orderSet = f?.kind === 'orders' ? new Set(f.ids.map((i) => i.toUpperCase())) : null;
  const term = f?.kind === 'text' ? f.term.toUpperCase() : '';
  const wcTerm = f?.kind === 'wc' ? f.term.toUpperCase() : '';
  const at = o.dimFilter.indexOf('::');
  const dimCode = at > 0 ? o.dimFilter.slice(0, at) : '';
  const dimValue = at > 0 ? o.dimFilter.slice(at + 2) : '';
  const narrowed = !!(orderSet || term || o.lateOnly); // event-level filter: hide rows left empty

  const byWc = new Map<string, BoardEvent[]>();
  for (const e of data.events) {
    if (o.lateOnly && !e.late) continue;
    if (orderSet && !orderSet.has(e.orderId.toUpperCase())) continue;
    if (term && !e.search.includes(term)) continue;
    let list = byWc.get(e.wc);
    if (!list) byWc.set(e.wc, (list = []));
    list.push(e);
  }

  const visible = data.rows.filter((r) => {
    if (dimCode && r.dimensions?.[dimCode] !== dimValue) return false;
    if (wcTerm && !`${r.name}\u0001${r.id}`.toUpperCase().includes(wcTerm)) return false;
    return !narrowed || byWc.has(r.id);
  });

  const groups = new Map<string, BoardRow[]>();
  if (o.groupBy) {
    for (const r of visible) {
      const key = r.dimensions?.[o.groupBy] || '(none)';
      const list = groups.get(key);
      if (list) list.push(r);
      else groups.set(key, [r]);
    }
  } else {
    groups.set('', visible);
  }
  const keys = [...groups.keys()].sort((a, b) => (a === '(none)' ? 1 : b === '(none)' ? -1 : a.localeCompare(b)));

  const out: Layout = { rows: [], totalH: 0, where: new Map(), ops: 0, late: 0, wcs: visible.length };
  let y = 0;
  for (const key of keys) {
    const members = groups.get(key)!;
    let group: GroupLayout | null = null;
    if (o.groupBy) {
      group = { kind: 'group', key, label: key, y, h: GROUP_H, members, ops: 0, late: 0, collapsed: o.collapsed.has(key) };
      out.rows.push(group);
      y += GROUP_H;
    }
    for (const row of members) {
      const events = byWc.get(row.id) || [];
      const late = events.reduce((n, e) => n + (e.late ? 1 : 0), 0);
      out.ops += events.length;
      out.late += late;
      if (group) {
        group.ops += events.length;
        group.late += late;
        if (group.collapsed) continue;
      }
      const lanes = packLanes(events);
      const laneH = lanes <= FULL_LANES ? LANE_H : (FULL_LANES * LANE_H) / lanes;
      const wc: WcLayout = { kind: 'wc', key: row.id, row, y, h: Math.round(lanes * laneH) + ROW_PAD * 2, lanes, laneH, events, late };
      out.rows.push(wc);
      for (const ev of events) out.where.set(ev.id, { row: wc, ev });
      y += wc.h;
    }
  }
  out.totalH = y;
  return out;
}

export function rowIndexAt(layout: Layout, y: number): number {
  const rows = layout.rows;
  let lo = 0;
  let hi = rows.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (rows[mid].y <= y) lo = mid;
    else hi = mid - 1;
  }
  return rows.length && y < rows[lo].y + rows[lo].h ? lo : -1;
}

/** Utilization of a set of work centers over days [from, to): busy hours / capacity hours. */
export function utilization(data: BoardData, members: BoardRow[], from: number, to: number): number {
  let hours = 0;
  let cap = 0;
  for (const r of members) {
    if (r.infinite) continue;
    const arr = data.load.get(r.id);
    for (let i = from; i < to; i++) {
      if (arr) hours += arr[i];
      if (data.axis.isWorkDay(i, data.calendar)) cap += r.capacity * data.calendar.shiftHours;
    }
  }
  if (hours < 0.05) return 0;
  return cap > 0 ? hours / cap : 9;
}

// ---------------------------------------------------------------- time axis

export type Unit = 'hour' | 'day' | 'week' | 'month' | 'year';
export type Tier = { unit: Unit; step: number };

export function tiersFor(ppd: number): { top: Tier; bottom: Tier } {
  if (ppd >= 480) {
    const step = [1, 2, 3, 6, 12].find((s) => (ppd / 24) * s >= 38) ?? 12;
    return { top: { unit: 'day', step: 1 }, bottom: { unit: 'hour', step } };
  }
  if (ppd >= 22) return { top: { unit: 'month', step: 1 }, bottom: { unit: 'day', step: 1 } };
  if (ppd >= 4.5) return { top: { unit: 'month', step: 1 }, bottom: { unit: 'week', step: 1 } };
  return { top: { unit: 'year', step: 1 }, bottom: { unit: 'month', step: 1 } };
}

function floorTo(t: number, tier: Tier): Date {
  const d = new Date(t);
  if (tier.unit === 'hour') {
    d.setMinutes(0, 0, 0);
    d.setHours(Math.floor(d.getHours() / tier.step) * tier.step);
    return d;
  }
  d.setHours(0, 0, 0, 0);
  if (tier.unit === 'week') d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  else if (tier.unit === 'month') d.setDate(1);
  else if (tier.unit === 'year') d.setMonth(0, 1);
  return d;
}

/** Tier boundaries covering [from, to], including the one at or before `from`. */
export function tickStarts(from: number, to: number, tier: Tier): number[] {
  const out: number[] = [];
  const d = floorTo(from, tier);
  while (d.getTime() <= to && out.length < 2000) {
    out.push(d.getTime());
    if (tier.unit === 'hour') d.setHours(d.getHours() + tier.step);
    else if (tier.unit === 'day') d.setDate(d.getDate() + 1);
    else if (tier.unit === 'week') d.setDate(d.getDate() + 7);
    else if (tier.unit === 'month') d.setMonth(d.getMonth() + 1);
    else d.setFullYear(d.getFullYear() + 1);
  }
  out.push(d.getTime());
  return out;
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];

export function tierLabel(t: number, tier: Tier, width: number): string {
  const d = new Date(t);
  const mon = MONTHS[d.getMonth()];
  switch (tier.unit) {
    case 'hour': {
      const h = d.getHours();
      const h12 = h % 12 || 12;
      return width >= 52 ? `${h12} ${h < 12 ? 'AM' : 'PM'}` : `${h12}${h < 12 ? 'a' : 'p'}`;
    }
    case 'day': {
      const wd = WEEKDAYS[d.getDay()];
      if (width >= 220) return `${wd}, ${mon} ${d.getDate()}, ${d.getFullYear()}`;
      if (width >= 110) return `${wd.slice(0, 3)} ${mon.slice(0, 3)} ${d.getDate()}`;
      if (width >= 64) return `${wd.slice(0, 3)} ${d.getDate()}`;
      if (width >= 34) return `${wd[0]} ${d.getDate()}`;
      return width >= 17 ? String(d.getDate()) : '';
    }
    case 'week':
      return width >= 58 ? `${mon.slice(0, 3)} ${d.getDate()}` : width >= 22 ? String(d.getDate()) : '';
    case 'month':
      if (width >= 120) return `${mon} ${d.getFullYear()}`;
      if (width >= 64) return `${mon.slice(0, 3)} ${d.getFullYear()}`;
      return width >= 30 ? mon.slice(0, 3) : width >= 12 ? mon[0] : '';
    default:
      return String(d.getFullYear());
  }
}

export function fmtDateTime(t: number): string {
  return new Date(t).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

export function fmtDate(t: number): string {
  return new Date(t).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}
