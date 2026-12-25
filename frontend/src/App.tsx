import { useCallback, useEffect, useRef, useState } from 'react';
import InsightsPanel from './InsightsPanel';
import SupplyLane from './SupplyLane';
import PlantFlow from './flow/PlantFlow';
import AiPanel from './AiPanel';
import ChangesPanel from './ChangesPanel';
import PlannerPanel from './PlannerPanel';
import FocusView from './FocusView';
import Splash from './Splash';
import TaktBoard, { type ManualMove, type TaktBoardHandle } from './board/TaktBoard';
import type { BoardFilter } from './board/model';

// ?viewer=1 → read-only auto-refreshing board for shop-floor displays
const isViewer = new URLSearchParams(window.location.search).has('viewer');

type Kpis = {
  orders_total?: number;
  orders_late?: number;
  total_tardiness_hours?: number;
  makespan_end?: string;
  mode?: string; // 'nav' = BC's own plan (infinite capacity), absent = solved
};

export default function App() {
  const boardRef = useRef<TaktBoardHandle>(null);
  const [boardSpec, setBoardSpec] = useState<BoardFilter | null>(null);
  const [kpis, setKpis] = useState<Kpis>({});
  const [lateOnly, setLateOnly] = useState(false);
  const [allLinks, setAllLinks] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [search, setSearch] = useState('');
  const [graphOrder, setGraphOrder] = useState<string | null>(null);
  const [flowOpen, setFlowOpen] = useState(false);
  const [focusWcs, setFocusWcs] = useState<string[] | null>(null);
  const [histoOpen, setHistoOpen] = useState(true); // load heat on by default
  const drillOrder = useCallback((id: string) => setGraphOrder(id), []);
  const [strategy, setStrategy] = useState('due');
  const [aiOpen, setAiOpen] = useState(false);
  const [changesOpen, setChangesOpen] = useState(false);
  const [plannerOpen, setPlannerOpen] = useState(false);
  const [pendingCount, setPendingCount] = useState(0);
  const [rangeStart, setRangeStart] = useState('');
  const [rangeEnd, setRangeEnd] = useState('');
  const [boardFilter, setBoardFilter] = useState('');
  const [wcDims, setWcDims] = useState<Record<string, string[]>>({}); // dimension code -> values on the board
  const [dimGroup, setDimGroup] = useState('');
  const [dimFilter, setDimFilter] = useState(''); // "CODE::VALUE"

  // Hide everything except orders matching the term (order / item / customer / SO);
  // the board drops work-center rows left with nothing to show.
  const applyBoardFilter = useCallback((term: string) => {
    const t = term.trim().toUpperCase();
    setBoardFilter(t);
    setBoardSpec(t ? { kind: 'text', term: t } : null);
  }, []);

  // Filter the board to an explicit set of orders (insight chips: late causes, gated, at-risk)
  const applyOrderSetFilter = useCallback((ids: string[], label: string) => {
    if (!ids.length) return;
    setBoardFilter(label.toUpperCase());
    setBoardSpec({ kind: 'orders', ids });
  }, []);

  // Collapse the board to a single work center (top-bottleneck chip)
  const applyWorkCenterFilter = useCallback((wc: string) => {
    if (!wc) return;
    const t = wc.toUpperCase();
    setBoardFilter(`WC: ${t}`);
    setBoardSpec({ kind: 'wc', term: t });
  }, []);

  const locateOrder = useCallback((orderId: string) => {
    boardRef.current?.locate(orderId);
  }, []);

  const reloadBoard = useCallback(async () => {
    await boardRef.current?.reload();
  }, []);

  const loadKpis = useCallback(async () => {
    try {
      let r = await fetch('/api/schedule/latest');
      if (r.status === 404) {
        // fresh server — open on BC's own plan so the first Solve shows the contrast
        await fetch('/api/schedule/nav?source=auto', { method: 'POST' });
        r = await fetch('/api/schedule/latest');
        try {
          await reloadBoard();
          setRefreshKey((k) => k + 1);
        } catch {
          /* board not mounted yet */
        }
      }
      if (r.ok) {
        const j = await r.json();
        setKpis(j.kpis ?? {});
        // keep the dropdown in sync with the plan actually on the board
        if (j.kpis?.strategy) setStrategy(j.kpis.strategy);
      }
    } catch {
      /* backend not up yet */
    }
  }, [reloadBoard]);

  const loadChanges = useCallback(async () => {
    try {
      const r = await fetch('/api/changes');
      if (r.ok) setPendingCount((await r.json()).count ?? 0);
    } catch {
      /* backend not up yet */
    }
  }, []);

  // a bar dragged on the board is staged as a pending change for review
  const stageBoardMove = useCallback(
    async (m: ManualMove) => {
      const fmt = (d: Date) =>
        d.toLocaleString(undefined, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
      try {
        await fetch('/api/changes/manual', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            order_id: m.orderId,
            operation_id: m.operationId,
            description: `Moved ${m.orderId} — ${m.operation}`,
            old: fmt(m.oldStart),
            new: fmt(m.newStart),
          }),
        });
        loadChanges();
      } catch {
        /* backend not up */
      }
    },
    [loadChanges]
  );

  useEffect(() => {
    loadKpis();
    loadChanges();
  }, [loadKpis, loadChanges]);

  const toggleLinks = () => setAllLinks((v) => !v);

  // Focus the visible time axis on a user-chosen window
  const focusRange = () => {
    if (!rangeStart || !rangeEnd) return;
    const start = new Date(`${rangeStart}T00:00:00`);
    const end = new Date(`${rangeEnd}T23:59:59`);
    if (isNaN(start.getTime()) || isNaN(end.getTime()) || end <= start) return;
    boardRef.current?.zoomToSpan(start, end);
  };

  const goToday = () => {
    boardRef.current?.goToday();
  };

  const toggleLate = () => {
    setLateOnly((v) => !v);
  };

  const runSchedule = async () => {
    setBusy(true);
    try {
      await fetch(`/api/schedule/run?source=auto&strategy=${strategy}`, { method: 'POST' });
      await loadKpis();
      await reloadBoard();
      await loadChanges();
      setRefreshKey((k) => k + 1);
    } finally {
      setBusy(false);
    }
  };

  // the 'before' picture: BC's own dates, infinite capacity, no solver
  const showNavPlan = async () => {
    setBusy(true);
    try {
      await fetch('/api/schedule/nav?source=auto', { method: 'POST' });
      await loadKpis();
      await reloadBoard();
      await loadChanges();
      setRefreshKey((k) => k + 1);
    } finally {
      setBusy(false);
    }
  };

  // refresh board + KPIs + insights after an AI scenario is applied
  const reloadSchedule = async () => {
    await loadKpis();
    await reloadBoard();
    await loadChanges();
    setRefreshKey((k) => k + 1);
  };

  // viewer mode: silently refresh the board and KPIs every minute
  useEffect(() => {
    if (!isViewer) return;
    const t = setInterval(async () => {
      try {
        await loadKpis();
        await reloadBoard();
        setRefreshKey((k) => k + 1);
      } catch {
        /* transient */
      }
    }, 60000);
    return () => clearInterval(t);
  }, [loadKpis, reloadBoard]);

  return (
    <>
      <Splash />
      <div className="topbar">
        <img className="logo" src="/takt.svg" alt="Takt logo" />
        <h1>Takt</h1>
        {kpis.mode !== 'nav' && <span className="sub">Takt · finite-capacity schedule · Business Central</span>}
        <span className="kpi">
          Orders <b>{kpis.orders_total ?? '—'}</b>
        </span>
        <span className="kpi bad">
          Late <b>{kpis.orders_late ?? '—'}</b>
        </span>
        <span className="kpi">
          Complete by <b>{kpis.makespan_end?.slice(0, 10) ?? '—'}</b>
        </span>
        {kpis.mode === 'nav' && (
          <span className="kpi nav-mode" title="Showing BC's own plan — infinite capacity, no finite-capacity check. Click Solve to see reality.">
            BC plan <b>infinite capacity</b>
          </span>
        )}
        {isViewer && (
          <span className="kpi live" title="View-only display · refreshes automatically every minute">
            LIVE <b>auto-refresh</b>
          </span>
        )}
        <span className="spacer" />
        {!isViewer && (
          <>
            <input
              className="search"
              placeholder="Find order / item / customer / SO… (Enter)"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && locateOrder(search)}
            />
            <button
              className={boardFilter ? 'changes-btn has-changes' : ''}
              title={boardFilter ? `Clear board filter (${boardFilter})` : 'Hide everything not matching the search text'}
              onClick={() => applyBoardFilter(boardFilter ? '' : search)}
              disabled={!boardFilter && !search.trim()}
            >
              {boardFilter ? `✕ ${boardFilter}` : 'Filter'}
            </button>
          </>
        )}
        {!isViewer && (
          <>
            <select
              className="strategy"
              title="Planning strategy — how the solver prioritizes orders"
              value={strategy}
              onChange={(e) => setStrategy(e.target.value)}
            >
              <option value="due">Balanced (due dates)</option>
              <option value="tier">Customer tier first</option>
              <option value="revenue">Highest revenue first</option>
              <option value="oldest">Oldest orders first</option>
              <option value="ready">Ready-to-run first</option>
            </select>
            <button
              onClick={showNavPlan}
              disabled={busy || kpis.mode === 'nav'}
              title="Show BC's own dates (infinite capacity) — the 'before' picture"
            >
              BC plan
            </button>
            <button
              className={kpis.mode === 'nav' ? 'solve-cta' : ''}
              onClick={runSchedule}
              disabled={busy}
              title={
                kpis.mode === 'nav'
                  ? 'Run the finite-capacity solver — see what the plant can really do'
                  : 'Read Business Central again and re-solve the plant'
              }
            >
              {busy ? 'Solving…' : kpis.mode === 'nav' ? '▶ Solve' : 'Re-run schedule'}
            </button>
            <button
              className={pendingCount > 0 ? 'changes-btn has-changes' : 'changes-btn'}
              title="Review staged changes before they are written"
              onClick={() => setChangesOpen(true)}
            >
              Changes{pendingCount > 0 ? ` (${pendingCount})` : ''}
            </button>
            <button onClick={() => setFlowOpen(true)} title="Plant flow — problem materials, work centers and customers on one page, with the risks called out">
              Plant flow
            </button>
            <button onClick={() => setFocusWcs([])} title="Plan around work centers — machine lanes with order cards (or click a work center name)">
              Work centers
            </button>
            <button
              onClick={() => setPlannerOpen(true)}
              title="Takt Planner — AI-assisted supply proposals from your BC planning parameters"
            >
              Planner
            </button>
            <button
              onClick={() => { window.location.href = '/warehouse'; }}
              title="Takt Warehouse — waves, replenishment, slotting, dock and directed work on Business Central advanced warehousing"
            >
              Warehouse
            </button>
            <button onClick={() => setAiOpen((v) => !v)}>{aiOpen ? 'Hide AI' : 'Ask AI'}</button>
          </>
        )}
      </div>
      <div className="wc-dim-bar">
        {!isViewer && Object.keys(wcDims).length > 0 && (
          <>
            <span>Work centers</span>
            <select
              className="strategy"
              title="Group work-center rows by a BC dimension or work center group"
              value={dimGroup}
              onChange={(e) => setDimGroup(e.target.value)}
            >
              <option value="">Group by: none</option>
              {Object.keys(wcDims).map((c) => (
                <option key={c} value={c}>
                  Group by: {c}
                </option>
              ))}
            </select>
            <select
              className="strategy"
              title="Show only work centers with this dimension or group value"
              value={dimFilter}
              onChange={(e) => setDimFilter(e.target.value)}
            >
              <option value="">Show: all</option>
              {Object.entries(wcDims).map(([c, values]) => (
                <optgroup key={c} label={c}>
                  {values.map((v) => (
                    <option key={v} value={`${c}::${v}`}>
                      {c}: {v}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
            <span className="sep" />
          </>
        )}
        <button className={lateOnly ? 'on' : ''} onClick={toggleLate} title="Show only operations of late orders">
          Late only
        </button>
        {!isViewer && (
          <button className={allLinks ? 'on' : ''} onClick={toggleLinks} title="Draw every link between operations, not just the selected order's">
            All links
          </button>
        )}
        <button
          className={histoOpen ? 'on' : ''}
          onClick={() => setHistoOpen((v) => !v)}
          title="Load heat — shade each work center by scheduled hours against its capacity"
        >
          Load
        </button>
        <span className="sep" />
        <button onClick={goToday} title="Scroll the board to today">
          Today
        </button>
        <button
          title="Zoom out"
          onClick={() => boardRef.current?.zoomOut()}
        >
          −
        </button>
        <button
          title="Zoom in"
          onClick={() => boardRef.current?.zoomIn()}
        >
          +
        </button>
        {!isViewer && (
          <>
            <input
              className="date-input"
              type="date"
              title="Focus window start"
              value={rangeStart}
              onChange={(e) => setRangeStart(e.target.value)}
            />
            <span className="date-sep">–</span>
            <input
              className="date-input"
              type="date"
              title="Focus window end"
              value={rangeEnd}
              onChange={(e) => setRangeEnd(e.target.value)}
            />
            <button onClick={focusRange} disabled={!rangeStart || !rangeEnd} title="Zoom the board to the chosen window">
              Focus
            </button>
          </>
        )}
      </div>
      <div className={lateOnly ? 'scheduler-holder late-only' : 'scheduler-holder'}>
        <TaktBoard
          ref={boardRef}
          readOnly={isViewer}
          lateOnly={lateOnly}
          allLinks={allLinks}
          showLoad={histoOpen}
          groupBy={dimGroup}
          dimFilter={dimFilter}
          filter={boardSpec}
          onDims={setWcDims}
          onOpenSupply={drillOrder}
          onOpenWorkCenter={(wc) => setFocusWcs([wc])}
          onFilterOrder={(id) => applyOrderSetFilter([id], id)}
          onManualMove={stageBoardMove}
        />
      </div>
      {!isViewer && (
        <InsightsPanel
          refreshKey={refreshKey}
          onLocateOrder={locateOrder}
          onFilterBoard={applyBoardFilter}
          onFilterOrders={applyOrderSetFilter}
          onFilterWorkCenter={applyWorkCenterFilter}
        />
      )}
      {flowOpen && (
        <PlantFlow
          onClose={() => setFlowOpen(false)}
          onDrill={drillOrder}
          onFilterWorkCenter={applyWorkCenterFilter}
          onPlanWorkCenter={(wc) => setFocusWcs([wc])}
          onFilterOrders={applyOrderSetFilter}
          onFilterDimension={(code, value) => setDimFilter(`${code}::${value}`)}
        />
      )}
      {graphOrder && <SupplyLane orderId={graphOrder} onClose={() => setGraphOrder(null)} onDrill={drillOrder} />}
      {aiOpen && <AiPanel onClose={() => setAiOpen(false)} onScheduleChanged={reloadSchedule} />}
      {changesOpen && <ChangesPanel onClose={() => setChangesOpen(false)} onSaved={loadChanges} />}
      {plannerOpen && <PlannerPanel onClose={() => setPlannerOpen(false)} />}
      {focusWcs && (
        <FocusView
          initial={focusWcs}
          onClose={() => setFocusWcs(null)}
          onLocateOrder={locateOrder}
          lateBefore={kpis.orders_late}
          onPlanned={reloadSchedule}
        />
      )}
    </>
  );
}
