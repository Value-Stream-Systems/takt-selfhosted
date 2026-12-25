import { Fragment, useMemo, useState } from 'react';
import type { Json } from './api';
import { dayLabel, duration, hhmm, money, num, plural, post, useData } from './api';
import WarehouseMap from './WarehouseMap';
import { Bar, Empty, Loading, Pill, Preview, Section, Tile, runner } from './ui';
import type { Tone, ViewProps } from './ui';

const STATUS_TONE: Record<string, Tone> = { ready: 'ok', partial: 'warn', blocked: 'bad', released: 'info' };
const STATUS_LABEL: Record<string, string> = {
  ready: 'Ready', partial: 'Partial', blocked: 'Blocked', released: 'Released',
};

// ---- Orders: why can't this ship ------------------------------------------------------

export function OrdersView(p: ViewProps) {
  const { data, error } = useData('/orders', p.version);
  const [filter, setFilter] = useState('attention');
  const [text, setText] = useState('');
  const [open, setOpen] = useState<string | null>(null);
  const rows = useMemo(() => {
    const t = text.trim().toUpperCase();
    return ((data?.orders ?? []) as Json[]).filter((r) => {
      if (filter === 'attention' && !(r.status === 'blocked' || r.status === 'partial')) return false;
      if (filter !== 'attention' && filter !== 'all' && r.status !== filter) return false;
      if (!t) return true;
      return [r.document_no, r.customer, r.carrier, ...r.detail.map((d: Json) => d.item_no)]
        .some((v: string) => (v ?? '').toUpperCase().includes(t));
    });
  }, [data, filter, text]);
  if (!data) return <Loading error={error} />;
  const c = data.counts;
  return (
    <Section
      title="Orders"
      hint="Every order against stock that can actually be picked — and for the ones that can't ship, the reason and the fix."
      actions={
        <input className="w-input" placeholder="Order, customer, item…" value={text} onChange={(e) => setText(e.target.value)} />
      }
    >
      <div className="w-chips">
        {[
          ['attention', `Needs attention ${c.blocked + c.partial}`],
          ['blocked', `Blocked ${c.blocked}`],
          ['partial', `Partial ${c.partial}`],
          ['ready', `Ready ${c.ready}`],
          ['released', `Released ${c.released}`],
          ['all', 'All'],
        ].map(([id, label]) => (
          <button key={id} className={filter === id ? 'on' : ''} onClick={() => setFilter(id)}>{label}</button>
        ))}
      </div>
      {rows.length === 0 ? (
        <Empty>No orders match.</Empty>
      ) : (
        <table className="w-table">
          <thead>
            <tr>
              <th>Order</th><th>Customer</th><th>Ships</th><th>Carrier</th><th className="r">Lines ready</th>
              <th className="r">Value</th><th>Status</th><th>Why · what to do</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <Fragment key={r.document_no}>
                <tr className={`click ${open === r.document_no ? 'open' : ''}`}
                  onClick={() => setOpen(open === r.document_no ? null : r.document_no)}>
                  <td><b>{r.document_no}</b>{r.ship_complete && <span className="w-tag">ship complete</span>}</td>
                  <td>{r.customer}</td>
                  <td className={r.ship_date < p.today ? 'bad' : ''}>{dayLabel(r.ship_date, p.today)}</td>
                  <td>{r.source_type === 'production' ? 'Production' : r.carrier}</td>
                  <td className="r">{r.lines_ready} / {r.lines_to_plan}</td>
                  <td className="r">{r.amount ? money(r.amount) : '—'}</td>
                  <td><Pill tone={STATUS_TONE[r.status]}>{STATUS_LABEL[r.status]}</Pill></td>
                  <td className="why">
                    {r.top_reason || (r.status === 'released' ? 'On the floor' : 'Pickable now')}
                    {r.fixable_now && <span className="w-tag ok">fixable now</span>}
                  </td>
                </tr>
                {open === r.document_no && (
                  <tr className="detail">
                    <td colSpan={8}>
                      <table className="w-sub">
                        <thead>
                          <tr><th>Item</th><th className="r">To pick</th><th className="r">Pickable</th><th className="r">Short</th><th>Take from</th><th>Reason</th><th>Fix</th></tr>
                        </thead>
                        <tbody>
                          {r.detail.map((d: Json) => (
                            <tr key={d.line_no}>
                              <td><b>{d.item_no}</b> <span className="dim">{d.description}</span></td>
                              <td className="r">{num(d.qty)}{d.on_pick > 0 && <span className="dim"> (+{num(d.on_pick)} on pick)</span>}</td>
                              <td className="r">{num(d.alloc)}</td>
                              <td className={`r ${d.short > 0 ? 'bad' : ''}`}>{d.short > 0 ? num(d.short) : '—'}</td>
                              <td>{d.takes.map((t: Json) => `${t.bin} × ${num(t.qty)}`).join(', ') || '—'}</td>
                              <td>{d.reasons.map((x: Json, i: number) => <div key={i}>{x.text}</div>)}</td>
                              <td>{d.reasons.map((x: Json, i: number) => <div key={i} className="fix">{x.fix}</div>)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
    </Section>
  );
}

// ---- Waves ---------------------------------------------------------------------------------

const WAVE_TONE: Record<string, Tone> = { ok: 'ok', at_risk: 'warn', late: 'bad', future: 'mute' };
const WAVE_LABEL: Record<string, string> = { ok: 'On time', at_risk: 'Tight', late: 'Misses cut-off', future: 'Planned' };

export function WavesView(p: ViewProps) {
  const { data, error } = useData('/waves', p.version);
  const map = useData('/map', p.version);
  const [sel, setSel] = useState<string | null>(null);
  const [batch, setBatch] = useState(0);
  const [plan, setPlan] = useState<Json | null>(null);
  const detail = useData(sel ? `/waves/${encodeURIComponent(sel)}` : '/status', p.version);
  const run = runner(p);
  if (!data) return <Loading error={error} />;
  const s = data.summary;
  const wave = sel && detail.data?.id === sel ? detail.data : null;
  const batches: Json[] = wave?.picking?.batches ?? [];
  const current = batches[Math.min(batch, Math.max(batches.length - 1, 0))];

  const send = (id: string, execute: boolean) => post(`/waves/${encodeURIComponent(id)}/release`, { by: 'control tower', execute });
  const released = (id: string) => (r: unknown) => {
    const j = r as Json;
    const moves = j.letdowns ? `${plural(j.letdowns, 'let-down')} created in Business Central` : '';
    const picks = j.tasks !== undefined && (j.picks ?? 1) > 0 ? `${j.tasks} pick tasks on the floor` : '';
    const what = [moves, picks].filter(Boolean).join(', ') || 'nothing to send';
    return j.picks > 0 && j.picks_created === 0 ? `${id} not released — ${moves || 'no pick was created'}` : `${id} released — ${what}`;
  };
  // Business Central: show what would be created first. Demo: release straight away.
  const release = async (w: Json) => {
    if (!p.isBc) return run(() => send(w.id, true), released(w.id));
    try {
      setPlan(await send(w.id, false));
    } catch (e) {
      p.notify(e instanceof Error ? e.message : String(e), 'bad');
    }
  };

  return (
    <>
      <div className="w-tiles">
        <Tile label="Waves today" value={s.today} sub={`${s.waves} in view`} />
        <Tile label="Lines to pick today" value={num(s.lines_today)} sub={`${duration(s.minutes_today)} of work`} />
        <Tile label="Pickers" value={s.pickers} sub="from roster and picking share" />
        <Tile label="At risk" value={s.late + s.at_risk} tone={s.late ? 'bad' : s.at_risk ? 'warn' : 'ok'}
          sub={s.late ? `${s.late} miss the cut-off` : s.at_risk ? 'under 30 min to spare' : 'all waves have time'} />
        <Tile label="Walking saved by batching" value={`${num(s.saved_pct)}%`} tone="ok" sub="vs picking each order alone" />
      </div>
      <Section
        title="Release plan"
        hint={`Pickable orders grouped by ${data.group === 'customer' ? 'customer, largest value first,' : 'carrier'} and timed back from the cut-off. Release in this order. Stock still in reserve is brought down first: its movements are created in Business Central, and the pick follows once they are registered.`}
        actions={(
          <>
            <span className="dim">Waves by</span>
            <div className="w-chips tight">
              {(['carrier', 'customer'] as const).map((by) => (
                <button key={by} className={data.group === by ? 'on' : ''}
                  onClick={() => { setSel(null); void run(() => post('/waves/group', { by }), () => `Waves are now cut by ${by}`); }}>
                  {by === 'carrier' ? 'Carrier' : 'Customer'}
                </button>
              ))}
            </div>
          </>
        )}
      >
        {plan && (
          <Preview
            title={`${plan.wave}: ${plural(plan.picks, 'pick')} and ${plural(plan.letdowns, 'let-down')} to create in Business Central`}
            actions={plan.actions}
            confirm="Create in Business Central"
            onConfirm={() => { void run(() => send(plan.wave, true), released(plan.wave)); setPlan(null); }}
            onCancel={() => setPlan(null)}
          >
            {plan.also?.length > 0 && (
              <div className="dim">Released with it, on the same warehouse shipment: {plan.also.slice(0, 8).join(', ')}{plan.also.length > 8 ? ' …' : ''}.</div>
            )}
            {plan.held.length > 0 && (
              <div className="warn">
                {plural(plan.held.length, 'shipment')} held until stock is down from reserve: {plan.held.slice(0, 8).map((h: Json) => `${h.order} (${h.waiting_on.join(', ')})`).join(' · ')}{plan.held.length > 8 ? ' …' : ''}.
                {' '}They return to this plan when the let-downs are registered.
              </div>
            )}
          </Preview>
        )}
        {data.waves.length === 0 ? <Empty>Nothing pickable to release.</Empty> : (
          <table className="w-table">
            <thead>
              <tr>
                <th>Wave</th><th>Ships</th><th>Cut-off</th><th>Pick by</th><th className="r">Orders</th><th className="r">Lines</th><th className="r">Value</th>
                <th className="r">Walks</th><th className="r">Work</th><th>Start → finish</th><th>Status</th><th />
              </tr>
            </thead>
            <tbody>
              {data.waves.map((w: Json) => {
                const released = w.state !== 'planned';
                return (
                  <tr key={w.id} className={`click ${sel === w.id ? 'open' : ''}`} onClick={() => { setSel(w.id); setBatch(0); }}>
                    <td><b>{w.id}</b><div className="dim">{w.label}{w.overdue && <span className="w-tag bad">overdue orders</span>}</div></td>
                    <td>{dayLabel(w.ship_date, p.today)}</td>
                    <td>{hhmm(w.cutoff)}</td>
                    <td>{hhmm(w.deadline)}</td>
                    <td className="r nw">{w.order_count}{w.partial_orders > 0 && <span className="dim"> ({w.partial_orders} partial)</span>}</td>
                    <td className="r">{num(w.lines)}</td>
                    <td className="r">{w.amount ? money(w.amount) : '—'}</td>
                    <td className="r">{w.batches}</td>
                    <td className="r nw">{duration(w.minutes)}</td>
                    <td className="nw">
                      {released
                        ? <><Bar value={w.tasks ? (100 * w.tasks_done) / w.tasks : 0} tone="ok" /> <span className="dim">{w.tasks_done}/{w.tasks} picks{w.short ? ` · ${w.short} short` : ''}</span></>
                        : <>{hhmm(w.start)} → {hhmm(w.finish)} <span className="dim">· {w.slack_minutes >= 0 ? `${duration(w.slack_minutes)} spare` : `${duration(-w.slack_minutes)} late`}</span></>}
                    </td>
                    <td>
                      {released
                        ? <Pill tone={w.state === 'done' ? 'ok' : 'info'}>{w.state === 'done' ? 'Picked' : 'Released'}</Pill>
                        : <Pill tone={WAVE_TONE[w.status]}>{WAVE_LABEL[w.status]}</Pill>}
                    </td>
                    <td className="r">
                      {!released && w.ship_date <= p.today && (
                        <button className="w-btn primary" onClick={(e) => { e.stopPropagation(); void release(w); }}>Release</button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Section>
      {wave && current && map.data && (
        <Section
          title={`${wave.id} — pick walks`}
          hint={`${plural(batches.length, 'walk')} · ${num(wave.distance_m)} m in total · batching saves ${num(wave.saved_pct)}% of the walking`}
          actions={
            <div className="w-chips tight">
              {batches.map((b, i) => (
                <button key={b.id} className={i === batch ? 'on' : ''} onClick={() => setBatch(i)}>
                  Walk {i + 1} · {b.orders.length} orders
                </button>
              ))}
            </div>
          }
        >
          <div className="w-split">
            <div>
              <WarehouseMap data={map.data} mode="role" route={current.route} compact />
              <div className="w-note">
                {num(current.distance_m)} m{current.minutes ? ` · ${duration(current.minutes)}` : ''} ·
                {' '}totes {current.orders.map((o: Json) => `${o.tote} = ${o.document_no}`).join(', ')}
              </div>
            </div>
            <div>
              <table className="w-table small">
                <thead><tr><th>Stop</th><th>Bin</th><th>Item</th><th className="r">Qty</th><th>Tote</th><th>Order</th></tr></thead>
                <tbody>
                  {current.stops.map((st: Json) => (
                    <tr key={`${st.seq}-${st.document_no}-${st.line_no}`} className={st.status === 'done' ? 'done' : ''}>
                      <td>{current.route.indexOf(st.bin) + 1}</td><td className="nw"><b>{st.bin}</b></td>
                      <td>{st.item_no} <span className="dim">{st.description}</span></td>
                      <td className="r">{num(st.qty)}</td><td>{st.tote}</td><td>{st.document_no}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {wave.cartons && Object.keys(wave.cartons.totals).length > 0 && (
                <div className="w-note">
                  <b>Packing plan:</b>{' '}
                  {Object.entries(wave.cartons.totals).map(([k, v]) => `${v} × ${k}`).join(', ')} · total weight {num(wave.cartons.weight)}
                  {wave.cartons.unsized_orders > 0 && ` · ${plural(wave.cartons.unsized_orders, 'order')} with items missing dimensions`}
                </div>
              )}
            </div>
          </div>
        </Section>
      )}
    </>
  );
}

// ---- Replenishment --------------------------------------------------------------------------

export function ReplenishmentView(p: ViewProps) {
  const { data, error } = useData('/replenishment', p.version);
  const [preview, setPreview] = useState<Json | null>(null);
  const run = runner(p);
  if (!data) return <Loading error={error} />;
  const s = data.summary;
  const urgent = data.moves.filter((m: Json) => m.urgency === 'urgent');
  const movements = async (ids?: string[]) => {
    try {
      setPreview({ ids, ...(await post('/replenishment/movements', { ids: ids ?? [], execute: false })) });
    } catch (e) {
      p.notify(e instanceof Error ? e.message : String(e), 'bad');
    }
  };
  return (
    <>
      <div className="w-tiles">
        <Tile label="Urgent top-ups" value={s.urgent} tone={s.urgent ? 'bad' : 'ok'} sub={s.urgent ? `${plural(s.orders_unlocked, 'order')} waiting on them` : 'no pick is waiting'} />
        <Tile label="Below minimum" value={s.below_min} tone={s.below_min ? 'warn' : 'ok'} sub="no demand yet" />
        <Tile label="No reserve stock" value={s.no_reserve} tone={s.no_reserve ? 'warn' : 'ok'} sub="demand, nothing to move" />
        <Tile label="Work" value={duration(s.minutes)} sub={`${plural(s.moves, 'move')}${data.queued ? ` · ${data.queued} already queued` : ''}`} />
      </div>
      <Section
        title="Moves"
        hint="Top-ups driven by the orders waiting on each pick face, soonest cut-off first. Business Central only replenishes fixed bins, when Min. Qty. is breached and someone runs the calculation. For items with no fixed pick bin, a whole reserve bin comes down: from the rack over the pick bin first, lowest level first."
        actions={data.moves.length > 0 && (p.isBc ? (
          <>
            {urgent.length > 0 && urgent.length < data.moves.length && (
              <button className="w-btn" onClick={() => void movements(urgent.map((m: Json) => m.id))}>Urgent only…</button>
            )}
            <button className="w-btn primary" onClick={() => void movements()}>Create movements in Business Central…</button>
          </>
        ) : (
          <>
            {urgent.length > 0 && urgent.length < data.moves.length && (
              <button className="w-btn" onClick={() => run(() => post('/replenishment/tasks', { ids: urgent.map((m: Json) => m.id) }), (r) => `${(r as Json).tasks} urgent tasks queued`)}>Queue urgent only</button>
            )}
            <button className="w-btn primary" onClick={() => run(() => post('/replenishment/tasks'), (r) => `${(r as Json).tasks} replenishment tasks queued`)}>Queue all as tasks</button>
          </>
        ))}
      >
        {preview && (
          <Preview
            title={`${plural(preview.actions.length, 'movement')} to create in Business Central`}
            actions={preview.actions}
            confirm="Create movements"
            onConfirm={() => {
              void run(() => post('/replenishment/movements', { ids: preview.ids ?? [], execute: true }),
                (r) => `${(r as Json).created} movements created in Business Central, ${(r as Json).tasks} tasks on the floor`);
              setPreview(null);
            }}
            onCancel={() => setPreview(null)}
          >
            <div className="dim">Created open, not registered: each one is registered when the stock is in the pick bin. Nothing is picked against it meanwhile.</div>
          </Preview>
        )}
        {data.moves.length === 0 ? <Empty>Every pick face covers its demand.</Empty> : (
          <table className="w-table">
            <thead><tr><th>Item</th><th>From reserve</th><th>To face</th><th className="r">Move</th><th className="r">On face</th><th className="r">Min / Max</th><th className="r">Demand</th><th>Needed by</th><th /></tr></thead>
            <tbody>
              {data.moves.map((m: Json) => (
                <tr key={m.id}>
                  <td><b>{m.item_no}</b> <span className="dim">{m.description}</span></td>
                  <td>{m.from_bin}{m.source && <span className="dim"> · {m.source}</span>}</td><td><b>{m.to_bin}</b>{m.why && <span className="dim"> · {m.why}</span>}</td>
                  <td className="r">{num(m.qty)}{m.whole_bin && <span className="dim"> whole bin</span>}</td><td className="r">{num(m.face_qty)}</td>
                  <td className="r">{m.max_qty ? `${num(m.min_qty)} / ${num(m.max_qty)}` : '—'}</td>
                  <td className="r">{m.demand ? `${num(m.demand)} · ${plural(m.orders, 'order')}` : '—'}</td>
                  <td>{m.needed_by ? `${dayLabel(m.needed_by, p.today)} ${hhmm(m.needed_by)}` : '—'}</td>
                  <td><Pill tone={m.urgency === 'urgent' ? 'bad' : 'warn'}>{m.urgency === 'urgent' ? 'Pick waiting' : 'Below min'}</Pill></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
      {data.no_reserve.length > 0 && (
        <Section title="Demand with nothing to replenish from" hint="These faces are short and there is no reserve stock — check Orders for what is inbound.">
          <table className="w-table">
            <thead><tr><th>Item</th><th>Face</th><th className="r">On face</th><th className="r">Demand</th><th className="r">Short</th></tr></thead>
            <tbody>
              {data.no_reserve.map((m: Json) => (
                <tr key={`${m.to_bin}${m.item_no}`}><td><b>{m.item_no}</b> <span className="dim">{m.description}</span></td><td>{m.to_bin}</td>
                  <td className="r">{num(m.face_qty)}</td><td className="r">{num(m.demand)}</td><td className="r bad">{num(m.short)}</td></tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
      <Section
        title="Min. / Max. Qty. proposals"
        hint="Sized from pick history: minimum covers a day of picks, maximum five — capped by what fits in the bin."
        actions={data.tuning.length > 0 && (
          <button className="w-btn" onClick={() => run(() => post('/replenishment/limits', { execute: false }), (r) => {
            const j = r as Json;
            return j.dry_run ? `Dry run: ${j.actions.length} bin contents would be updated in Business Central` : `${j.applied} limits applied`;
          })}>{p.isBc ? 'Preview write-back' : `Apply ${data.tuning.length} proposals`}</button>
        )}
      >
        {data.tuning.length === 0 ? <Empty>Limits match pick history.</Empty> : (
          <table className="w-table">
            <thead><tr><th>Item</th><th>Face</th><th className="r">Picked / day</th><th className="r">Now min / max</th><th className="r">Proposed</th><th>Why</th></tr></thead>
            <tbody>
              {data.tuning.slice(0, 40).map((t: Json) => (
                <tr key={`${t.bin}${t.item_no}`}><td><b>{t.item_no}</b> <span className="dim">{t.description}</span></td><td>{t.bin}</td>
                  <td className="r">{num(t.daily_units, 1)}</td>
                  <td className="r">{t.max_qty ? `${num(t.min_qty)} / ${num(t.max_qty)}` : 'not set'}</td>
                  <td className="r"><b>{num(t.new_min)} / {num(t.new_max)}</b></td><td className="dim">{t.reason}</td></tr>
              ))}
            </tbody>
          </table>
        )}
        {data.tuning.length > 40 && <div className="w-note">Showing 40 of {data.tuning.length}.</div>}
      </Section>
    </>
  );
}

// ---- Slotting -------------------------------------------------------------------------------

export function SlottingView(p: ViewProps) {
  const { data, error } = useData('/slotting', p.version);
  const map = useData('/map', p.version);
  const run = runner(p);
  if (!data) return <Loading error={error} />;
  const s = data.summary;
  return (
    <>
      <div className="w-tiles">
        <Tile label="Pick travel saved" value={`${num(s.saved_pct)}%`} tone={s.saved_pct >= 10 ? 'ok' : 'mute'} sub={`${num(s.travel_saved_km, 1)} of ${num(s.travel_now_km, 1)} km over ${s.history_days} days`} />
        <Tile label="Per day" value={`${num(s.saved_m_per_day)} m`} sub={`about ${duration(s.minutes_per_day)} of walking`} />
        <Tile label="Moves proposed" value={data.moves.length} sub={`${s.faces_free} of ${s.pick_faces} faces free`} />
        <Tile label="Velocity classes" value={`${data.abc.A} A`} sub={`${data.abc.B} B · ${data.abc.C} C items`} />
        <Tile label="Rankings to change" value={s.rankings_to_change} tone={s.rankings_to_change ? 'warn' : 'ok'} sub="so Business Central picks nearest first" />
      </div>
      <Section
        title="Re-slotting moves"
        hint="Fastest movers into the cheapest free faces. Each move goes into a face that is empty or freed by a move above it, so the list can be worked top to bottom."
        actions={
          <>
            {data.rankings.length > 0 && (
              <button className="w-btn" onClick={() => run(() => post('/slotting/rankings', { execute: false }), (r) => {
                const j = r as Json;
                return j.dry_run ? `Dry run: ${j.count} Bin Rankings would be written to Business Central` : `${j.applied} Bin Rankings applied`;
              })}>{p.isBc ? 'Preview ranking write-back' : `Apply ${data.rankings.length} rankings`}</button>
            )}
            {data.moves.length > 0 && (
              <button className="w-btn primary" onClick={() => run(() => post('/slotting/tasks'), (r) => `${(r as Json).tasks} move tasks queued`)}>Queue moves as tasks</button>
            )}
          </>
        }
      >
        {data.moves.length === 0 ? <Empty>Fast movers are already in the best faces.</Empty> : (
          <div className="w-split">
            <div>
              {map.data && <WarehouseMap data={map.data} mode="velocity" moves={data.moves.slice(0, 12).map((m: Json) => ({ from: m.from_bin, to: m.to_bin }))} compact />}
              <div className="w-note">Pick heat with the first 12 moves. Hot faces far from the dock wall are the travel you pay for every day.</div>
            </div>
            <table className="w-table small">
              <thead><tr><th>#</th><th>Item</th><th>Class</th><th className="r">Picks</th><th>From</th><th>To</th><th className="r">Trip m</th><th className="r">Saves m</th></tr></thead>
              <tbody>
                {data.moves.map((m: Json) => (
                  <tr key={m.item_no}>
                    <td>{m.seq}</td><td><b>{m.item_no}</b> <span className="dim">{m.description}</span></td>
                    <td><Pill tone={m.abc === 'A' ? 'bad' : m.abc === 'B' ? 'warn' : 'mute'}>{m.abc}</Pill></td>
                    <td className="r">{num(m.picks)}</td><td className="nw">{m.from_bin}</td><td className="nw"><b>{m.to_bin}</b></td>
                    <td className="r nw">{num(m.from_cost_m)} → {num(m.to_cost_m)}</td><td className="r">{num(m.saved_m)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>
    </>
  );
}

// ---- Counts ---------------------------------------------------------------------------------

export function CountsView(p: ViewProps) {
  const { data, error } = useData('/counts', p.version);
  const run = runner(p);
  if (!data) return <Loading error={error} />;
  const s = data.summary;
  const open = data.today.filter((r: Json) => !r.queued).length;
  return (
    <>
      <div className="w-tiles">
        <Tile label="Counts today" value={s.counts} sub={`${duration(s.minutes)} · ${num(s.walk_m)} m walk`} />
        <Tile label="On hold" value={s.holds} tone={s.holds ? 'bad' : 'ok'} sub="short picks awaiting a count" />
        <Tile label="Adjustments on record" value={s.adjustments} sub={`${num(s.adjusted_units)} units corrected`} />
        <Tile label="Repeat offenders" value={s.repeat_offenders} tone={s.repeat_offenders ? 'warn' : 'ok'} sub="bins adjusted 3+ times" />
        <Tile label="Behind today's list" value={num(data.backlog)} sub="ranked, waiting their turn" />
      </div>
      <Section
        title="Today's count list"
        hint="Ranked by risk, in walking order. Business Central counts by calendar; this counts where the stock is most likely wrong and most expensive to get wrong."
        actions={open > 0 && <button className="w-btn primary" onClick={() => run(() => post('/counts/tasks'), (r) => `${(r as Json).tasks} count tasks queued`)}>Queue {open} counts as tasks</button>}
      >
        <table className="w-table">
          <thead><tr><th>Bin</th><th>Item</th><th>Zone</th><th className="r">Expected</th><th className="r">Value</th><th className="r">Risk</th><th>Why</th><th /></tr></thead>
          <tbody>
            {data.today.map((r: Json) => (
              <tr key={`${r.bin}${r.item_no}`}>
                <td><b>{r.bin}</b></td><td>{r.item_no} <span className="dim">{r.description}</span></td><td>{r.zone}</td>
                <td className="r">{num(r.expected)}</td><td className="r">{money(r.value)}</td>
                <td className="r"><Bar value={r.score} tone={r.score >= 60 ? 'bad' : r.score >= 35 ? 'warn' : 'info'} /> {num(r.score)}</td>
                <td className="dim">{r.reasons.join(' · ')}</td>
                <td>{r.hold ? <Pill tone="bad">Hold</Pill> : r.queued ? <Pill tone="info">Queued</Pill> : null}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>
    </>
  );
}

// ---- Cross-dock -------------------------------------------------------------------------------

export function CrossDockView(p: ViewProps) {
  const { data, error } = useData('/crossdock', p.version);
  if (!data) return <Loading error={error} />;
  const s = data.summary;
  return (
    <>
      <div className="w-tiles">
        <Tile label="Opportunities" value={s.opportunities} sub={`${s.today} arriving or on the dock today`} />
        <Tile label="Orders covered" value={s.orders} tone={s.orders ? 'ok' : 'mute'} sub="short today, covered by an arrival" />
        <Tile label="Units straight to shipping" value={num(s.units)} sub="no put-away, no pick" />
        <Tile label="Handling saved" value={duration(s.minutes_saved)} />
      </div>
      <Section title="Cross-dock plan" hint="Expected receipts and dock stock matched to orders that are short. Business Central only works this out when the receipt is posted; this is known before the truck arrives.">
        {data.opportunities.length === 0 ? <Empty>No arrival matches a waiting order inside the cross-dock window.</Empty> : (
          <table className="w-table">
            <thead><tr><th>Arrives</th><th>Source</th><th>Item</th><th className="r">Inbound</th><th className="r">Cross-dock</th><th className="r">Put away</th><th>For orders</th></tr></thead>
            <tbody>
              {data.opportunities.map((o: Json) => (
                <tr key={`${o.source}${o.item_no}`}>
                  <td>{o.kind === 'on dock' ? <Pill tone="warn">On the dock</Pill> : dayLabel(o.arrives, p.today)}</td>
                  <td><b>{o.source}</b> <span className="dim">{o.vendor}</span></td>
                  <td>{o.item_no} <span className="dim">{o.description}</span></td>
                  <td className="r">{num(o.qty_inbound)}</td><td className="r"><b>{num(o.qty_cross_dock)}</b> → {o.to_bin}</td>
                  <td className="r">{num(o.qty_put_away)}</td>
                  <td>{o.orders.map((m: Json) => `${m.document_no} × ${num(m.qty)}`).join(', ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
    </>
  );
}

// ---- Production link ----------------------------------------------------------------------------

const STAGE_TONE: Record<string, Tone> = { staged: 'ok', picking: 'info', ready: 'ok', short: 'bad' };
const STAGE_LABEL: Record<string, string> = { staged: 'Staged', picking: 'Being picked', ready: 'Ready to pick', short: 'Short' };

export function ProductionView(p: ViewProps) {
  const { data, error } = useData('/production', p.version);
  if (!data) return <Loading error={error} />;
  const s = data.summary;
  return (
    <>
      <div className="w-tiles">
        <Tile label="Orders to stage" value={s.orders} sub="starting in the next 48 hours" />
        <Tile label="Cannot be fully staged" value={s.short} tone={s.short ? 'bad' : 'ok'} />
        <Tile label="Ready to pick" value={s.ready} tone="ok" />
        <Tile label="Staged at the line" value={s.staged} />
        <Tile label="Past the staging deadline" value={s.late} tone={s.late ? 'bad' : 'ok'} />
      </div>
      <Section title="Line-side staging" hint={p.standalone
        ? 'Components by when Business Central says the production order needs them.'
        : 'Components by when the operation really starts on the Takt schedule, not by when the order was released.'}>
        {data.orders.length === 0 ? <Empty>No production orders need components from this location in the next 48 hours.</Empty> : (
          <div className="w-cards">
            {data.orders.map((o: Json) => (
              <div className="w-card" key={o.document_no}>
                <header>
                  <div><b>{o.document_no}</b><span className="dim"> {o.work_center}</span></div>
                  <Pill tone={STAGE_TONE[o.state]}>{STAGE_LABEL[o.state]}</Pill>
                </header>
                <div className="w-card-meta">
                  Starts {dayLabel(o.starts, p.today)} {hhmm(o.starts)} · deliver by {hhmm(o.deliver_by)}
                  {o.minutes_left != null && o.state !== 'staged' && (
                    <span className={o.minutes_left < 0 ? 'bad' : ''}> · {o.minutes_left < 0 ? `${duration(-o.minutes_left)} overdue` : `${duration(o.minutes_left)} left`}</span>
                  )}
                </div>
                {o.lines.map((l: Json) => (
                  <div className="w-card-line" key={l.item_no}>
                    <span><b>{l.item_no}</b> <em>{l.description}</em></span>
                    <span>{num(l.qty)} <Pill tone={STAGE_TONE[l.state]}>{l.state === 'short' ? `${num(l.short)} short` : STAGE_LABEL[l.state]}</Pill></span>
                    {l.reasons.map((r: Json, i: number) => <div className="reason" key={i}>{r.text} — <i>{r.fix}</i></div>)}
                  </div>
                ))}
              </div>
            ))}
          </div>
        )}
      </Section>
      {data.material_reality.length > 0 && (
        <Section title="On hand, but not pickable" hint={p.standalone
          ? 'Components that are on hand but sitting on the receiving dock, on quality hold or in blocked bins.'
          : 'Components the schedule counts as available that are sitting on the receiving dock, on quality hold or in blocked bins.'}>
          <table className="w-table">
            <thead><tr><th>Item</th><th className="r">Required</th><th className="r">Schedule assumes</th><th className="r">Pickable</th><th className="r">Gap</th><th>Where the rest is</th><th>Orders</th></tr></thead>
            <tbody>
              {data.material_reality.map((r: Json) => (
                <tr key={r.item_no}><td><b>{r.item_no}</b> <span className="dim">{r.description}</span></td>
                  <td className="r">{num(r.required)}</td><td className="r">{num(r.schedule_on_hand)}</td><td className="r">{num(r.pickable)}</td>
                  <td className="r bad">{num(r.gap)}</td>
                  <td>{Object.entries(r.where).map(([k, v]) => `${num(v as number)} ${k}`).join(' · ')}</td>
                  <td className="dim">{r.orders.join(', ')}</td></tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
    </>
  );
}
