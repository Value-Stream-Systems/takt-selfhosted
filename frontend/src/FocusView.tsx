import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import AlignPanel, { userHeaders } from './AlignPanel';
import PlanBoard, { type PlanBoardHandle, type PlanCard, type PlanLane, type PlanMenuItem } from './board/PlanBoard';
import type { BoardCalendar } from './board/model';

type WorkCenterRow = {
  id: string;
  name: string;
  machines: number;
  infinite: boolean;
  ops: number;
  late_ops: number;
  hours: number;
  pinned: number;
};

export type FocusEvent = {
  id: string;
  name: string;
  startDate: string;
  endDate: string;
  workCenter: string;
  itemNo: string;
  operation: string;
  customer: string;
  late: boolean;
  dueDate: string;
  pinned: boolean;
  suggested: boolean;
  pinMode: string;
};

type Props = {
  initial: string[];
  onClose: () => void;
  onLocateOrder: (orderId: string) => void;
  lateBefore?: number;
  onPlanned: () => void;
};

type PinConflict = { op_id: string; order_id: string; mode: string; reason: string; shift_hours?: number };
type PlanSummary = {
  lateBefore?: number;
  lateAfter: number;
  status: string;
  seconds: number;
  pins: { total: number; honored: number; conflicts: PinConflict[]; skipped: string[] } | null;
};

const MATERIAL_LABEL: Record<string, string> = {
  covered: 'Material ✓',
  waiting: 'Waiting on PO',
  short: 'Short',
};

