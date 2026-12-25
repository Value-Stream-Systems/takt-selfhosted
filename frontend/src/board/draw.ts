// Canvas rendering for the Takt board: time axis, rows, bars, links, overview strip.
import {
  DAY,
  HOUR,
  ROW_PAD,
  fmtDate,
  fmtDateTime,
  rowIndexAt,
  tickStarts,
  tierLabel,
  tiersFor,
  utilization,
  type BoardCalendar,
  type BoardData,
  type BoardEvent,
  type Layout,
  type WcLayout,
} from './model';

export type View = { t0: number; ppd: number; w: number; h: number; scrollY: number };

export type DrawState = {
  selectedOrder: string | null;
  selected: { row: WcLayout; ev: BoardEvent }[];
  hoverId: string | null;
  hoverOrder: string | null;
  hoverRow: number;
  allLinks: boolean;
  showLoad: boolean;
  drag: { id: string; dt: number } | null;
  flash: { id: string; k: number } | null; // k = 0..1 animation progress
  now: number;
};

const C = {
  bg: '#14171c',
  panel: '#1b1f27',
  rowLine: '#232936',
  grid: 'rgba(255,255,255,0.04)',
  gridStrong: 'rgba(255,255,255,0.09)',
  off: 'rgba(0,0,0,0.24)',
  ok: '#1d6444',
  okEdge: '#3fae6e',
  okDone: '#2f9c69',
  late: '#74263a',
  lateEdge: '#ff6b81',
  lateDone: '#c2485f',
  text: '#eef2f7',
  muted: '#8b93a7',
  link: '#9fb4ff',
  cross: '#f5b84e',
  today: '#f5b84e',
};
const FONT = '11px "Segoe UI", system-ui, sans-serif';
const FONT_SMALL = '10px "Segoe UI", system-ui, sans-serif';

const heat = (r: number, a: number) =>
  r >= 1.0 ? `rgba(255,107,129,${a})` : r >= 0.75 ? `rgba(245,184,78,${a})` : `rgba(63,174,110,${a})`;

const isWorkDay = (t: number, cal: BoardCalendar) => cal.workDays.includes((new Date(t).getDay() + 6) % 7);

const textWidths = new Map<string, number>();
function widthOf(ctx: CanvasRenderingContext2D, text: string): number {
  let w = textWidths.get(text);
  if (w === undefined) {
    w = ctx.measureText(text).width;
    if (textWidths.size > 20000) textWidths.clear();
    textWidths.set(text, w);
  }
  return w;
}

function barPath(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number) {
  ctx.beginPath();
  if (w >= 6 && h >= 6 && ctx.roundRect) ctx.roundRect(x, y, w, h, 3);
  else ctx.rect(x, y, w, h);
}

export function drawTimeBackdrop(ctx: CanvasRenderingContext2D, v: View, cal: BoardCalendar | null) {
  const X = (t: number) => ((t - v.t0) * v.ppd) / DAY;
  const tR = v.t0 + (v.w / v.ppd) * DAY;
  ctx.fillStyle = C.bg;
  ctx.fillRect(0, 0, v.w, v.h);

  if (cal && v.ppd >= 4.5) {
    ctx.fillStyle = C.off;
    const days = tickStarts(v.t0, tR, { unit: 'day', step: 1 });
    for (let i = 0; i < days.length - 1; i++) {
      const x0 = X(days[i]);
      const x1 = X(days[i + 1]);
      if (!isWorkDay(days[i], cal)) {
        ctx.fillRect(x0, 0, x1 - x0, v.h);
      } else if (v.ppd >= 480) {
        const s = X(days[i] + cal.shiftStartHour * HOUR);
        const e = X(days[i] + (cal.shiftStartHour + cal.shiftHours) * HOUR);
        ctx.fillRect(x0, 0, s - x0, v.h);
        if (e < x1) ctx.fillRect(e, 0, x1 - e, v.h);
      }
    }
  }

  const { top, bottom } = tiersFor(v.ppd);
  const line = (ticks: number[], style: string, minGap: number) => {
    if (ticks.length > 2 && X(ticks[2]) - X(ticks[1]) < minGap) return;
    ctx.fillStyle = style;
    for (const t of ticks) ctx.fillRect(Math.round(X(t)), 0, 1, v.h);
  };
  line(tickStarts(v.t0, tR, bottom), C.grid, 7);
  line(tickStarts(v.t0, tR, top), C.gridStrong, 0);
}

