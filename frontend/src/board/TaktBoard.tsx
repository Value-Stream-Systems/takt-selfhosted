// Takt's own schedule board: canvas timeline with machine lanes, load heat,
// dimension roll-ups, link lines and drag-to-move. No scheduling engine — the
// solver owns the dates, this only shows and nudges them.
import { forwardRef, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react';
import { eventTooltipHtml } from '../tooltip';
import { drawAxis, drawBody, drawOverview, type DrawState, type View } from './draw';
import {
  DAY,
  HOUR,
  ROW_PAD,
  boardDimensions,
  buildLayout,
  fmtDateTime,
  parseBoard,
  rowIndexAt,
  type BoardData,
  type BoardEvent,
  type BoardFilter,
  type Layout,
  type WcLayout,
} from './model';
import './board.css';

const LEFT_W = 280;
const AXIS_H = 46;
const OVERVIEW_H = 34;
const MIN_PPD = 1.5;
const MAX_PPD = 2600;
const SNAPS = [0.25 * HOUR, 0.5 * HOUR, HOUR, 4 * HOUR, DAY];

export type ManualMove = { orderId: string; operationId: string; operation: string; oldStart: Date; newStart: Date };

export type TaktBoardHandle = {
  reload(): Promise<void>;
  locate(term: string): boolean;
  zoomIn(): void;
  zoomOut(): void;
  zoomToSpan(start: Date, end: Date): void;
  goToday(): void;
};

type Props = {
  readOnly?: boolean;
  lateOnly: boolean;
  allLinks: boolean;
  showLoad: boolean;
  groupBy: string;
  dimFilter: string;
  filter: BoardFilter | null;
  onDims?(dims: Record<string, string[]>): void;
  onOpenSupply?(orderId: string): void;
  onOpenWorkCenter?(wcId: string): void;
  onFilterOrder?(orderId: string): void;
  onManualMove?(move: ManualMove): void;
};

type Drag =
  | { kind: 'pan'; x: number; y: number; t0: number; scroll: number; moved: boolean; ev: BoardEvent | null }
  | { kind: 'move'; x: number; y: number; ev: BoardEvent; dt: number; moved: boolean }
  | { kind: 'overview' };

const esc = (v: unknown) =>
  String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);

