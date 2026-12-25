import { useCallback, useEffect, useState } from 'react';
import type { Json } from './api';
import { dayLabel, hhmm, money, num, post, useData } from './api';
import Timeline from './Timeline';
import { Loading, Pill, Section, Tile } from './ui';
import type { Tone, ViewProps } from './ui';
import { CountsView, CrossDockView, OrdersView, ProductionView, ReplenishmentView, SlottingView, WavesView } from './views';
import { DockView, LaborView, MapView, SetupView, TasksView } from './views2';
import { ShipmentsView } from './views3';
import { PlatesView } from './views4';
import { DevicesView } from './DevicesView';

type Tab = { id: string; label: string; group: string; badge?: (o: Json) => number; tone?: (o: Json) => Tone };

const TABS: Tab[] = [
  { id: 'overview', label: 'Overview', group: 'Today' },
  { id: 'shipments', label: 'Shipments', group: 'Today', badge: (o) => o.shipments?.orders ?? 0, tone: () => 'info' },
  { id: 'orders', label: 'Orders', group: 'Today', badge: (o) => o.orders.blocked + o.orders.partial, tone: () => 'bad' },
  { id: 'waves', label: 'Waves', group: 'Today', badge: (o) => o.waves.late + o.waves.at_risk, tone: (o) => (o.waves.late ? 'bad' : 'warn') },
  { id: 'replenishment', label: 'Replenishment', group: 'Today', badge: (o) => o.replenishment.urgent, tone: () => 'bad' },
  { id: 'production', label: 'Production', group: 'Today', badge: (o) => o.staging.short, tone: () => 'bad' },
  { id: 'tasks', label: 'Tasks', group: 'Today', badge: (o) => o.tasks.open, tone: () => 'info' },
  { id: 'dock', label: 'Dock', group: 'Flow' },
  { id: 'crossdock', label: 'Cross-dock', group: 'Flow', badge: (o) => o.crossdock.opportunities, tone: () => 'info' },
  { id: 'plates', label: 'Plates', group: 'Flow', badge: (o) => o.plates?.drift ?? 0, tone: () => 'bad' },
  { id: 'labor', label: 'Labour', group: 'Flow' },
  { id: 'map', label: 'Map', group: 'Improve' },
  { id: 'slotting', label: 'Slotting', group: 'Improve' },
  { id: 'counts', label: 'Counts', group: 'Improve' },
  { id: 'setup', label: 'Setup', group: 'Improve', badge: (o) => o.health.high, tone: () => 'warn' },
  { id: 'devices', label: 'Scanners & PINs', group: 'Access' },
];

const SEV: Record<string, Tone> = { high: 'bad', medium: 'warn', low: 'info' };

function Overview(p: ViewProps & { overview: Json }) {
  const board = useData('/board', p.version);
  const o = p.overview;
  const due = o.orders.due || 1;
  return (
    <>
      <div className="w-tiles">
        <Tile label="Orders due today" value={o.orders.due}
          sub={<span className="w-meter"><i className="ok" style={{ flex: o.orders.ready + o.orders.released }} /><i className="warn" style={{ flex: o.orders.partial }} /><i className="bad" style={{ flex: o.orders.blocked }} /></span>}
          onClick={() => p.go('orders')} />
        <Tile label="Ready or released" value={o.orders.ready + o.orders.released} tone="ok"
          sub={`${Math.round((100 * (o.orders.ready + o.orders.released)) / due)}% of today's orders`} onClick={() => p.go('waves')} />
        <Tile label="Cannot ship in full" value={o.orders.partial + o.orders.blocked} tone={o.orders.partial + o.orders.blocked ? 'bad' : 'ok'}
          sub={`${money(o.orders.at_risk_value)} at risk`} onClick={() => p.go('orders')} />
        <Tile label="Line fill" value={`${num(o.lines.fill_pct)}%`} tone={o.lines.fill_pct >= 95 ? 'ok' : o.lines.fill_pct >= 85 ? 'warn' : 'bad'}
          sub={`${num(o.lines.today)} lines from pickable stock`} />
        <Tile label="Receiving dock" value={o.dock.lines} tone={o.dock.oldest_days >= 2 ? 'bad' : o.dock.lines ? 'warn' : 'ok'}
          sub={o.dock.lines ? `lines waiting, oldest ${o.dock.oldest_days} d` : 'clear'} onClick={() => p.go('tasks')} />
        <Tile label="Setup health" value={<span className={`score ${o.health.score >= 80 ? 'ok' : o.health.score >= 60 ? 'warn' : 'bad'}`}>{o.health.score}</span>}
          sub={`${o.health.high} high · ${o.health.medium} medium`} onClick={() => p.go('setup')} />
      </div>
      <div className="w-cols wide-left">
        <Section title="The day on one clock" hint="Dock doors, pick waves and production staging against the same timeline. Bars are when the work will run; ticks are cut-offs.">
          {board.data ? <Timeline data={board.data} onOpen={p.go} /> : <Loading error={board.error} />}
        </Section>
        <Section title="Needs attention" hint="Most urgent first. Click to open.">
          {o.alerts.length === 0 ? <div className="w-empty">Nothing needs attention.</div> : (
            <div className="al">
              {o.alerts.map((a: Json, i: number) => (
                <button key={i} className={`al-row t-${SEV[a.severity]}`} onClick={() => p.go(a.tab)}>
                  <i />
                  <span>{a.text}</span>
                  <em>›</em>
                </button>
              ))}
            </div>
          )}
        </Section>
      </div>
    </>
  );
}