export function drawBody(ctx: CanvasRenderingContext2D, v: View, data: BoardData | null, layout: Layout | null, s: DrawState) {
  const X = (t: number) => ((t - v.t0) * v.ppd) / DAY;
  const tR = v.t0 + (v.w / v.ppd) * DAY;
  drawTimeBackdrop(ctx, v, data?.calendar ?? null);
  if (!data || !layout) return;

  // days of the load grid inside the viewport (weekly buckets when a day is under 3px)
  const axis = data.axis;
  const bucket = v.ppd >= 3 ? 1 : 7;
  const inRange = tR > axis.starts[0] && v.t0 < axis.starts[axis.days];
  const dFrom = inRange ? Math.floor(axis.index(v.t0) / bucket) * bucket : 0;
  const dTo = inRange ? axis.index(tR) + 1 : 0;

  const first = Math.max(rowIndexAt(layout, v.scrollY), 0);
  ctx.textBaseline = 'middle';

  for (let i = first; i < layout.rows.length; i++) {
    const row = layout.rows[i];
    const y = row.y - v.scrollY;
    if (y > v.h) break;

    if (row.kind === 'group') {
      ctx.fillStyle = C.panel;
      ctx.fillRect(0, y, v.w, row.h);
      // roll-up: load of the whole group as a mini column chart
      for (let d = dFrom; d < dTo; d += bucket) {
        const to = Math.min(d + bucket, axis.days);
        const r = utilization(data, row.members, d, to);
        if (r <= 0) continue;
        const x0 = X(axis.starts[d]);
        const x1 = X(axis.starts[to]);
        const h = Math.max((Math.min(r, 1.25) / 1.25) * (row.h - 8), 2);
        ctx.fillStyle = heat(r, 0.75);
        ctx.fillRect(x0 + 0.5, y + row.h - 3 - h, Math.max(x1 - x0 - 1, 1), h);
      }
      ctx.fillStyle = C.rowLine;
      ctx.fillRect(0, y + row.h - 1, v.w, 1);
      continue;
    }

    if (i === s.hoverRow) {
      ctx.fillStyle = 'rgba(255,255,255,0.028)';
      ctx.fillRect(0, y, v.w, row.h);
    }
    if (s.showLoad && !row.row.infinite) {
      for (let d = dFrom; d < dTo; d += bucket) {
        const to = Math.min(d + bucket, axis.days);
        const r = utilization(data, [row.row], d, to);
        if (r <= 0) continue;
        const x0 = X(axis.starts[d]);
        const x1 = X(axis.starts[to]);
        ctx.fillStyle = heat(r, 0.07 + 0.09 * Math.min(r, 1.3));
        ctx.fillRect(x0, y, x1 - x0, row.h - 1);
        ctx.fillStyle = heat(r, 0.85);
        ctx.fillRect(x0 + 0.5, y + row.h - 3, Math.max(x1 - x0 - 1, 1), 2);
      }
    }
    ctx.fillStyle = C.rowLine;
    ctx.fillRect(0, y + row.h - 1, v.w, 1);

    const bh = Math.max(row.laneH - 2, 1.5);
    const labels = bh >= 13;
    ctx.font = FONT;
    for (const ev of row.events) {
      const moving = s.drag && s.drag.id === ev.id ? s.drag.dt : 0;
      const x0 = X(ev.start + moving);
      const x1 = X(ev.end + moving);
      if (x1 < -2 || x0 > v.w + 2) continue;
      const bw = Math.max(x1 - x0, 2);
      const by = y + ROW_PAD + ev.lane * row.laneH;
      const mine = s.selectedOrder === ev.orderId;
      ctx.globalAlpha = s.selectedOrder && !mine ? 0.26 : 1;

      barPath(ctx, x0, by, bw, bh);
      ctx.fillStyle = ev.late ? C.late : C.ok;
      ctx.fill();
      if (ev.progress > 0 && bw > 3) {
        ctx.save();
        ctx.clip();
        ctx.fillStyle = ev.late ? C.lateDone : C.okDone;
        ctx.fillRect(x0, by, (bw * Math.min(ev.progress, 100)) / 100, bh);
        ctx.restore();
        barPath(ctx, x0, by, bw, bh);
      }
      if (bh >= 8) {
        ctx.lineWidth = 1;
        ctx.strokeStyle = ev.late ? C.lateEdge : C.okEdge;
        ctx.stroke();
      }
      const stripe = bw >= 8 && bh >= 6 && (ev.material === 'waiting' || ev.material === 'short');
      if (stripe) {
        ctx.fillStyle = ev.material === 'short' ? '#ff8fa3' : '#ffd166';
        ctx.fillRect(x0 + 1, by + 1, 3, bh - 2);
      }

      if (labels && bw >= 26) {
        const text = `${ev.pinned ? (ev.pinMode === 'order' ? '🔗 ' : '📌 ') : ''}${ev.name}`;
        const tx = Math.max(x0, 0) + (stripe ? 8 : 6); // label sticks to the left edge while the bar scrolls
        const room = x0 + bw - tx - 4;
        if (room >= 18) {
          const tw = widthOf(ctx, text);
          ctx.fillStyle = C.text;
          if (tw > room) {
            ctx.save();
            ctx.beginPath();
            ctx.rect(tx, by, room, bh);
            ctx.clip();
            ctx.fillText(text, tx, by + bh / 2 + 0.5);
            ctx.restore();
          } else {
            ctx.fillText(text, tx, by + bh / 2 + 0.5);
            const pct = ev.progress || ev.orderProgress;
            if (pct > 0 && room >= tw + 34) {
              ctx.fillStyle = 'rgba(255,255,255,0.72)';
              ctx.textAlign = 'right';
              ctx.fillText(ev.progress >= 100 ? '✓' : `${pct}%`, x0 + bw - 5, by + bh / 2 + 0.5);
              ctx.textAlign = 'left';
            }
          }
        }
      }

      const hot = s.hoverId === ev.id || !!moving;
      if (mine || hot || s.hoverOrder === ev.orderId || ev.pinConflict) {
        ctx.globalAlpha = 1;
        barPath(ctx, x0 - 0.5, by - 0.5, bw + 1, bh + 1);
        if (ev.pinConflict && !mine && !hot) ctx.setLineDash([4, 3]);
        ctx.lineWidth = hot ? 2 : mine ? 1.5 : 1;
        ctx.strokeStyle = ev.pinConflict && !mine && !hot ? '#ffd166' : hot || mine ? '#ffffff' : 'rgba(255,255,255,0.5)';
        ctx.stroke();
        ctx.setLineDash([]);
      }
      if (moving) {
        const label = fmtDateTime(ev.start + moving);
        ctx.font = FONT_SMALL;
        const lw = widthOf(ctx, label) + 10;
        const ly = by > 18 ? by - 17 : by + bh + 3;
        ctx.fillStyle = '#0d1014';
        ctx.fillRect(x0, ly, lw, 15);
        ctx.fillStyle = C.today;
        ctx.fillText(label, x0 + 5, ly + 8);
        ctx.font = FONT;
      }
    }
    ctx.globalAlpha = 1;
  }

  drawLinks(ctx, v, data, layout, s);
  drawSelection(ctx, v, data, s);

  const nowX = X(s.now);
  if (nowX >= 0 && nowX <= v.w) {
    ctx.fillStyle = C.today;
    ctx.globalAlpha = 0.85;
    ctx.fillRect(Math.round(nowX), 0, 1.5, v.h);
    ctx.globalAlpha = 1;
  }

  if (s.flash) {
    const hit = layout.where.get(s.flash.id);
    if (hit) {
      const grow = 3 + 14 * s.flash.k;
      const x0 = X(hit.ev.start);
      const bw = Math.max(X(hit.ev.end) - x0, 2);
      const by = hit.row.y - v.scrollY + ROW_PAD + hit.ev.lane * hit.row.laneH;
      ctx.globalAlpha = 1 - s.flash.k;
      ctx.lineWidth = 2;
      ctx.strokeStyle = C.today;
      ctx.strokeRect(x0 - grow, by - grow, bw + grow * 2, Math.max(hit.row.laneH - 2, 1.5) + grow * 2);
      ctx.globalAlpha = 1;
    }
  }
}