const TaktBoard = forwardRef<TaktBoardHandle, Props>(function TaktBoard(props, ref) {
  const [data, setData] = useState<BoardData | null>(null);
  const [status, setStatus] = useState<'loading' | 'ready' | 'empty' | 'error'>('loading');
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [menu, setMenu] = useState<{ x: number; y: number; ev: BoardEvent } | null>(null);
  const [moves, setMoves] = useState(0); // bumps after a manual move so lanes re-pack

  const rootRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLCanvasElement>(null);
  const axisRef = useRef<HTMLCanvasElement>(null);
  const overviewRef = useRef<HTMLCanvasElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);

  const view = useRef({ t0: Date.now() - DAY, ppd: 46, init: false });
  const ui = useRef({
    selectedOrder: null as string | null,
    selCache: null as { layout: Layout; order: string; list: { row: WcLayout; ev: BoardEvent }[] } | null,
    hoverId: null as string | null,
    hoverOrder: null as string | null,
    hoverRow: -1,
    drag: null as Drag | null,
    flash: null as { id: string; start: number } | null,
    target: null as { t0: number; ppd: number } | null, // where a running animation will land
    anim: 0,
    raf: 0,
    tipTimer: 0,
  });

  const { filter, lateOnly, groupBy, dimFilter } = props;
  const layout = useMemo(
    () => (data ? buildLayout(data, { filter, lateOnly, groupBy, dimFilter, collapsed }) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [data, filter, lateOnly, groupBy, dimFilter, collapsed, moves]
  );
  const live = useRef({ data, layout, size, props });
  live.current = { data, layout, size, props };

  // ------------------------------------------------------------ drawing
  const draw = useCallback(() => {
    const { data, layout, size, props } = live.current;
    const body = bodyRef.current;
    if (!body || !size.w || !size.h) return;
    const dpr = window.devicePixelRatio || 1;
    const u = ui.current;
    const v: View = { t0: view.current.t0, ppd: view.current.ppd, w: size.w, h: size.h, scrollY: scrollRef.current?.scrollTop || 0 };

    let selected: { row: WcLayout; ev: BoardEvent }[] = [];
    if (u.selectedOrder && layout) {
      if (!u.selCache || u.selCache.layout !== layout || u.selCache.order !== u.selectedOrder) {
        const list = [...layout.where.values()].filter((x) => x.ev.orderId === u.selectedOrder);
        u.selCache = { layout, order: u.selectedOrder, list };
      }
      selected = u.selCache.list;
    }
    const now = Date.now();
    const state: DrawState = {
      selectedOrder: u.selectedOrder,
      selected,
      hoverId: u.hoverId,
      hoverOrder: u.hoverOrder,
      hoverRow: u.hoverRow,
      allLinks: props.allLinks,
      showLoad: props.showLoad,
      drag: u.drag?.kind === 'move' && u.drag.moved ? { id: u.drag.ev.id, dt: u.drag.dt } : null,
      flash: u.flash ? { id: u.flash.id, k: Math.min((performance.now() - u.flash.start) / 1400, 1) } : null,
      now,
    };

    const paint = (canvas: HTMLCanvasElement | null, fn: (ctx: CanvasRenderingContext2D) => void) => {
      const ctx = canvas?.getContext('2d');
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      fn(ctx);
    };
    paint(body, (ctx) => drawBody(ctx, v, data, layout, state));
    paint(axisRef.current, (ctx) => drawAxis(ctx, v, AXIS_H, data?.calendar ?? null, now));
    paint(overviewRef.current, (ctx) => drawOverview(ctx, v, OVERVIEW_H, data, now));
  }, []);

  const requestDraw = useCallback(() => {
    if (ui.current.raf) return;
    ui.current.raf = requestAnimationFrame(() => {
      ui.current.raf = 0;
      draw();
    });
  }, [draw]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    // floor: clientHeight rounds half pixels up, which would overflow by a hair and show a scrollbar
    const measure = () => setSize({ w: Math.max(el.clientWidth - LEFT_W, 0), h: Math.floor(el.getBoundingClientRect().height) });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const dpr = window.devicePixelRatio || 1;
    const fit = (c: HTMLCanvasElement | null, w: number, h: number) => {
      if (!c) return;
      c.width = Math.round(w * dpr);
      c.height = Math.round(h * dpr);
      c.style.width = `${w}px`;
      c.style.height = `${h}px`;
    };
    fit(bodyRef.current, size.w, size.h);
    fit(axisRef.current, size.w, AXIS_H);
    fit(overviewRef.current, size.w, OVERVIEW_H);
    draw();
  }, [size, draw]);

  useEffect(() => {
    requestDraw();
  });

  // ------------------------------------------------------------ data
  const reload = useCallback(async () => {
    try {
      const r = await fetch('/api/schedule/board');
      if (r.status === 404) {
        setData(null);
        setStatus('empty');
        return;
      }
      if (!r.ok) throw new Error(String(r.status));
      const parsed = parseBoard(await r.json());
      if (!view.current.init && parsed.events.length) {
        const now = Date.now();
        view.current.t0 = now >= parsed.tMin && now <= parsed.tMax ? now - DAY : parsed.tMin - DAY / 2;
        // short-cycle plants: open on the bulk of the work, not a month of mostly empty days
        const ends = parsed.events.map((e) => e.end).sort((a, b) => a - b);
        const days = (ends[Math.floor(ends.length * 0.9)] - view.current.t0) / DAY + 0.5;
        const w = live.current.size.w;
        if (w > 0 && days > 0) view.current.ppd = Math.min(Math.max(w / days, view.current.ppd), 480);
        view.current.init = true;
      }
      setData(parsed);
      setStatus('ready');
      live.current.props.onDims?.(boardDimensions(parsed));
    } catch {
      setStatus('error');
    }
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  // ------------------------------------------------------------ view control
  const stopAnim = () => {
    ui.current.anim++;
    ui.current.target = null;
  };

  const animateTo = useCallback(
    (t0: number, ppd: number) => {
      const from = { ...view.current };
      const id = ++ui.current.anim;
      ui.current.target = { t0, ppd };
      const began = performance.now();
      const step = (now: number) => {
        if (id !== ui.current.anim) return;
        const k = Math.min((now - began) / 240, 1);
        const e = 1 - Math.pow(1 - k, 3);
        const w = live.current.size.w;
        // ease the centre time and the zoom together so the motion feels anchored
        const c0 = from.t0 + (w / 2 / from.ppd) * DAY;
        const c1 = t0 + (w / 2 / ppd) * DAY;
        const p = from.ppd * Math.pow(ppd / from.ppd, e);
        view.current.ppd = p;
        view.current.t0 = c0 + (c1 - c0) * e - (w / 2 / p) * DAY;
        draw();
        if (k < 1) requestAnimationFrame(step);
        else ui.current.target = null;
      };
      requestAnimationFrame(step);
    },
    [draw]
  );

  const zoomAt = useCallback(
    (x: number, factor: number, animate = false) => {
      const { t0, ppd } = (animate && ui.current.target) || view.current;
      const next = Math.min(Math.max(ppd * factor, MIN_PPD), MAX_PPD);
      const anchor = t0 + (x / ppd) * DAY;
      const target = anchor - (x / next) * DAY;
      if (animate) {
        animateTo(target, next);
      } else {
        stopAnim();
        view.current.ppd = next;
        view.current.t0 = target;
        requestDraw();
      }
    },
    [animateTo, requestDraw]
  );

  const flashEvent = useCallback(
    (id: string) => {
      ui.current.flash = { id, start: performance.now() };
      const tickFlash = () => {
        const f = ui.current.flash;
        if (!f || f.id !== id) return;
        if (performance.now() - f.start >= 1400) ui.current.flash = null;
        draw();
        if (ui.current.flash) requestAnimationFrame(tickFlash);
      };
      requestAnimationFrame(tickFlash);
    },
    [draw]
  );

  useImperativeHandle(
    ref,
    () => ({
      reload,
      locate(term: string) {
        const { layout, size } = live.current;
        const t = term.trim().toUpperCase();
        if (!t || !layout) return false;
        let best: { row: WcLayout; ev: BoardEvent } | null = null;
        for (const hit of layout.where.values()) {
          if (hit.ev.search.includes(t) && (!best || hit.ev.start < best.ev.start)) best = hit;
        }
        if (!best) return false;
        ui.current.selectedOrder = best.ev.orderId;
        animateTo(best.ev.start - ((size.w * 0.3) / view.current.ppd) * DAY, view.current.ppd);
        const top = best.row.y + ROW_PAD + best.ev.lane * best.row.laneH - size.h / 2;
        scrollRef.current?.scrollTo({ top: Math.max(top, 0), behavior: 'smooth' });
        flashEvent(best.ev.id);
        return true;
      },
      zoomIn: () => zoomAt(live.current.size.w / 2, 1.7, true),
      zoomOut: () => zoomAt(live.current.size.w / 2, 1 / 1.7, true),
      zoomToSpan(start: Date, end: Date) {
        const days = Math.max((end.getTime() - start.getTime()) / DAY, 1 / 24);
        animateTo(start.getTime(), Math.min(Math.max(live.current.size.w / days, MIN_PPD), MAX_PPD));
      },
      goToday() {
        const ppd = (ui.current.target ?? view.current).ppd;
        animateTo(Date.now() - (live.current.size.w / 2 / ppd) * DAY, ppd);
      },
    }),
    [reload, animateTo, zoomAt, flashEvent]
  );

  // ------------------------------------------------------------ pointer
  const hitTest = (x: number, y: number) => {
    const layout = live.current.layout;
    if (!layout) return { rowIndex: -1, ev: null as BoardEvent | null };
    const sy = y + (scrollRef.current?.scrollTop || 0);
    const rowIndex = rowIndexAt(layout, sy);
    const row = rowIndex >= 0 ? layout.rows[rowIndex] : null;
    if (!row || row.kind !== 'wc') return { rowIndex, ev: null };
    const lane = Math.floor((sy - row.y - ROW_PAD) / row.laneH);
    const { t0, ppd } = view.current;
    const t = t0 + (x / ppd) * DAY;
    const slack = (2 / ppd) * DAY;
    const ev = row.events.find((e) => e.lane === lane && t >= e.start - slack && t <= Math.max(e.end, e.start + slack) + slack) || null;
    return { rowIndex, ev };
  };

  const hideTip = () => {
    window.clearTimeout(ui.current.tipTimer);
    if (tipRef.current) tipRef.current.style.display = 'none';
  };

  const placeTip = (clientX: number, clientY: number) => {
    const tip = tipRef.current;
    const root = rootRef.current;
    if (!tip || !root) return;
    const box = root.getBoundingClientRect();
    let left = clientX - box.left + 16;
    let top = clientY - box.top + 18;
    if (left + tip.offsetWidth > box.width - 8) left = clientX - box.left - tip.offsetWidth - 14;
    if (top + tip.offsetHeight > box.height - 8) top = Math.max(box.height - tip.offsetHeight - 8, 4);
    tip.style.left = `${Math.max(left, 4)}px`;
    tip.style.top = `${top}px`;
  };

  const showTip = (ev: BoardEvent, clientX: number, clientY: number) => {
    const tip = tipRef.current;
    if (!tip) return;
    const shim = { name: ev.name, startDate: new Date(ev.start), endDate: new Date(ev.end), getData: (k: string) => ev.raw[k] };
    let html = eventTooltipHtml(shim);
    if (live.current.data?.mode !== 'nav' && ev.navStart != null && ev.navEnd != null) {
      const slip = Math.round((ev.start - ev.navStart) / DAY);
      html += `<div class="tb-tip-nav">BC planned ${esc(fmtDateTime(ev.navStart))} → ${esc(fmtDateTime(ev.navEnd))}${
        slip ? ` · <b>${slip > 0 ? '+' : ''}${slip}d</b> in this plan` : ''
      }</div>`;
    }
    tip.innerHTML = html; // built from escaped values only
    tip.style.display = 'block';
    placeTip(clientX, clientY);
  };

  const local = (e: { clientX: number; clientY: number }, el: HTMLElement) => {
    const box = el.getBoundingClientRect();
    return { x: e.clientX - box.left, y: e.clientY - box.top };
  };

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (e.button !== 0) return;
    const { x, y } = local(e, e.currentTarget);
    const { ev } = hitTest(x, y);
    hideTip();
    stopAnim();
    e.currentTarget.setPointerCapture(e.pointerId);
    ui.current.drag =
      ev && !props.readOnly
        ? { kind: 'move', x, y, ev, dt: 0, moved: false }
        : { kind: 'pan', x, y, t0: view.current.t0, scroll: scrollRef.current?.scrollTop || 0, moved: false, ev };
  };

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const { x, y } = local(e, e.currentTarget);
    const u = ui.current;
    const d = u.drag;
    if (d && d.kind !== 'overview') {
      if (!d.moved && Math.hypot(x - d.x, y - d.y) < 4) return;
      d.moved = true;
      if (d.kind === 'pan') {
        view.current.t0 = d.t0 - ((x - d.x) / view.current.ppd) * DAY;
        if (scrollRef.current) scrollRef.current.scrollTop = d.scroll - (y - d.y);
        e.currentTarget.style.cursor = 'grabbing';
      } else {
        const ppd = view.current.ppd;
        const snap = SNAPS.find((s) => (s / DAY) * ppd >= 5) ?? DAY;
        d.dt = Math.round((((x - d.x) / ppd) * DAY) / snap) * snap;
        e.currentTarget.style.cursor = 'ew-resize';
      }
      requestDraw();
      return;
    }
    const { rowIndex, ev } = hitTest(x, y);
    e.currentTarget.style.cursor = ev ? 'pointer' : 'default';
    if (u.hoverRow !== rowIndex || u.hoverId !== (ev?.id ?? null)) {
      u.hoverRow = rowIndex;
      u.hoverId = ev?.id ?? null;
      u.hoverOrder = ev?.orderId ?? null;
      hideTip();
      if (ev) {
        const { clientX, clientY } = e;
        u.tipTimer = window.setTimeout(() => showTip(ev, clientX, clientY), 160);
      }
      requestDraw();
    } else if (ev && tipRef.current?.style.display === 'block') {
      placeTip(e.clientX, e.clientY);
    }
  };

  const onPointerUp = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const u = ui.current;
    const d = u.drag;
    u.drag = null;
    e.currentTarget.style.cursor = 'default';
    if (!d || d.kind === 'overview') return;
    if (!d.moved) {
      u.selectedOrder = d.ev ? d.ev.orderId : null; // click a bar to trace its order, click empty space to clear
    } else if (d.kind === 'move' && d.dt) {
      const oldStart = new Date(d.ev.start);
      d.ev.start += d.dt;
      d.ev.end += d.dt;
      setMoves((n) => n + 1);
      props.onManualMove?.({
        orderId: d.ev.orderId,
        operationId: d.ev.id,
        operation: String(d.ev.raw.operation || 'operation'),
        oldStart,
        newStart: new Date(d.ev.start),
      });
    }
    requestDraw();
  };

  const onLeave = () => {
    const u = ui.current;
    if (u.drag) return;
    u.hoverId = u.hoverOrder = null;
    u.hoverRow = -1;
    hideTip();
    requestDraw();
  };

  const onContextMenu = (e: React.MouseEvent<HTMLCanvasElement>) => {
    e.preventDefault();
    const { x, y } = local(e, e.currentTarget);
    const { ev } = hitTest(x, y);
    hideTip();
    if (!ev || !rootRef.current) return setMenu(null);
    const p = local(e, rootRef.current);
    ui.current.selectedOrder = ev.orderId;
    setMenu({ x: p.x, y: p.y, ev });
  };

  // overview strip: click or drag to move the visible window across the whole horizon
  const overviewTo = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const d = live.current.data;
    if (!d) return;
    const { x } = local(e, e.currentTarget);
    const w = live.current.size.w;
    const t0 = d.axis.starts[0];
    const span = d.axis.starts[d.axis.days] - t0;
    stopAnim();
    view.current.t0 = t0 + (x / w) * span - (w / 2 / view.current.ppd) * DAY;
    requestDraw();
  };

  // wheel: Ctrl = zoom at the cursor, Shift / sideways = pan time, plain = scroll rows
  useEffect(() => {
    const body = bodyRef.current;
    const axis = axisRef.current;
    if (!body || !axis) return;
    const onWheel = (e: WheelEvent) => {
      const overAxis = e.currentTarget === axis;
      const x = e.clientX - (e.currentTarget as HTMLElement).getBoundingClientRect().left;
      if (e.ctrlKey || e.metaKey || overAxis) {
        e.preventDefault();
        zoomAt(x, Math.exp(-e.deltaY * 0.0016));
      } else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        e.preventDefault();
        stopAnim();
        view.current.t0 += (((e.deltaX || e.deltaY) * 1.2) / view.current.ppd) * DAY;
        requestDraw();
      }
      hideTip();
    };
    body.addEventListener('wheel', onWheel, { passive: false });
    axis.addEventListener('wheel', onWheel, { passive: false });
    return () => {
      body.removeEventListener('wheel', onWheel);
      axis.removeEventListener('wheel', onWheel);
    };
  }, [zoomAt, requestDraw]);

  const onKeyDown = (e: React.KeyboardEvent) => {
    const w = live.current.size.w;
    const { t0, ppd } = view.current;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      animateTo(t0 + (e.key === 'ArrowLeft' ? -1 : 1) * ((w * 0.25) / ppd) * DAY, ppd);
    } else if (e.key === '+' || e.key === '=') {
      zoomAt(w / 2, 1.7, true);
    } else if (e.key === '-') {
      zoomAt(w / 2, 1 / 1.7, true);
    } else if (e.key === 'Escape') {
      ui.current.selectedOrder = null;
      setMenu(null);
      requestDraw();
    } else {
      return;
    }
    e.preventDefault();
  };

  const toggleGroup = (key: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (!next.delete(key)) next.add(key);
      return next;
    });

  const message =
    status === 'loading'
      ? 'Loading schedule…'
      : status === 'error'
        ? 'Could not load the schedule.'
        : status === 'empty'
          ? 'Waiting for a schedule…'
          : layout && !layout.rows.length
            ? 'Nothing matches the current filter.'
            : '';

  return (
    <div className="tb" ref={rootRef} tabIndex={0} onKeyDown={onKeyDown}>
      <div className="tb-head" style={{ height: AXIS_H }}>
        <div className="tb-corner" style={{ width: LEFT_W }}>
          <span>Work center</span>
          <span>Mach.</span>
        </div>
        <canvas
          ref={axisRef}
          className="tb-axis"
          title="Scroll to zoom · double-click to zoom in"
          onDoubleClick={(e) => zoomAt(local(e, e.currentTarget).x, 2.2, true)}
        />
      </div>
      <div
        className="tb-scroll"
        ref={scrollRef}
        onScroll={() => {
          hideTip();
          requestDraw();
        }}
      >
        <div className="tb-inner" style={{ height: layout?.totalH ?? 0 }}>
          <div className="tb-left" style={{ width: LEFT_W }}>
            {layout?.rows.map((r) =>
              r.kind === 'group' ? (
                <div key={`g:${r.key}`} className="tb-group" style={{ height: r.h }} onClick={() => toggleGroup(r.key)}>
                  <span className="tb-caret">{r.collapsed ? '▸' : '▾'}</span>
                  <b>{r.label}</b>
                  <span className="tb-meta">
                    {r.members.length} wc · {r.ops.toLocaleString()} ops
                    {r.late > 0 && <em> · {r.late.toLocaleString()} late</em>}
                  </span>
                </div>
              ) : (
                <div
                  key={r.key}
                  className="tb-row"
                  style={{ height: r.h }}
                  title={[
                    r.row.id,
                    ...Object.entries(r.row.dimensions || {}).map(([k, v]) => `${k}: ${v}`),
                    r.row.infinite ? 'Unlimited capacity' : `${r.row.machines} machine(s), ${r.row.capacity} in parallel on the plant calendar`,
                    props.readOnly ? '' : 'Click to plan this work center',
                  ]
                    .filter(Boolean)
                    .join('\n')}
                  onClick={() => !props.readOnly && props.onOpenWorkCenter?.(r.row.id)}
                >
                  <span className="tb-name">{r.row.name}</span>
                  {r.late > 0 && <span className="tb-late">{r.late}</span>}
                  <span className="tb-mach">{r.row.infinite ? '∞' : r.row.machines}</span>
                </div>
              )
            )}
          </div>
          <div className="tb-stage" style={{ height: size.h }}>
            <canvas
              ref={bodyRef}
              onPointerDown={onPointerDown}
              onPointerMove={onPointerMove}
              onPointerUp={onPointerUp}
              onPointerCancel={onPointerUp}
              onPointerLeave={onLeave}
              onContextMenu={onContextMenu}
              onDoubleClick={(e) => {
                const { x, y } = local(e, e.currentTarget);
                const { ev } = hitTest(x, y);
                if (ev) props.onOpenSupply?.(ev.orderId);
              }}
            />
            {message && <div className="tb-message">{message}</div>}
          </div>
        </div>
      </div>
      <div className="tb-foot" style={{ height: OVERVIEW_H }}>
        <div className="tb-stats" style={{ width: LEFT_W }} title="Drag to pan · Ctrl + scroll to zoom · click an order to trace it · double-click for its supply lane">
          <div>
            {layout ? (
              <>
                {layout.wcs} work centers · {layout.ops.toLocaleString()} ops · <em>{layout.late.toLocaleString()} late</em>
              </>
            ) : (
              '—'
            )}
          </div>
          <div className="tb-legend">
            <i className="ok" /> on time <i className="late" /> late <i className="wait" /> material-gated <i className="short" /> short
          </div>
        </div>
        <canvas
          ref={overviewRef}
          className="tb-overview"
          title="Whole schedule — click or drag to jump"
          onPointerDown={(e) => {
            e.currentTarget.setPointerCapture(e.pointerId);
            ui.current.drag = { kind: 'overview' };
            overviewTo(e);
          }}
          onPointerMove={(e) => ui.current.drag?.kind === 'overview' && overviewTo(e)}
          onPointerUp={() => (ui.current.drag = null)}
          onPointerCancel={() => (ui.current.drag = null)}
        />
      </div>
      <div className="tb-tip" ref={tipRef} />
      {menu && (
        <>
          <div className="tb-menu-backdrop" onPointerDown={() => setMenu(null)} onContextMenu={(e) => (e.preventDefault(), setMenu(null))} />
          <div className="tb-menu" style={{ left: menu.x, top: menu.y }}>
            <div className="tb-menu-title">{menu.ev.orderId}</div>
            <button
              onClick={() => {
                props.onOpenSupply?.(menu.ev.orderId);
                setMenu(null);
              }}
            >
              Supply lane
            </button>
            <button
              onClick={() => {
                props.onFilterOrder?.(menu.ev.orderId);
                setMenu(null);
              }}
            >
              Show only this order
            </button>
            {!props.readOnly && (
              <button
                onClick={() => {
                  props.onOpenWorkCenter?.(menu.ev.wc);
                  setMenu(null);
                }}
              >
                Plan this work center
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
});

export default TaktBoard;
