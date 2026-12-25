import { useEffect, useState } from 'react';
import type { Json } from './api';
import { api, dayLabel, duration, hhmm, num, packOf, plural, post, put, useData } from './api';
import WarehouseMap, { MAP_MODES } from './WarehouseMap';
import type { MapMode } from './WarehouseMap';
import { Empty, Loading, Pill, Section, Tile, runner } from './ui';
import type { Tone, ViewProps } from './ui';
import { ReceivingPanel, SandboxTools } from './views3';

// ---- Map ------------------------------------------------------------------------------------

export function MapView(p: ViewProps) {
  const { data, error } = useData('/map', p.version);
  const [mode, setMode] = useState<MapMode>('velocity');
  if (!data) return <Loading error={error} />;
  const s = data.summary;
  const bins: Json[] = data.bins;
  const faces = bins.filter((b) => b.role === 'pick' && b.racked);
  return (
    <>
      <div className="w-tiles">
        <Tile label="Rack bins in use" value={`${s.occupancy_pct}%`} sub={`${num(s.in_use)} of ${num(s.rack_bins)}`} />
        <Tile label="Pick faces" value={num(faces.length)} sub={`${faces.filter((b) => b.qty > 0).length} stocked`} />
        <Tile label="Below minimum" value={bins.filter((b) => b.below_min).length} tone={bins.some((b) => b.below_min) ? 'warn' : 'ok'} />
        <Tile label="Aged over 180 days" value={bins.filter((b) => (b.age ?? 0) >= 180).length} sub="bins with no receipt in six months" />
        <Tile label="Layout" value={`${data.layout.aisles.length} aisles`} sub={`${data.layout.max_bay} bays · ${data.layout.max_level} levels, read from bin codes`} />
      </div>
      <Section
        title="Warehouse map"
        hint={MAP_MODES.find((m) => m.id === mode)?.hint}
        actions={
          <div className="w-chips tight">
            {MAP_MODES.map((m) => (
              <button key={m.id} className={mode === m.id ? 'on' : ''} onClick={() => setMode(m.id)}>{m.label}</button>
            ))}
          </div>
        }
      >
        <WarehouseMap data={data} mode={mode} />
      </Section>
    </>
  );
}

// ---- Dock -----------------------------------------------------------------------------------