function AiDrawer({ onClose }: { onClose: () => void }) {
  const [log, setLog] = useState<{ who: 'you' | 'takt'; text: string }[]>([]);
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState<boolean | null>(null);
  const ask = useCallback(async (question: string) => {
    setBusy(true);
    if (question) setLog((l) => [...l, { who: 'you', text: question }]);
    try {
      const r = await post('/ai/ask', { question });
      setLive(r.ai);
      setLog((l) => [...l, { who: 'takt', text: r.answer }]);
    } catch (e) {
      setLog((l) => [...l, { who: 'takt', text: e instanceof Error ? e.message : String(e) }]);
    }
    setBusy(false);
  }, []);
  useEffect(() => {
    void ask('');
  }, [ask]);
  return (
    <aside className="ai">
      <header>
        <b>Shift briefing</b>
        {live === false && <Pill tone="mute">built-in summary · Azure AI not configured</Pill>}
        <button onClick={onClose}>✕</button>
      </header>
      <div className="ai-body">
        {log.map((m, i) => <div key={i} className={`ai-msg ${m.who}`}>{m.text}</div>)}
        {busy && <div className="ai-msg takt dim">Thinking…</div>}
      </div>
      {live !== false && (
        <div className="ai-chips">
          {['What will not ship today, and why?', 'What should I release first?', 'Where am I short of people this week?'].map((s) => (
            <button key={s} disabled={busy} onClick={() => void ask(s)}>{s}</button>
          ))}
        </div>
      )}
      <form className="ai-input" onSubmit={(e) => { e.preventDefault(); if (q.trim() && !busy) { void ask(q.trim()); setQ(''); } }}>
        <input placeholder={live === false ? 'Questions need Azure AI Foundry' : 'Ask about today…'} value={q} disabled={live === false}
          onChange={(e) => setQ(e.target.value)} />
        <button className="w-btn primary" disabled={busy || live === false || !q.trim()}>Ask</button>
      </form>
    </aside>
  );
}