function drawLinks(ctx: CanvasRenderingContext2D, v: View, data: BoardData, layout: Layout, s: DrawState) {
  if (!s.allLinks && !s.selectedOrder) return;
  const X = (t: number) => ((t - v.t0) * v.ppd) / DAY;
  for (const link of data.links) {
    const a = layout.where.get(link.from);
    const b = layout.where.get(link.to);
    if (!a || !b) continue;
    const focus = !!s.selectedOrder && (a.ev.orderId === s.selectedOrder || b.ev.orderId === s.selectedOrder);
    if (!focus && !s.allLinks) continue;
    const x1 = X(a.ev.end);
    const x2 = X(b.ev.start);
    const y1 = a.row.y - v.scrollY + ROW_PAD + a.ev.lane * a.row.laneH + (a.row.laneH - 2) / 2;
    const y2 = b.row.y - v.scrollY + ROW_PAD + b.ev.lane * b.row.laneH + (b.row.laneH - 2) / 2;
    if ((x1 < 0 && x2 < 0) || (x1 > v.w && x2 > v.w) || (y1 < 0 && y2 < 0) || (y1 > v.h && y2 > v.h)) continue;
    const bend = Math.min(Math.max(Math.abs(x2 - x1) * 0.5, 14), 70);
    ctx.globalAlpha = focus ? 0.95 : 0.3;
    ctx.lineWidth = focus ? 1.4 : 0.8;
    ctx.strokeStyle = ctx.fillStyle = link.cross ? C.cross : C.link;
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.bezierCurveTo(x1 + bend, y1, x2 - bend, y2, x2, y2);
    ctx.stroke();
    if (focus) {
      ctx.beginPath();
      ctx.moveTo(x2, y2);
      ctx.lineTo(x2 - 6, y2 - 3.5);
      ctx.lineTo(x2 - 6, y2 + 3.5);
      ctx.fill();
    }
  }
  ctx.globalAlpha = 1;
}