const hrs = (m: number) => (m >= 60 ? `${Math.round((m / 60) * 10) / 10}h` : `${Math.round(m)}m`);
const qtyFmt = (n: number) => (n >= 1000 ? Math.round(n).toLocaleString() : String(Math.round(n * 10) / 10));
const pad = (n: number) => String(n).padStart(2, '0');
// schedule times are plant-local wall clock; never send UTC
const localIso = (d: Date) =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:00`;

const pinBadge = (e: Record<string, any>) =>
  (e.pinConflict ? '⚠ ' : '') + (e.pinned ? (e.pinMode === 'order' ? '🔗 ' : '📌 ') : e.suggested ? '📍 ' : '');

const cardClass = (e: Record<string, any>) =>
  [
    e.late ? 'fc-late' : 'fc-ok',
    e.pinned ? 'fc-pinned' : e.suggested ? 'fc-suggested' : '',
    e.pinPending ? 'fc-pending' : '',
    e.pinConflict ? 'fc-conflict' : '',
  ]
    .filter(Boolean)
    .join(' ');

// card brick: the hover details, readable without hovering
const renderCard = (e: Record<string, any>) => {
  const material: string = e.material || 'none';
  const pct = e.progress || e.orderProgress || 0;
  return (
    <div className="fc-card">
      <div className="fc-line fc-head">
        <b>
          {pinBadge(e)}
          {e.name}
        </b>
        <span className="fc-chips">
          {e.color && (
            <span className="fc-chip fc-color" title={`Resin color ${e.color}`}>
              {/^#[0-9a-fA-F]{3,8}$/.test(e.colorHex || '') && <i style={{ background: e.colorHex }} />}
              {e.color}
            </span>
          )}
          {e.navStatus && <span className={`fc-chip fc-status-${String(e.navStatus).replace(/\s/g, '').toLowerCase()}`}>{e.navStatus}</span>}
          {e.tier && <span className="fc-chip fc-tier">Tier {e.tier}</span>}
          {material !== 'none' && <span className={`fc-chip fc-mat-${material}`}>{MATERIAL_LABEL[material]}</span>}
          {pct > 0 && <span className="fc-chip fc-pct">{pct}%</span>}
        </span>
      </div>
      <div className="fc-line">
        {e.itemNo || ''} · {e.operation || ''}
      </div>
      <div className="fc-line fc-muted">{e.customer || 'No customer (stock)'}</div>
      <div className="fc-line">
        <span className={e.late ? 'fc-due fc-due-late' : 'fc-due'}>
          Due {(e.dueDate || '').slice(0, 10)}
          {e.late ? ' · LATE' : ''}
        </span>
        <span className="fc-muted">
          {' '}
          · qty {qtyFmt(e.quantity || 0)} · setup {hrs(e.setupMinutes || 0)} · run {hrs(e.runMinutes || 0)}
        </span>
      </div>
    </div>
  );
};

type Board = { lanes: PlanLane[]; cards: PlanCard[]; calendar: BoardCalendar | null };
const EMPTY: Board = { lanes: [], cards: [], calendar: null };

export default function FocusView({ initial, onClose, onLocateOrder, lateBefore, onPlanned }: Props) {
  const ref = useRef<PlanBoardHandle>(null);
  const fitted = useRef(false);
  const [centers, setCenters] = useState<WorkCenterRow[]>([]);
  const [selected, setSelected] = useState<string[]>(initial);
  const [active, setActive] = useState<string>(initial[0] || '');
  const [pick, setPick] = useState('');
  const [error, setError] = useState('');
  const [events, setEvents] = useState<FocusEvent[]>([]);
  const [board, setBoard] = useState<Board>(EMPTY);
  const [panelOpen, setPanelOpen] = useState(true);
  const [pending, setPending] = useState(0);
  const [planning, setPlanning] = useState(false);
  const [summary, setSummary] = useState<PlanSummary | null>(null);
  const selectedRef = useRef(selected);
  selectedRef.current = selected;

  const loadCenters = useCallback(() => {
    fetch('/api/focus/workcenters')
      .then((r) => (r.ok ? r.json() : Promise.reject(r.statusText)))
      .then((j) => setCenters(j.workCenters || []))
      .catch(() => setError('No schedule loaded — run the schedule first.'));
  }, []);
  useEffect(loadCenters, [loadCenters]);

  const load = useCallback(async (wcs: string[], scroll = false, keepError = false) => {
    if (!wcs.length) {
      setBoard(EMPTY);
      setEvents([]);
      return;
    }
    const qs = wcs.map((w) => `wc=${encodeURIComponent(w)}`).join('&');
    const r = await fetch(`/api/focus?${qs}`);
    if (!r.ok) {
      setError(`Could not load work centers (${r.status})`);
      return;
    }
    const j = await r.json();
    if (!keepError) setError('');
    const rows: (FocusEvent & Record<string, any>)[] = j.events.rows;
    const laneOf = new Map<string, string>(j.assignments.rows.map((a: any) => [String(a.event), String(a.resource)]));
    setBoard({
      lanes: j.resources.rows,
      calendar: j.calendar ?? null,
      cards: rows.map((e) => ({
        id: String(e.id),
        laneId: laneOf.get(String(e.id)) || '',
        start: new Date(e.startDate).getTime(),
        end: new Date(e.endDate).getTime(),
        raw: e,
      })),
    });
    setEvents(rows);
    setPending(j.pending || 0);
    const first = rows.map((e) => e.startDate).sort()[0];
    if (scroll && first) {
      const at = new Date(first).getTime();
      if (fitted.current) ref.current?.scrollTo(at);
      else {
        // first open: zoom so a typical job on these work centers is readable
        const spans = rows.map((e) => new Date(e.endDate).getTime() - new Date(e.startDate).getTime()).sort((a, b) => a - b);
        ref.current?.fit(at, spans[Math.floor(spans.length / 2)]);
        fitted.current = true;
      }
    }
  }, []);

  // keepError: a refused pin explains itself; don't let the refresh wipe the message
  const reload = useCallback(
    (keepError?: unknown) => {
      load(selectedRef.current, false, keepError === true);
      loadCenters();
    },
    [load, loadCenters]
  );

  // re-solve the whole plant around every locked pin (all work centers)
  const planAround = useCallback(async () => {
    setPlanning(true);
    setError('');
    try {
      const r = await fetch('/api/schedule/run?source=auto', { method: 'POST' });
      if (!r.ok) throw new Error(`Plan failed (${r.status})`);
      const j = await r.json();
      setSummary({
        lateBefore,
        lateAfter: j.kpis?.orders_late ?? 0,
        status: j.status,
        seconds: j.solve_seconds,
        pins: j.kpis?.pins ?? null,
      });
      reload();
      onPlanned();
    } catch (e: any) {
      setError(String(e.message || e));
    } finally {
      setPlanning(false);
    }
  }, [lateBefore, reload, onPlanned]);

  useEffect(() => {
    load(selected, true);
  }, [selected, load]);

  useEffect(() => {
    if (!selected.includes(active)) setActive(selected[0] || '');
  }, [selected, active]);

  const pinOps = useCallback(
    async (pins: { op_id: string; lane: number; start: string; mode?: string }[]) => {
      const r = await fetch('/api/focus/pins', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', ...userHeaders() },
        body: JSON.stringify({ pins }),
      });
      const refused = !r.ok;
      if (refused) {
        // the server says why (e.g. the mold does not fit that machine)
        const body = await r.json().catch(() => null);
        setError(typeof body?.detail === 'string' ? body.detail : `Pin failed (${r.status})`);
      }
      reload(refused);
    },
    [reload]
  );

  const onMove = useCallback(
    (card: PlanCard, lane: PlanLane, start: Date) =>
      pinOps([{ op_id: card.id, lane: lane.lane, start: localIso(start), mode: card.raw.pinMode || 'time' }]),
    [pinOps]
  );

  const menuFor = useCallback(
    (card: PlanCard): PlanMenuItem[] => {
      const here = (mode: string) => ({
        op_id: card.id,
        lane: board.lanes.find((l) => l.id === card.laneId)?.lane ?? 0,
        start: localIso(new Date(card.start)),
        mode,
      });
      const items: PlanMenuItem[] = [
        { label: '📌 Pin here (keep start time)', onClick: () => pinOps([here('time')]) },
        { label: '🔗 Pin sequence only (times may slide)', onClick: () => pinOps([here('order')]) },
      ];
      if (card.raw.pinned || card.raw.suggested) {
        items.push({
          label: 'Remove pin',
          onClick: async () => {
            await fetch(`/api/focus/pins?op=${encodeURIComponent(card.id)}`, { method: 'DELETE' });
            reload();
          },
        });
      }
      items.push({
        label: 'Find on main board',
        onClick: () => {
          onLocateOrder(card.raw.orderId || String(card.raw.name));
          onClose();
        },
      });
      return items;
    },
    [board.lanes, pinOps, reload, onLocateOrder, onClose]
  );

  const onOpen = useCallback(
    (card: PlanCard) => {
      onLocateOrder(card.raw.orderId || String(card.raw.name));
      onClose();
    },
    [onLocateOrder, onClose]
  );

  const add = (id: string) => {
    if (id && !selected.includes(id)) {
      setSelected([...selected, id]);
      setActive(id);
    }
    setPick('');
  };
  const remove = (id: string) => setSelected(selected.filter((w) => w !== id));
  const nameOf = (id: string) => centers.find((c) => c.id === id)?.name || id;
  const pinnedCount = events.filter((e) => e.pinned).length;
  const lateCount = events.filter((e) => e.late).length;
  const activeEvents = useMemo(() => events.filter((e) => e.workCenter === active), [events, active]);

  return (
    <div className="sc3d-overlay focus-overlay">
      <div className="sc3d-header">
        <b>Work center focus</b>
        {selected.map((id) => (
          <span
            key={id}
            className={id === active ? 'focus-pill active' : 'focus-pill'}
            title="Click to plan this work center in the side panel"
            onClick={() => setActive(id)}
          >
            {nameOf(id)}
            <button
              title="Remove from view"
              onClick={(e) => {
                e.stopPropagation();
                remove(id);
              }}
            >
              ✕
            </button>
          </span>
        ))}
        <select className="sc3d-filter" value={pick} onChange={(e) => add(e.target.value)}>
          <option value="">+ Add work center…</option>
          {centers
            .filter((c) => !selected.includes(c.id))
            .map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} · {c.hours}h · {c.ops} ops{c.late_ops ? ` · ${c.late_ops} late` : ''}
                {c.pinned ? ` · ${c.pinned} pinned` : ''}
              </option>
            ))}
        </select>
        <span className="sc3d-counts">
          {events.length} operations · <span style={{ color: '#ff8fa3' }}>{lateCount} late</span>
          {pinnedCount ? ` · 📌 ${pinnedCount} pinned` : ''}
        </span>
        <span className="sc3d-hint">Drag cards between lanes · right-click to pin · 📌 time · 🔗 sequence · 📍 suggestion</span>
        <span style={{ flex: 1 }} />
        <button
          className={pending ? 'solve-cta' : ''}
          disabled={planning}
          onClick={planAround}
          title="Re-plan the whole plant around every pinned operation (all work centers). Takes about a minute."
        >
          {planning ? 'Planning…' : pending ? `▶ Plan around pins (${pending} new)` : 'Plan around pins'}
        </button>
        <button onClick={() => ref.current?.zoomIn()}>Zoom in</button>
        <button onClick={() => ref.current?.zoomOut()}>Zoom out</button>
        <button onClick={() => setPanelOpen((v) => !v)}>{panelOpen ? 'Hide planner' : 'Planner'}</button>
        <button onClick={onClose}>Close</button>
      </div>
      {error && <div className="focus-error">{error}</div>}
      {summary && (
        <div className="plan-summary">
          <b>Plant re-planned</b>
          <span>
            Late orders{' '}
            {summary.lateBefore !== undefined && (
              <>
                {summary.lateBefore} →{' '}
              </>
            )}
            <b className={summary.lateBefore !== undefined && summary.lateAfter > summary.lateBefore ? 'bad' : 'good'}>
              {summary.lateAfter}
            </b>
          </span>
          {summary.pins && (
            <span>
              Pins honored <b className={summary.pins.conflicts.length ? 'bad' : 'good'}>{summary.pins.honored}</b> /{' '}
              {summary.pins.total}
            </span>
          )}
          <span className="fc-muted">
            {summary.status === 'HEURISTIC' ? 'quick plan (solver ran out of time)' : summary.status.toLowerCase()} ·{' '}
            {Math.round(summary.seconds)}s
          </span>
          {summary.pins && summary.pins.conflicts.length > 0 && (
            <ul className="plan-conflicts">
              {summary.pins.conflicts.slice(0, 8).map((c) => (
                <li key={c.op_id + c.mode}>
                  <a onClick={() => onLocateOrder(c.order_id)}>{c.order_id}</a>
                  {c.shift_hours ? ` moved ${c.shift_hours > 0 ? '+' : ''}${c.shift_hours}h` : ''} — {c.reason}
                </li>
              ))}
              {summary.pins.conflicts.length > 8 && <li>… and {summary.pins.conflicts.length - 8} more (⚠ on cards)</li>}
            </ul>
          )}
          <button onClick={() => setSummary(null)}>✕</button>
        </div>
      )}
      {!selected.length && !error && <div className="focus-empty">Pick one or more work centers to plan around.</div>}
      <div className="focus-body" style={{ display: selected.length ? 'flex' : 'none' }}>
        <div className="focus-board">
          <PlanBoard
            ref={ref}
            lanes={board.lanes}
            cards={board.cards}
            calendar={board.calendar}
            cardClass={cardClass}
            renderCard={renderCard}
            menuFor={menuFor}
            onMove={onMove}
            onOpen={onOpen}
          />
        </div>
        {panelOpen && active && <AlignPanel wc={active} wcName={nameOf(active)} events={activeEvents} onChanged={reload} />}
      </div>
    </div>
  );
}
