// Work-center planning lanes: order cards on machine lanes, dragged to re-time
// or re-lane. DOM cards (rich text) over a canvas time grid.
import { forwardRef, memo, useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState, type ReactNode } from 'react';
import { eventTooltipHtml } from '../tooltip';
import { drawAxis, drawTimeBackdrop, type View } from './draw';
import { DAY, HOUR, type BoardCalendar } from './model';
import './board.css';

const ROW_H = 96;
const WC_W = 190;
const LANE_W = 115;
const LEFT_W = WC_W + LANE_W;
const AXIS_H = 46;
const MIN_PPD = 8;
const MAX_PPD = 2600;
const DEFAULT_PPD = 160;
const FIT_CARD_W = 130; // px a typical job gets when the view first opens
const SNAPS = [0.25 * HOUR, 0.5 * HOUR, HOUR, 4 * HOUR, DAY];

export type PlanLane = { id: string; name: string; wcId: string; wcName: string; wcInfo: string; lane: number };
export type PlanCard = { id: string; laneId: string; start: number; end: number; raw: Record<string, any> };
export type PlanMenuItem = { label: string; onClick(): void };

export type PlanBoardHandle = {
  zoomIn(): void;
  zoomOut(): void;
  scrollTo(t: number): void;
  /** Start at `t`, zoomed so a job of `typical` ms is wide enough to read. */
  fit(t: number, typical: number): void;
};

type Props = {
  lanes: PlanLane[];
  cards: PlanCard[];
  calendar: BoardCalendar | null;
  cardClass(raw: Record<string, any>): string;
  renderCard(raw: Record<string, any>): ReactNode;
  menuFor(card: PlanCard): PlanMenuItem[];
  onMove(card: PlanCard, lane: PlanLane, start: Date): void;
  onOpen(card: PlanCard): void;
};

type Drag =
  | { kind: 'pan'; x: number; y: number; t0: number; scroll: number; moved: boolean }
  | { kind: 'card'; x: number; y: number; card: PlanCard; moved: boolean };

const CardBody = memo(function CardBody({ raw, render }: { raw: Record<string, any>; render: Props['renderCard'] }) {
  return <>{render(raw)}</>;
});