// Selected order: where NAV planned each operation, and when the order is due.
function drawSelection(ctx: CanvasRenderingContext2D, v: View, data: BoardData, s: DrawState) {
  if (!s.selected.length) return;
  const X = (t: number) => ((t - v.t0) * v.ppd) / DAY;
  ctx.font = FONT_SMALL;
  if (data.mode !== 'nav') {
    for (const { row, ev } of s.selected) {
      if (ev.navStart == null || ev.navEnd == null || Math.abs(ev.navStart - ev.start) < HOUR) continue;
      const gx = X(ev.navStart);
      const gw = Math.max(X(ev.navEnd) - gx, 3);
      const by = row.y - v.scrollY + ROW_PAD + ev.lane * row.laneH;
      const bh = Math.max(row.laneH - 2, 1.5);
      if (by > v.h || by + bh < 0) continue;
      ctx.setLineDash([4, 3]);
      ctx.lineWidth = 1;
      ctx.strokeStyle = 'rgba(159,180,255,0.9)';
      ctx.fillStyle = 'rgba(159,180,255,0.10)';
      ctx.fillRect(gx, by, gw, bh);
      ctx.strokeRect(gx + 0.5, by + 0.5, gw - 1, bh - 1);
      // slip: from where NAV put it to where it really fits
      ctx.beginPath();
      ctx.moveTo(gx + gw, by + bh / 2);
      ctx.lineTo(X(ev.start), by + bh / 2);
      ctx.stroke();
      ctx.setLineDash([]);
      if (gw >= 30 && bh >= 13) {
        ctx.fillStyle = 'rgba(159,180,255,0.95)';
        ctx.fillText('BC', gx + 5, by + bh / 2 + 0.5);
      }
    }
  }
  const due = s.selected.find((x) => x.ev.due != null)?.ev;
  if (due?.due != null) {
    const x = Math.round(X(due.due));
    if (x >= 0 && x <= v.w) {
      const color = due.late ? '#ff6b81' : '#7fd4a8';
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x + 0.5, 0);
      ctx.lineTo(x + 0.5, v.h);
      ctx.stroke();
      ctx.setLineDash([]);
      const label = `${due.orderId} due ${fmtDate(due.due)}`;
      const lw = widthOf(ctx, label) + 12;
      const lx = Math.min(x + 4, v.w - lw - 2);
      ctx.fillStyle = '#0d1014';
      ctx.fillRect(lx, 4, lw, 16);
      ctx.fillStyle = color;
      ctx.fillText(label, lx + 6, 12.5);
    }
  }
}