export default function WarehouseApp() {
  const initial = window.location.hash.replace('#', '');
  const [tab, setTab] = useState(TABS.some((t) => t.id === initial) ? initial : 'overview');
  const [version, setVersion] = useState(0);
  const [toast, setToast] = useState<{ text: string; tone: 'ok' | 'bad' } | null>(null);
  const [busy, setBusy] = useState(false);
  const [ai, setAi] = useState(false);
  const status = useData('/status', version);
  const me = useData('/api/auth/me', 0);
  const overview = useData('/overview', version);

  const bump = useCallback(() => setVersion((v) => v + 1), []);
  const notify = useCallback((text: string, tone: 'ok' | 'bad' = 'ok') => setToast({ text, tone }), []);
  const go = useCallback((id: string) => {
    setTab(id);
    window.location.hash = id;
    window.scrollTo({ top: 0 });
  }, []);
  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), toast.tone === 'bad' ? 15000 : 3500);
    return () => window.clearTimeout(t);
  }, [toast]);
  // other people's confirmations show up without a manual refresh
  useEffect(() => {
    const t = window.setInterval(bump, 60_000);
    return () => window.clearInterval(t);
  }, [bump]);

  const reload = async (source: string, reset = false) => {
    setBusy(true);
    try {
      await post(`/load?source=${source}${reset ? '&reset=true' : ''}`);
      notify(reset ? 'Demo warehouse reset' : 'Warehouse reloaded');
      bump();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), 'bad');
    }
    setBusy(false);
  };

  const st = status.data;
  const ov = overview.data;
  const props: ViewProps = {
    version, bump, notify, go,
    today: st?.as_of?.slice(0, 10) ?? '',
    isBc: st?.source === 'bc',
    sandbox: !!st?.sandbox,
    standalone: !!st?.standalone,
  };
  let group = '';

  return (
    <div className="wh">
      <header className="wh-top">
        <a className="wh-brand" href="/warehouse"><img src="/takt.svg" alt="" /><b>Takt</b><span>Warehouse</span></a>
        {st && (
          <div className="wh-site">
            <b>{st.location}</b>
            <Pill tone={st.source === 'bc' ? 'ok' : 'warn'}>{st.source === 'bc' ? 'Business Central · live' : 'Demo warehouse'}</Pill>
            <span>{dayLabel(st.as_of)} · {hhmm(st.as_of)}</span>
          </div>
        )}
        <span className="grow" />
        {st?.source === 'demo' && (
          <button className="w-btn ghost" disabled={busy} onClick={() => void reload('demo', true)} title="Rebuild the demo warehouse and clear all waves and tasks">Reset demo</button>
        )}
        {st?.bc_configured && st.source !== 'bc' && (
          <button className="w-btn" disabled={busy} onClick={() => void reload('bc')}>Load Business Central</button>
        )}
        <button className="w-btn" disabled={busy} onClick={() => void reload(st?.source ?? 'auto')}>{busy ? 'Loading…' : 'Reload'}</button>
        <a className="w-btn" href="/warehouse/tasks" target="_blank" rel="noreferrer">Handheld ↗</a>
        {st && !st.standalone && <a className="w-btn" href="/">Scheduler</a>}
        <button className={`w-btn ${ai ? 'on' : 'primary'}`} onClick={() => setAi((v) => !v)}>Briefing</button>
        {me.data?.kind === 'user' && (
          <div className="wh-user" title={`Roles: ${me.data.roles.join(', ') || 'none'}`}>
            <b>{me.data.name}</b>
            <span>{me.data.roles.join(' · ')}</span>
            <a href="/auth/logout">Sign out</a>
          </div>
        )}
      </header>
      <div className="wh-body">
        <nav className="wh-nav">
          {TABS.map((t) => {
            const head = t.group !== group ? t.group : '';
            group = t.group;
            const n = ov && t.badge ? t.badge(ov) : 0;
            return (
              <div key={t.id}>
                {head && <div className="wh-nav-group">{head}</div>}
                <button className={tab === t.id ? 'on' : ''} onClick={() => go(t.id)}>
                  {t.label}
                  {n > 0 && <i className={`t-${t.tone ? t.tone(ov) : 'mute'}`}>{n}</i>}
                </button>
              </div>
            );
          })}
        </nav>
        <main className="wh-main">
          {status.error && !st && <div className="w-error">Cannot reach the Takt API: {status.error}</div>}
          {st?.notice && <div className="w-notice">{st.notice}</div>}
          {tab === 'overview' && (ov ? <Overview {...props} overview={ov} /> : <Loading error={overview.error} />)}
          {tab === 'shipments' && <ShipmentsView {...props} />}
          {tab === 'orders' && <OrdersView {...props} />}
          {tab === 'waves' && <WavesView {...props} />}
          {tab === 'replenishment' && <ReplenishmentView {...props} />}
          {tab === 'production' && <ProductionView {...props} />}
          {tab === 'tasks' && <TasksView {...props} />}
          {tab === 'dock' && <DockView {...props} />}
          {tab === 'crossdock' && <CrossDockView {...props} />}
          {tab === 'plates' && <PlatesView {...props} />}
          {tab === 'labor' && <LaborView {...props} />}
          {tab === 'map' && <MapView {...props} />}
          {tab === 'slotting' && <SlottingView {...props} />}
          {tab === 'counts' && <CountsView {...props} />}
          {tab === 'setup' && <SetupView {...props} />}
          {tab === 'devices' && <DevicesView {...props} />}
        </main>
        {ai && <AiDrawer onClose={() => setAi(false)} />}
      </div>
      {toast && <div className={`w-toast t-${toast.tone}`} onClick={() => setToast(null)}>{toast.text}</div>}
    </div>
  );
}