const PlanBoard = forwardRef<PlanBoardHandle, Props>(function PlanBoard(props, ref) {
  const { lanes, cards } = props;
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [view, setViewState] = useState({ t0: Date.now() - DAY, ppd: DEFAULT_PPD });
  const [dragging, setDragging] = useState<{ id: string; dt: number; dy: number; laneIndex: number; ok: boolean } | null>(null);
  const [moved, setMoved] = useState<Record<string, { start: number; laneId: string }>>({}); // dropped, awaiting the server's answer
  const [menu, setMenu] = useState<{ x: number; y: number; card: PlanCard } | null>(null);

  const rootRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const backRef = useRef<HTMLCanvasElement>(null);
  const axisRef = useRef<HTMLCanvasElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const live = useRef({ view, shown: view, size, lanes, props, drag: null as Drag | null, raf: 0, tipTimer: 0, lastClick: { id: '', at: 0 } });
  live.current.shown = view;
  live.current.size = size;
  live.current.lanes = lanes;
  live.current.props = props;

  useEffect(() => setMoved({}), [cards]);

  const laneIndex = useMemo(() => new Map(lanes.map((l, i) => [l.id, i])), [lanes]);

  // ------------------------------------------------------------ view
  const setView = useCallback((next: { t0: number; ppd: number }) => {
    live.current.view = next;
    if (live.current.raf) return;
    live.current.raf = requestAnimationFrame(() => {
      live.current.raf = 0;
      setViewState(live.current.view);
    });
  }, []);

  const zoomAt = useCallback(
    (x: number, factor: number) => {
      const { t0, ppd } = live.current.view;
      const next = Math.min(Math.max(ppd * factor, MIN_PPD), MAX_PPD);
      setView({ ppd: next, t0: t0 + (x / ppd) * DAY - (x / next) * DAY });
    },
    [setView]
  );

  useImperativeHandle(
    ref,
    () => ({
      zoomIn: () => zoomAt(live.current.size.w / 2, 1.6),
      zoomOut: () => zoomAt(live.current.size.w / 2, 1 / 1.6),
      scrollTo: (t: number) => setView({ ppd: live.current.view.ppd, t0: t - (40 / live.current.view.ppd) * DAY }),
      fit: (t: number, typical: number) => {
        const ppd = typical > 0 ? Math.min(Math.max((FIT_CARD_W * DAY) / typical, DEFAULT_PPD), MAX_PPD) : DEFAULT_PPD;
        setView({ ppd, t0: t - (40 / ppd) * DAY });
      },
    }),
    [zoomAt, setView]
  );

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

  // ------------------------------------------------------------ canvas: time grid, lane lines, axis
  const paint = useCallback(() => {
    const { shown: view, size, lanes, props } = live.current;
    if (!size.w || !size.h) return;
    const dpr = window.devicePixelRatio || 1;
    const scrollY = scrollRef.current?.scrollTop || 0;
    const v: View = { t0: view.t0, ppd: view.ppd, w: size.w, h: size.h, scrollY };
    const now = Date.now();
    const back = backRef.current?.getContext('2d');
    if (back) {
      back.setTransform(dpr, 0, 0, dpr, 0, 0);
      drawTimeBackdrop(back, v, props.calendar);
      lanes.forEach((lane, i) => {
        const y = i * ROW_H - scrollY;
        if (y < -2 || y > size.h) return;
        back.fillStyle = lane.lane === 0 ? 'rgba(245,184,78,0.33)' : '#232936';
        back.fillRect(0, y, size.w, lane.lane === 0 && i > 0 ? 2 : 1);
      });
      const nowX = ((now - view.t0) * view.ppd) / DAY;
      if (nowX >= 0 && nowX <= size.w) {
        back.fillStyle = 'rgba(245,184,78,0.85)';
        back.fillRect(Math.round(nowX), 0, 1.5, size.h);
      }
    }
    const axis = axisRef.current?.getContext('2d');
    if (axis) {
      axis.setTransform(dpr, 0, 0, dpr, 0, 0);
      drawAxis(axis, v, AXIS_H, props.calendar, now);
    }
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
    fit(backRef.current, size.w, size.h);
    fit(axisRef.current, size.w, AXIS_H);
  }, [size]);

  useEffect(() => {
    paint();
  });

  // ------------------------------------------------------------ tooltip
  const hideTip = () => {
    window.clearTimeout(live.current.tipTimer);
    if (tipRef.current) tipRef.current.style.display = 'none';
  };

  const showTip = (card: PlanCard, clientX: number, clientY: number) => {
    const tip = tipRef.current;
    const root = rootRef.current;
    if (!tip || !root) return;
    const shim = { name: card.raw.name, startDate: new Date(card.start), endDate: new Date(card.end), getData: (k: string) => card.raw[k] };
    tip.innerHTML = eventTooltipHtml(shim); // built from escaped values only
    tip.style.display = 'block';
    const box = root.getBoundingClientRect();
    let left = clientX - box.left + 16;
    let top = clientY - box.top + 18;
    if (left + tip.offsetWidth > box.width - 8) left = clientX - box.left - tip.offsetWidth - 14;
    if (top + tip.offsetHeight > box.height - 8) top = Math.max(box.height - tip.offsetHeight - 8, 4);
    tip.style.left = `${Math.max(left, 4)}px`;
    tip.style.top = `${top}px`;
  };

  // ------------------------------------------------------------ pointer
  const cardAt = (target: EventTarget | null): PlanCard | null => {
    const el = (target as HTMLElement | null)?.closest?.('[data-card]') as HTMLElement | null;
    return el ? props.cards.find((c) => c.id === el.dataset.card) || null : null;
  };

  const stagePoint = (e: { clientX: number; clientY: number }) => {
    const box = stageRef.current!.getBoundingClientRect();
    return { x: e.clientX - box.left, y: e.clientY - box.top };
  };

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    hideTip();
    const card = cardAt(e.target);
    const { x, y } = stagePoint(e);
    e.currentTarget.setPointerCapture(e.pointerId);
    live.current.drag = card
      ? { kind: 'card', x, y, card, moved: false }
      : { kind: 'pan', x, y, t0: live.current.view.t0, scroll: scrollRef.current?.scrollTop || 0, moved: false };
  };

  const dropTarget = (card: PlanCard, x: number, y: number, d: { x: number; y: number }) => {
    const { view, lanes } = live.current;
    const snap = SNAPS.find((s) => (s / DAY) * view.ppd >= 5) ?? DAY;
    const dt = Math.round((((x - d.x) / view.ppd) * DAY) / snap) * snap;
    const index = Math.min(Math.max(Math.floor(y / ROW_H), 0), lanes.length - 1);
    const from = lanes.find((l) => l.id === card.laneId);
    // cards move between lanes of their own work center only
    return { dt, index, ok: !!from && lanes[index]?.wcId === from.wcId };
  };

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = live.current.drag;
    const { x, y } = stagePoint(e);
    if (!d) {
      const card = cardAt(e.target);
      window.clearTimeout(live.current.tipTimer);
      if (card && tipRef.current?.style.display !== 'block') {
        const { clientX, clientY } = e;
        live.current.tipTimer = window.setTimeout(() => showTip(card, clientX, clientY), 550);
      } else if (!card) {
        hideTip();
      }
      return;
    }
    if (!d.moved && Math.hypot(x - d.x, y - d.y) < 4) return;
    d.moved = true;
    if (d.kind === 'pan') {
      setView({ ppd: live.current.view.ppd, t0: d.t0 - ((x - d.x) / live.current.view.ppd) * DAY });
      if (scrollRef.current) scrollRef.current.scrollTop = d.scroll - (y - d.y);
    } else {
      const t = dropTarget(d.card, x, y, d);
      setDragging({ id: d.card.id, dt: t.dt, dy: y - d.y, laneIndex: t.index, ok: t.ok });
    }
  };

  const onPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = live.current.drag;
    live.current.drag = null;
    setDragging(null);
    if (!d || d.kind !== 'card') return;
    if (!d.moved) {
      // double-click, detected here because pointer capture retargets the browser's own dblclick
      const last = live.current.lastClick;
      const now = performance.now();
      if (last.id === d.card.id && now - last.at < 400) props.onOpen(d.card);
      live.current.lastClick = { id: d.card.id, at: now };
      return;
    }
    const { x, y } = stagePoint(e);
    const t = dropTarget(d.card, x, y, d);
    const lane = live.current.lanes[t.index];
    if (!t.ok || (!t.dt && lane.id === d.card.laneId)) return;
    const start = d.card.start + t.dt;
    setMoved((m) => ({ ...m, [d.card.id]: { start, laneId: lane.id } }));
    props.onMove(d.card, lane, new Date(start));
  };

  // wheel: Ctrl (or over the dates) = zoom at the cursor, Shift / sideways = pan time, plain = scroll lanes
  useEffect(() => {
    const stage = stageRef.current;
    const axis = axisRef.current;
    if (!stage || !axis) return;
    const onWheel = (e: WheelEvent) => {
      const overAxis = e.currentTarget === axis;
      const x = e.clientX - (overAxis ? axis : stage).getBoundingClientRect().left;
      if (e.ctrlKey || e.metaKey || overAxis) {
        e.preventDefault();
        zoomAt(x, Math.exp(-e.deltaY * 0.0016));
      } else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        e.preventDefault();
        const { t0, ppd } = live.current.view;
        setView({ ppd, t0: t0 + (((e.deltaX || e.deltaY) * 1.2) / ppd) * DAY });
      }
      hideTip();
    };
    stage.addEventListener('wheel', onWheel, { passive: false });
    axis.addEventListener('wheel', onWheel, { passive: false });
    return () => {
      stage.removeEventListener('wheel', onWheel);
      axis.removeEventListener('wheel', onWheel);
    };
  }, [zoomAt, setView]);

  // ------------------------------------------------------------ render
  const tR = view.t0 + (size.w / view.ppd) * DAY;
  const pad = (300 / view.ppd) * DAY;
  const X = (t: number) => ((t - view.t0) * view.ppd) / DAY;

  return (
    <div className="pb" ref={rootRef}>
      <div className="tb-head" style={{ height: AXIS_H }}>
        <div className="tb-corner pb-corner" style={{ width: LEFT_W }}>
          <span style={{ width: WC_W - 14 }}>Work center</span>
          <span style={{ flex: 1 }}>Lane</span>
        </div>
        <canvas ref={axisRef} className="tb-axis" title="Scroll to zoom" />
      </div>
      <div className="tb-scroll" ref={scrollRef} onScroll={paint}>
        <div className="tb-inner" style={{ height: lanes.length * ROW_H }}>
          <div className="tb-left" style={{ width: LEFT_W }}>
            {lanes.map((l, i) => (
              <div key={l.id} className={l.lane === 0 && i > 0 ? 'pb-lane first' : 'pb-lane'} style={{ height: ROW_H }}>
                <div className="fc-wc" style={{ width: WC_W - 14 }}>
                  {l.lane === 0 && (
                    <>
                      <b>{l.wcName}</b>
                      <div className="fc-muted">{l.wcInfo}</div>
                    </>
                  )}
                </div>
                <div className="pb-lane-name">{l.name}</div>
              </div>
            ))}
          </div>
          <div
            className="pb-stage"
            ref={stageRef}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onPointerLeave={() => !live.current.drag && hideTip()}
            onContextMenu={(e) => {
              e.preventDefault();
              hideTip();
              const card = cardAt(e.target);
              const root = rootRef.current;
              if (!card || !root) return setMenu(null);
              const box = root.getBoundingClientRect();
              setMenu({ x: e.clientX - box.left, y: e.clientY - box.top, card });
            }}
          >
            <canvas ref={backRef} className="pb-back" />
            {dragging && (
              <div
                className={dragging.ok ? 'pb-target' : 'pb-target bad'}
                style={{ top: dragging.laneIndex * ROW_H, height: ROW_H }}
              />
            )}
            {cards.map((card) => {
              const pos = moved[card.id];
              const drag = dragging?.id === card.id ? dragging : null;
              const start = (pos?.start ?? card.start) + (drag?.dt ?? 0);
              const end = start + (card.end - card.start);
              if (end < view.t0 - pad || start > tR + pad) return null;
              const row = laneIndex.get(pos?.laneId ?? card.laneId);
              if (row === undefined) return null;
              const x = X(start);
              const width = Math.max(X(end) - x, 8);
              return (
                <div
                  key={card.id}
                  data-card={card.id}
                  className={`pb-card ${props.cardClass(card.raw)}${drag ? ' dragging' : ''}`}
                  style={{ transform: `translate(${x}px, ${row * ROW_H + 4 + (drag?.dy ?? 0)}px)`, width, height: ROW_H - 8 }}
                >
                  {/* text stays in view while a long card runs off the left edge */}
                  <div className="pb-card-in" style={{ marginLeft: Math.min(Math.max(-x, 0), Math.max(width - 60, 0)) }}>
                    <CardBody raw={card.raw} render={props.renderCard} />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
      <div className="tb-tip" ref={tipRef} />
      {menu && (
        <>
          <div className="tb-menu-backdrop" onPointerDown={() => setMenu(null)} onContextMenu={(e) => (e.preventDefault(), setMenu(null))} />
          <div className="tb-menu" style={{ left: menu.x, top: menu.y }}>
            <div className="tb-menu-title">{String(menu.card.raw.name)}</div>
            {props.menuFor(menu.card).map((item) => (
              <button
                key={item.label}
                onClick={() => {
                  setMenu(null);
                  item.onClick();
                }}
              >
                {item.label}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
});

export default PlanBoard;