export function drawAxis(ctx: CanvasRenderingContext2D, v: View, h: number, cal: BoardCalendar | null, now: number) {
  const X = (t: number) => ((t - v.t0) * v.ppd) / DAY;
  const tR = v.t0 + (v.w / v.ppd) * DAY;
  const split = Math.round(h * 0.46);
  ctx.fillStyle = C.panel;
  ctx.fillRect(0, 0, v.w, h);
  ctx.textBaseline = 'middle';
  const { top, bottom } = tiersFor(v.ppd);

  ctx.font = '600 11px "Segoe UI", system-ui, sans-serif';
  const tops = tickStarts(v.t0, tR, top);
  for (let i = 0; i < tops.length - 1; i++) {
    const x0 = X(tops[i]);
    const x1 = X(tops[i + 1]);
    ctx.fillStyle = C.gridStrong;
    ctx.fillRect(Math.round(x0), 0, 1, h);
    const label = tierLabel(tops[i], top, x1 - x0);
    const tw = widthOf(ctx, label);
    const tx = Math.min(Math.max(x0, 0) + 8, x1 - tw - 8); // stays readable while its span scrolls off
    if (tx + tw > 0) {
      ctx.fillStyle = C.text;
      ctx.fillText(label, tx, split / 2 + 1);
    }
  }

  ctx.font = FONT;
  const today = new Date(now).setHours(0, 0, 0, 0);
  const bottoms = tickStarts(v.t0, tR, bottom);
  for (let i = 0; i < bottoms.length - 1; i++) {
    const x0 = X(bottoms[i]);
    const x1 = X(bottoms[i + 1]);
    ctx.fillStyle = 'rgba(255,255,255,0.07)';
    ctx.fillRect(Math.round(x0), split, 1, h - split);
    const label = tierLabel(bottoms[i], bottom, x1 - x0);
    if (!label) continue;
    const isToday = bottom.unit === 'day' && bottoms[i] === today;
    const off = bottom.unit === 'day' && cal && !isWorkDay(bottoms[i], cal);
    if (isToday) {
      ctx.fillStyle = 'rgba(245,184,78,0.16)';
      ctx.fillRect(x0 + 1, split + 1, x1 - x0 - 1, h - split - 2);
    }
    ctx.fillStyle = isToday ? C.today : off ? '#5d6579' : C.muted;
    ctx.textAlign = 'center';
    ctx.fillText(label, (x0 + x1) / 2, split + (h - split) / 2);
    ctx.textAlign = 'left';
  }

  ctx.fillStyle = C.rowLine;
  ctx.fillRect(0, split, v.w, 1);
  ctx.fillRect(0, h - 1, v.w, 1);
  const nowX = X(now);
  if (nowX >= 0 && nowX <= v.w) {
    ctx.fillStyle = C.today;
    ctx.beginPath();
    ctx.moveTo(nowX - 5, h - 7);
    ctx.lineTo(nowX + 5, h - 7);
    ctx.lineTo(nowX, h - 1);
    ctx.fill();
  }
}

/** Whole-horizon strip: daily workload (late on top) with the visible window marked. */
export function drawOverview(ctx: CanvasRenderingContext2D, v: View, h: number, data: BoardData | null, now: number) {
  ctx.fillStyle = C.panel;
  ctx.fillRect(0, 0, v.w, h);
  if (!data) return;
  const axis = data.axis;
  const t0 = axis.starts[0];
  const span = axis.starts[axis.days] - t0;
  const { onTime, late, max } = data.overview;
  if (max > 0) {
    for (let x = 0; x < v.w; x++) {
      const i0 = Math.min(Math.floor((x / v.w) * axis.days), axis.days - 1);
      const i1 = Math.max(i0 + 1, Math.min(Math.floor(((x + 1) / v.w) * axis.days), axis.days));
      let ok = 0;
      let bad = 0;
      for (let i = i0; i < i1; i++) {
        ok += onTime[i];
        bad += late[i];
      }
      const scale = (h - 7) / (max * (i1 - i0));
      const hb = bad * scale;
      const ho = ok * scale;
      if (ho > 0) {
        ctx.fillStyle = 'rgba(63,174,110,0.75)';
        ctx.fillRect(x, h - 2 - ho, 1, ho);
      }
      if (hb > 0) {
        ctx.fillStyle = 'rgba(255,107,129,0.85)';
        ctx.fillRect(x, h - 2 - ho - hb, 1, hb);
      }
    }
  }
  const nowX = ((now - t0) / span) * v.w;
  ctx.fillStyle = C.today;
  ctx.fillRect(Math.round(nowX), 0, 1.5, h);
  const xa = ((v.t0 - t0) / span) * v.w;
  const xb = ((v.t0 + (v.w / v.ppd) * DAY - t0) / span) * v.w;
  const a = Math.max(xa, 0);
  const b = Math.min(Math.max(xb, a + 3), v.w);
  ctx.fillStyle = 'rgba(255,255,255,0.09)';
  ctx.fillRect(a, 1, b - a, h - 2);
  ctx.strokeStyle = 'rgba(255,255,255,0.6)';
  ctx.lineWidth = 1;
  ctx.strokeRect(a + 0.5, 1.5, b - a - 1, h - 3);
}