export function DockView(p: ViewProps) {
  const { data, error } = useData('/dock', p.version);
  const [day, setDay] = useState('');
  const [edit, setEdit] = useState<Json | null>(null);
  const run = runner(p);
  if (!data) return <Loading error={error} />;
  const days: string[] = Array.from(new Set(data.appointments.map((a: Json) => a.day))) as string[];
  const shown = days.includes(day) ? day : days[0] ?? p.today;
  const appts: Json[] = data.appointments.filter((a: Json) => a.day === shown);
  const t0 = 6 * 60;
  const t1 = 20 * 60;
  const minute = (iso: string) => Number(iso.slice(11, 13)) * 60 + Number(iso.slice(14, 16));
  const pct = (m: number) => Math.max(0, Math.min(100, ((m - t0) / (t1 - t0)) * 100));
  const s = data.summary;
  const recvFrom = pct(Number(data.hours.receiving_start.slice(0, 2)) * 60 + Number(data.hours.receiving_start.slice(3, 5)));
  const recvTo = pct(Number(data.hours.receiving_end.slice(0, 2)) * 60 + Number(data.hours.receiving_end.slice(3, 5)));

  return (
    <>
      <div className="w-tiles">
        <Tile label="Trucks today" value={s.today} sub={`${s.inbound_today} in · ${s.outbound_today} out`} />
        <Tile label="Doors" value={data.doors.length} sub={data.doors.map((d: Json) => d.code).join(' · ')} />
        <Tile label="Conflicts" value={s.issues} tone={s.issues ? 'bad' : 'ok'} sub={s.issues ? 'see the list below' : 'every truck has a door and a slot'} />
        <Tile label="Receiving hours" value={`${data.hours.receiving_start}–${data.hours.receiving_end}`} />
      </div>
      <ReceivingPanel {...p} />
      <Section
        title="Door schedule"
        hint="One appointment per inbound order and per carrier load. Deliveries that orders are waiting on unload first; outbound loads finish at the carrier cut-off. Click an appointment to pin it."
        actions={
          <div className="w-chips tight">
            {days.map((d) => (
              <button key={d} className={d === shown ? 'on' : ''} onClick={() => setDay(d)}>{dayLabel(d, p.today)}</button>
            ))}
          </div>
        }
      >
        <div className="dk">
          <div className="dk-head">
            <div className="dk-label" />
            <div className="dk-track">
              {Array.from({ length: 15 }, (_, i) => (
                <span key={i} className="tl-hour" style={{ left: `${(i / 14) * 100}%` }}>{String(6 + i).padStart(2, '0')}</span>
              ))}
            </div>
          </div>
          {data.doors.map((d: Json) => (
            <div className="dk-row" key={d.code}>
              <div className="dk-label"><b>Door {d.code}</b><span>{{ in: 'inbound', out: 'outbound', both: 'shared' }[d.direction as string]}</span></div>
              <div className="dk-track">
                {d.direction !== 'out' && <i className="dk-hours" style={{ left: `${recvFrom}%`, width: `${recvTo - recvFrom}%` }} />}
                {Array.from({ length: 15 }, (_, i) => <i key={i} className="tl-grid" style={{ left: `${(i / 14) * 100}%` }} />)}
                {appts.filter((a) => a.door === d.code && a.start).map((a) => (
                  <button key={a.id} className={`tl-bar k-${a.direction} ${a.issue ? 'issue' : ''} ${a.pinned ? 'pinned' : ''}`}
                    style={{ left: `${pct(minute(a.start))}%`, width: `${Math.max(pct(minute(a.end)) - pct(minute(a.start)), 1.2)}%` }}
                    title={`${a.label} · ${hhmm(a.start)}–${hhmm(a.end)}${a.why ? `\n${a.why}` : ''}${a.issue ? `\n⚠ ${a.issue}` : ''}`}
                    onClick={() => setEdit({ ...a, newDoor: a.door, newTime: hhmm(a.start) })}>
                    <span>{a.pinned ? '📌 ' : ''}{a.label}</span>
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
        {edit && (
          <div className="w-inline">
            <b>{edit.label}</b>
            <span className="dim">{edit.direction === 'in' ? 'Inbound' : 'Outbound'} · {edit.lines} lines · {duration(edit.duration)}</span>
            <label>Door
              <select value={edit.newDoor} onChange={(e) => setEdit({ ...edit, newDoor: e.target.value })}>
                {data.doors.map((d: Json) => <option key={d.code}>{d.code}</option>)}
              </select>
            </label>
            <label>Start <input type="time" step={300} value={edit.newTime} onChange={(e) => setEdit({ ...edit, newTime: e.target.value })} /></label>
            <button className="w-btn primary" onClick={() => { void run(() => put(`/dock/appointments/${encodeURIComponent(edit.id)}`, { door: edit.newDoor, start: `${edit.day}T${edit.newTime}:00` }), () => `${edit.label} pinned to door ${edit.newDoor} at ${edit.newTime}`); setEdit(null); }}>Pin</button>
            {edit.pinned && <button className="w-btn" onClick={() => { void run(() => api(`/dock/appointments/${encodeURIComponent(edit.id)}`, { method: 'DELETE' }), () => `${edit.label} released back to the planner`); setEdit(null); }}>Unpin</button>}
            <button className="w-btn ghost" onClick={() => setEdit(null)}>Cancel</button>
          </div>
        )}
        <table className="w-table">
          <thead><tr><th>Time</th><th>Door</th><th /><th>Truck</th><th className="r">Lines</th><th className="r">Units</th><th>Note</th></tr></thead>
          <tbody>
            {appts.map((a) => (
              <tr key={a.id}>
                <td>{hhmm(a.start)}–{hhmm(a.end)}</td><td><b>{a.door || '—'}</b></td>
                <td><Pill tone={a.direction === 'in' ? 'info' : 'warn'}>{a.direction === 'in' ? 'In' : 'Out'}</Pill></td>
                <td><b>{a.label}</b> <span className="dim">{a.direction === 'in' ? a.party : plural(a.documents.length, 'order')}</span></td>
                <td className="r">{a.lines}</td><td className="r">{num(a.units)}</td>
                <td className={a.issue ? 'bad' : 'dim'}>{a.issue || a.why}{a.pinned && ' · pinned'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>
    </>
  );
}

// ---- Labour ---------------------------------------------------------------------------------

const KIND_COLOR: Record<string, string> = {
  receive: '#b58cf0', putaway: '#5aa2e0', pick: '#f0a638', pack: '#e0c25a', replen: '#48c6c0', count: '#8a94a6',
};

export function LaborView(p: ViewProps) {
  const { data, error } = useData('/labor', p.version);
  if (!data) return <Loading error={error} />;
  const days: Json[] = data.days;
  const top = Math.max(...days.map((d) => Math.max(d.total, d.capacity)), 1) * 1.12;
  const r = data.roster;
  return (
    <>
      <div className="w-tiles">
        <Tile label="Roster" value={`${r.operators} operators`} sub={`${r.shift_hours} h shift · ${Math.round(r.utilisation * 100)}% on directed work`} />
        <Tile label="Hours available a day" value={num(r.capacity_hours, 1)} />
        <Tile label="Today" value={`${days[0]?.load_pct ?? 0}%`} tone={(days[0]?.load_pct ?? 0) > 100 ? 'bad' : (days[0]?.load_pct ?? 0) > 85 ? 'warn' : 'ok'} sub={`${num(days[0]?.total, 1)} h of work`} />
        <Tile label="Peak in view" value={`${Math.max(...days.map((d) => d.load_pct ?? 0))}%`}
          tone={days.some((d) => d.gap > 0.5) ? 'bad' : 'ok'} sub={data.headline} />
      </div>
      <Section title="Work against the roster" hint="Every receipt, put-away, pick, pack, top-up and count in view, priced with a labour standard. The line is what the roster can give.">
        <div className="lb">
          {days.map((d) => (
            <div className="lb-day" key={d.day}>
              <div className="lb-col" title={data.kinds.map((k: Json) => `${k.label}: ${num(d.hours[k.code], 1)} h (${d.lines[k.code]} lines)`).join('\n')}>
                <i className="lb-cap" style={{ bottom: `${(d.capacity / top) * 100}%` }} />
                <div className="lb-stack" style={{ height: `${(d.total / top) * 100}%` }}>
                  {data.kinds.map((k: Json) => d.hours[k.code] > 0 && (
                    <span key={k.code} style={{ flex: d.hours[k.code], background: KIND_COLOR[k.code] }} />
                  ))}
                </div>
              </div>
              <b className={d.gap > 0.5 ? 'bad' : ''}>{num(d.total, 1)} h</b>
              <span>{dayLabel(d.day, p.today)}</span>
              <em className={d.gap > 0.5 ? 'bad' : ''}>{d.gap > 0.5 ? `${num(d.people_short, 1)} people short` : `${d.load_pct}% of roster`}</em>
            </div>
          ))}
          <div className="lb-legend">
            {data.kinds.map((k: Json) => <span key={k.code}><i style={{ background: KIND_COLOR[k.code] }} />{k.label}</span>)}
            <span><i className="cap" />Roster capacity</span>
          </div>
        </div>
      </Section>
      <div className="w-cols">
        <Section title="Labour standards" hint="Defaults until 15 tasks of a kind have been confirmed on the handhelds; then the observed median takes over.">
          <table className="w-table">
            <thead><tr><th>Work</th><th className="r">Min / line</th><th className="r">Min / unit</th><th className="r">Observed min / task</th><th className="r">Samples</th></tr></thead>
            <tbody>
              {data.standards.map((x: Json) => (
                <tr key={x.kind}><td><i className="dot" style={{ background: KIND_COLOR[x.kind] }} />{x.label}</td>
                  <td className="r">{num(x.per_line, 2)}</td><td className="r">{num(x.per_unit, 3)}</td>
                  <td className="r">{x.observed != null ? <b>{num(x.observed, 2)}</b> : <span className="dim">—</span>}</td>
                  <td className="r dim">{x.samples || '—'}</td></tr>
              ))}
            </tbody>
          </table>
        </Section>
        <Section title="Productivity, last 7 days" hint="From task confirmations. Business Central records that a pick was registered, not who took how long.">
          {data.productivity.length === 0 ? <Empty>No confirmed tasks yet — work some on the handheld app.</Empty> : (
            <table className="w-table">
              <thead><tr><th>Worker</th><th className="r">Tasks</th><th className="r">Units</th><th className="r">Tasks / hour</th><th className="r">Short</th><th className="r">Interleaved</th></tr></thead>
              <tbody>
                {data.productivity.map((x: Json) => (
                  <tr key={x.badge}><td><b>{x.name}</b></td><td className="r">{x.tasks}</td><td className="r">{num(x.units)}</td>
                    <td className="r">{x.tasks_per_hour ?? '—'}</td><td className="r">{x.short || '—'}</td><td className="r">{x.interleaved || '—'}</td></tr>
                ))}
              </tbody>
            </table>
          )}
        </Section>
      </div>
    </>
  );
}

// ---- Tasks ------------------------------------------------------------------------------------

const KIND_LABEL: Record<string, string> = { pick: 'Pick', putaway: 'Put-away', replen: 'Replenish', move: 'Re-slot', count: 'Count' };
const KIND_TONE: Record<string, Tone> = { pick: 'warn', putaway: 'info', replen: 'ok', move: 'mute', count: 'mute' };

export function TasksView(p: ViewProps) {
  const { data, error } = useData('/tasks?state=all', p.version);
  const [preview, setPreview] = useState<Json | null>(null);
  const run = runner(p);
  if (!data) return <Loading error={error} />;
  const s = data.summary;
  const open: Json[] = data.tasks.filter((t: Json) => t.status === 'open' || t.status === 'active');
  const waiting: Json[] = data.tasks.filter((t: Json) => (t.status === 'done' || t.status === 'short') && !t.posted && t.kind !== 'count');
  const tracked = (t: Json) => (t.serial_no ? `serial ${t.serial_no}` : t.lot_no ? `lot ${t.lot_no}` : t.tracking ? `${t.tracking.includes('serial') ? 'serial' : 'lot'} scanned on the floor` : '');
  return (
    <>
      <div className="w-tiles">
        <Tile label="Open tasks" value={s.open} sub={`${s.active} in progress`} />
        <Tile label="Done today" value={s.done_today} tone="ok" />
        <Tile label="Exceptions" value={s.exceptions} tone={s.exceptions ? 'bad' : 'ok'} sub="short picks, variances, skips" />
        <Tile label="Not yet in Business Central" value={s.unposted} tone={s.unposted && p.isBc ? 'warn' : 'mute'} sub={p.isBc ? 'confirmed, waiting to register' : 'demo warehouse'} />
      </div>
      <Section
        title="Work queue"
        hint="Workers do not choose from this list — the handheld gives each of them the next best task: urgent top-ups first, then their pick walk, with put-aways, top-ups and counts slotted in on the way."
        actions={
          <>
            <a className="w-btn" href="/warehouse/tasks" target="_blank" rel="noreferrer">Open handheld app ↗</a>
            {p.isBc && (
              <>
                <button className="w-btn" onClick={() => run(() => post('/tasks/sync'), (r) => `${(r as Json).tasks} Business Central activities adopted as tasks`)}>Adopt BC activities</button>
                <button className="w-btn primary" onClick={async () => setPreview(await post('/tasks/post', { execute: false }))}>Register in Business Central…</button>
              </>
            )}
          </>
        }
      >
        <div className="w-chips tight static">
          {Object.entries(s.by_kind as Record<string, Json>).map(([k, v]) => (
            <span key={k}><b>{KIND_LABEL[k] ?? k}</b> {v.open + v.active} open · {v.done} done</span>
          ))}
        </div>
        {preview && (
          <div className="w-inline col">
            <b>{preview.actions.length} registration{preview.actions.length === 1 ? '' : 's'} for {preview.pending} confirmed tasks</b>
            {preview.actions.map((a: Json, i: number) => <div key={i} className={a.kind === 'manual' ? 'dim' : ''}>{a.detail}{a.response && ` — ${a.response}`}</div>)}
            <div>
              <button className="w-btn primary" onClick={() => { void run(() => post('/tasks/post', { execute: true }), (r) => `${(r as Json).actions.filter((a: Json) => a.sent).length} registered in Business Central`); setPreview(null); }}>Register now</button>
              <button className="w-btn ghost" onClick={() => setPreview(null)}>Cancel</button>
            </div>
          </div>
        )}
        {open.length === 0 ? <Empty>No open tasks. Release a wave, queue replenishment or counts.</Empty> : (
          <table className="w-table">
            <thead><tr><th>Type</th><th>Item</th><th>From</th><th>To</th><th className="r">Qty</th><th>For</th><th>Due</th><th>Worker</th><th /></tr></thead>
            <tbody>
              {open.slice(0, 120).map((t) => (
                <tr key={t.id}>
                  <td><Pill tone={t.priority === 1 ? 'bad' : KIND_TONE[t.kind]}>{KIND_LABEL[t.kind] ?? t.kind}{t.priority === 1 ? ' · urgent' : ''}</Pill></td>
                  <td><b>{t.item_no}</b> <span className="dim">{t.description}</span>{tracked(t) && <span className="w-tag">{tracked(t)}</span>}</td>
                  <td>{t.from_bin}</td><td>{t.to_bin || '—'}</td><td className="r">{t.kind === 'count' ? '—' : packOf(t) > 1 ? <>{num(t.qty / packOf(t))} {t.pack_uom} <span className="dim">{num(t.qty)}</span></> : num(t.qty)}</td>
                  <td className="dim">{t.batch_id || t.document_no || t.note || t.bc_no}</td>
                  <td>{t.due_ts ? hhmm(t.due_ts) : '—'}</td><td>{t.worker || '—'}</td>
                  <td>{t.status === 'active' && <Pill tone="ok">In progress</Pill>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {open.length > 120 && <div className="w-note">Showing 120 of {open.length}.</div>}
      </Section>
      {waiting.length > 0 && (
        <Section
          title={p.isBc ? 'Confirmed, not yet registered' : 'Confirmed today'}
          hint={p.isBc
            ? 'What was really done, as it will be registered. Where it differs from the Business Central line (another lot or serial number, another bin or unit, or several parts) the line is changed and split to match when it is registered.'
            : 'What was really done: the lot or serial number scanned, and where a task was done differently from how it was asked.'}
        >
          <table className="w-table">
            <thead><tr><th>Type</th><th>Item</th><th>Taken from</th><th>Placed in</th><th className="r">Qty</th><th>Lot / serial</th><th>Differs from the line</th><th>Worker</th><th>At</th></tr></thead>
            <tbody>
              {waiting.slice(0, 80).flatMap((t) => (t.done_parts.length ? t.done_parts : [{ qty: 0, bin: t.from_bin, to_bin: t.to_bin }]).map((part: Json, i: number) => (
                <tr key={`${t.id}-${i}`} className={i > 0 ? 'sub' : ''}>
                  <td>{i === 0 && <Pill tone={KIND_TONE[t.kind]}>{KIND_LABEL[t.kind] ?? t.kind}</Pill>}</td>
                  <td>{i === 0 && <><b>{t.item_no}</b> <span className="dim">{t.description}</span></>}</td>
                  <td>{part.bin}</td><td>{part.to_bin || '—'}</td>
                  <td className="r">{num(part.qty)}{part.uom && <span className="dim"> as {part.uom}</span>}{t.status === 'short' && i === 0 && <span className="dim"> of {num(t.qty)}</span>}</td>
                  <td>{part.serial || part.lot ? <b>{part.serial || part.lot}</b> : '—'}{part.expiry && <span className="dim"> · exp {part.expiry}</span>}</td>
                  <td>{i === 0 && (t.changes.length ? <span className="w-tag warn">{t.changes.join(' · ')}</span> : <span className="dim">as the line</span>)}</td>
                  <td>{i === 0 && (t.worker || '—')}</td><td>{i === 0 && hhmm(t.ended_ts)}</td>
                </tr>
              )))}
            </tbody>
          </table>
          {waiting.length > 80 && <div className="w-note">Showing 80 of {waiting.length}.</div>}
        </Section>
      )}
      <div className="w-cols">
        <Section title="Exceptions" hint="Raised by workers on the handheld; a count clears a short pick.">
          {data.exceptions.length === 0 ? <Empty>Nothing open.</Empty> : (
            <table className="w-table">
              <thead><tr><th>When</th><th>What</th><th>Bin</th><th>Item</th><th>Detail</th></tr></thead>
              <tbody>
                {data.exceptions.map((e: Json) => (
                  <tr key={e.id}><td>{hhmm(e.ts)}</td>
                    <td><Pill tone={e.kind === 'skipped' ? 'warn' : 'bad'}>{{ short_pick: 'Short pick', count_variance: 'Count variance', skipped: 'Skipped' }[e.kind as string] ?? e.kind}</Pill></td>
                    <td><b>{e.bin}</b></td><td>{e.item_no}</td><td className="dim">{e.note}</td></tr>
                ))}
              </tbody>
            </table>
          )}
        </Section>
        <Section title="Today by worker">
          {data.productivity.length === 0 ? <Empty>No confirmations yet today.</Empty> : (
            <table className="w-table">
              <thead><tr><th>Worker</th><th className="r">Tasks</th><th className="r">Units</th><th className="r">Tasks / hour</th><th className="r">Short</th></tr></thead>
              <tbody>
                {data.productivity.map((x: Json) => (
                  <tr key={x.badge}><td><b>{x.name}</b></td><td className="r">{x.tasks}</td><td className="r">{num(x.units)}</td>
                    <td className="r">{x.tasks_per_hour ?? '—'}</td><td className="r">{x.short || '—'}</td></tr>
                ))}
              </tbody>
            </table>
          )}
        </Section>
      </div>
    </>
  );
}

// ---- Setup: health, bin generator, settings ------------------------------------------------------

const SEV_TONE: Record<string, Tone> = { high: 'bad', medium: 'warn', low: 'mute' };

export function SetupView(p: ViewProps) {
  const { data, error } = useData('/health', p.version);
  const settings = useData('/settings', p.version);
  const [spec, setSpec] = useState({ zone: 'PICK', bin_type: 'PUTPICK', aisle_from: 9, aisle_to: 10, bays: 14, levels: 2, code_format: '{aisle:02d}-{bay:02d}-{level}', max_cubage: 420, max_weight: 350 });
  const [gen, setGen] = useState<Json | null>(null);
  const [draft, setDraft] = useState<Json | null>(null);
  const run = runner(p);
  useEffect(() => {
    if (settings.data) setDraft(structuredClone(settings.data));
  }, [settings.data]);
  if (!data) return <Loading error={error} />;

  const field = (key: keyof typeof spec, label: string, type = 'number') => (
    <label>{label}
      <input type={type} value={spec[key]} onChange={(e) => setSpec({ ...spec, [key]: type === 'number' ? Number(e.target.value) : e.target.value })} />
    </label>
  );
  const download = () => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([gen.csv], { type: 'text/csv' }));
    a.download = 'takt-bins.csv';
    a.click();
    URL.revokeObjectURL(a.href);
  };
  const setNum = (key: string, v: string) => setDraft({ ...draft, [key]: Number(v) });

  return (
    <>
      <div className="w-tiles">
        <Tile label="Setup health" value={<span className={`score ${data.score >= 80 ? 'ok' : data.score >= 60 ? 'warn' : 'bad'}`}>{data.score}</span>} sub="out of 100" />
        <Tile label="High" value={data.counts.high} tone={data.counts.high ? 'bad' : 'ok'} sub="stop picks or hide stock" />
        <Tile label="Medium" value={data.counts.medium} tone={data.counts.medium ? 'warn' : 'ok'} />
        <Tile label="Low" value={data.counts.low} />
        <Tile label="Bins" value={num(data.facts.bins)} sub={`${num(data.facts.bins_in_use)} in use · ${data.facts.directed ? 'directed put-away and pick' : 'bins without directed pick'}`} />
      </div>
      <Section title="Configuration health" hint="Checked on every load. Each problem says what it breaks in Business Central and how to fix it.">
        {data.checks.length === 0 ? <Empty>No setup problems found.</Empty> : (
          <div className="hc">
            {data.checks.map((c: Json) => (
              <div className="hc-row" key={c.id}>
                <Pill tone={SEV_TONE[c.severity]}>{c.severity}</Pill>
                <div>
                  <b>{c.title}</b> <span className="hc-count">{num(c.count)}</span>
                  <p>{c.why}</p>
                  <p className="fix">{c.fix}</p>
                  {c.examples.length > 0 && <p className="dim">{c.examples.join(' · ')}{c.count > c.examples.length ? ' …' : ''}</p>}
                </div>
              </div>
            ))}
          </div>
        )}
      </Section>
      <div className="w-cols">
        <Section title="Bin generator" hint="Describe a rack; get bins with travel-based rankings as a CSV for a Business Central configuration package (table 7354).">
          <div className="w-form">
            {field('zone', 'Zone', 'text')}{field('bin_type', 'Bin type', 'text')}
            {field('aisle_from', 'Aisle from')}{field('aisle_to', 'Aisle to')}
            {field('bays', 'Bays per aisle')}{field('levels', 'Levels')}
            {field('max_cubage', 'Max cubage')}{field('max_weight', 'Max weight')}
            <label className="wide">Code format<input value={spec.code_format} onChange={(e) => setSpec({ ...spec, code_format: e.target.value })} /></label>
          </div>
          <div className="w-actions left">
            <button className="w-btn primary" onClick={async () => setGen(await post('/setup/bins', spec))}>Preview</button>
            {gen && !gen.error && gen.bins.length > 0 && <button className="w-btn" onClick={download}>Download CSV ({gen.bins.length} bins)</button>}
          </div>
          {gen?.error && <div className="w-error">{gen.error}</div>}
          {gen && !gen.error && (
            <div className="w-note">
              {plural(gen.bins.length, 'new bin')}{gen.skipped.length > 0 && `, ${gen.skipped.length} already exist and are skipped`}.
              {gen.bins.length > 0 && ` First ${gen.bins[0].code} (ranking ${gen.bins[0].ranking}), last ${gen.bins[gen.bins.length - 1].code} (ranking ${gen.bins[gen.bins.length - 1].ranking}).`}
            </div>
          )}
        </Section>
        {p.sandbox && <SandboxTools {...p} />}
        <Section
          title="Planning settings"
          hint="What Business Central does not hold: which location this is, carrier cut-offs, shift and wave sizes."
          actions={draft && <button className="w-btn primary" onClick={() => run(() => put('/settings', draft), () => 'Settings saved')}>Save</button>}
        >
          {draft && (
            <>
              <table className="w-table small">
                <thead><tr><th>Carrier</th><th>Name</th><th>Cut-off</th><th className="r">Pack buffer (min)</th></tr></thead>
                <tbody>
                  {draft.carriers.map((c: Json, i: number) => {
                    const edit = (k: string, v: string | number) => setDraft({ ...draft, carriers: draft.carriers.map((x: Json, j: number) => (j === i ? { ...x, [k]: v } : x)) });
                    return (
                      <tr key={i}>
                        <td><input value={c.code} onChange={(e) => edit('code', e.target.value.toUpperCase())} /></td>
                        <td><input value={c.name} onChange={(e) => edit('name', e.target.value)} /></td>
                        <td><input type="time" value={c.cutoff} onChange={(e) => edit('cutoff', e.target.value)} /></td>
                        <td className="r"><input type="number" value={c.pack_minutes} onChange={(e) => edit('pack_minutes', Number(e.target.value))} /></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              <div className="w-form">
                <label title="Business Central location code. Blank: the first location with directed put-away and pick. Press Reload after saving.">Location<input placeholder="first directed location" value={draft.location ?? ''} onChange={(e) => setDraft({ ...draft, location: e.target.value.toUpperCase() })} /></label>
                <label>Shift start<input type="time" value={draft.shift_start} onChange={(e) => setDraft({ ...draft, shift_start: e.target.value })} /></label>
                <label>Shift hours<input type="number" step="0.5" value={draft.shift_hours} onChange={(e) => setNum('shift_hours', e.target.value)} /></label>
                <label>Utilisation<input type="number" step="0.05" value={draft.utilisation} onChange={(e) => setNum('utilisation', e.target.value)} /></label>
                <label>Picking share<input type="number" step="0.05" value={draft.picking_share} onChange={(e) => setNum('picking_share', e.target.value)} /></label>
                <label>Max lines per wave<input type="number" value={draft.wave_max_lines} onChange={(e) => setNum('wave_max_lines', e.target.value)} /></label>
                <label>Orders per pick walk<input type="number" value={draft.batch_max_orders} onChange={(e) => setNum('batch_max_orders', e.target.value)} /></label>
                <label>Counts per day<input type="number" value={draft.counts_per_day} onChange={(e) => setNum('counts_per_day', e.target.value)} /></label>
                <label>Staging lead (min)<input type="number" value={draft.staging_lead_minutes} onChange={(e) => setNum('staging_lead_minutes', e.target.value)} /></label>
                <label title="License plates are numbered with this in front: LP000001">Plate number prefix<input value={draft.plate_prefix ?? ''} onChange={(e) => setDraft({ ...draft, plate_prefix: e.target.value.toUpperCase() })} /></label>
                <label title="Seven to ten digits from GS1. With it, shipping plates are numbered with an SSCC-18 and labelled in GS1-128">GS1 company prefix<input inputMode="numeric" placeholder="none: no SSCC" value={draft.gs1_company_prefix ?? ''} onChange={(e) => setDraft({ ...draft, gs1_company_prefix: e.target.value.replace(/\D/g, '').slice(0, 10) })} /></label>
              </div>
            </>
          )}
        </Section>
      </div>
    </>
  );
}

