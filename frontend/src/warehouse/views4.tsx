import { Fragment, useState } from 'react';
import type { Json } from './api';
import { num, plural, post, useData } from './api';
import { Empty, Loading, Pill, Section, Tile, runner } from './ui';
import type { Tone, ViewProps } from './ui';

const STATUS: Record<string, { label: string; tone: Tone }> = {
  new: { label: 'not used yet', tone: 'mute' }, open: { label: 'on the dock', tone: 'warn' },
  stored: { label: 'in a bin', tone: 'ok' }, staged: { label: 'staged to ship', tone: 'info' },
  shipped: { label: 'shipped', tone: 'mute' }, closed: { label: 'closed', tone: 'mute' },
  missing: { label: 'missing', tone: 'bad' },
};
const FILTERS = [
  { id: '', label: 'In use' }, { id: 'stored', label: 'In a bin' }, { id: 'open', label: 'On the dock' },
  { id: 'staged', label: 'Staged to ship' }, { id: 'missing', label: 'Missing' }, { id: 'new', label: 'Not used yet' },
  { id: 'shipped,closed', label: 'Shipped and closed' },
];
const labelsUrl = (nos: string[]) => `/warehouse/tasks?labels=${encodeURIComponent(nos.join(','))}`;

/** One plate opened in the list: what is on it, what stands on it, where it has been. */
function PlateDetail({ no, p, onDone }: { no: string; p: ViewProps; onDone: () => void }) {
  const { data, error } = useData(`/plates/${encodeURIComponent(no)}`, p.version);
  const run = runner(p);
  if (!data) return <Loading error={error} />;
  const act = (path: string, done: string, reason = '') => void run(() => post(`/plates/${encodeURIComponent(no)}/${path}`, { badge: '', reason }), () => done).then(onDone);
  return (
    <div className="w-inline col">
      <div>
        <a className="w-btn" href={labelsUrl([no])} target="_blank" rel="noreferrer">Print label</a>
        {data.status === 'staged' && <button className="w-btn" onClick={() => act('ship', `${no} marked shipped`)} title="Takt does this itself once Business Central has posted the shipment">Mark shipped</button>}
        {['stored', 'staged', 'new', 'missing'].includes(data.status) && data.children.length === 0 && (
          <button className="w-btn ghost" title="Stop using this plate. What is on it stays in the bin as loose stock."
            onClick={() => window.confirm(`Close ${no}? What is on it stays in the bin as loose stock.`) && act('close', `${no} closed`, 'closed from the control tower')}>
            Close plate
          </button>
        )}
      </div>
      <table className="w-table small">
        <thead><tr><th>On this plate</th><th>Lot / serial no.</th><th>Expires</th><th className="r">Quantity</th></tr></thead>
        <tbody>
          {data.rows.map((r: Json) => (
            <tr key={`${r.item_no}|${r.lot}|${r.serial}`}>
              <td><b>{r.item_no}</b> <span className="dim">{r.description}</span></td>
              <td>{r.serial || r.lot || '—'}</td><td>{r.expiry || '—'}</td><td className="r">{num(r.qty)} {r.uom}</td>
            </tr>
          ))}
          {data.children.map((c: Json) => (
            <tr key={c.no}><td><b>{c.no}</b> <span className="dim">{c.kind} standing on it</span></td><td colSpan={2}>{c.what}</td><td className="r">{num(c.qty)}</td></tr>
          ))}
          {data.rows.length === 0 && data.children.length === 0 && <tr><td colSpan={4} className="dim">Nothing is on this plate.</td></tr>}
        </tbody>
      </table>
      <div className="dim">
        {data.events.slice(0, 8).map((e: Json) => `${e.ts.slice(5, 16).replace('T', ' ')} ${e.kind}${e.item_no ? ` ${e.item_no}` : ''}${e.qty ? ` ${num(e.qty)}` : ''}${e.bin ? ` · ${e.bin}` : ''}${e.note ? ` (${e.note})` : ''}${e.badge ? ` by ${e.badge}` : ''}`).join('  ·  ') || 'No history yet.'}
      </div>
    </div>
  );
}

/** License plates: every pallet, carton and tote Takt tracks, where they disagree with the bins,
 *  and what has not reached Business Central yet. */
export function PlatesView(p: ViewProps) {
  const [status, setStatus] = useState('');
  const [q, setQ] = useState('');
  const [open, setOpen] = useState<string | null>(null);
  const [fresh, setFresh] = useState({ kind: 'pallet', count: 10 });
  const { data, error } = useData(`/plates?status=${status}&q=${encodeURIComponent(q)}`, p.version);
  const run = runner(p);
  if (!data) return <Loading error={error} />;
  const c = data.counts;
  const blank = async () => {
    try {
      const r: Json = await post('/plates', { kind: fresh.kind, count: fresh.count });
      window.open(labelsUrl(r.plates.map((x: Json) => x.no)), '_blank');
      p.notify(`${plural(r.plates.length, 'new plate')}: ${r.plates[0].no}${r.plates.length > 1 ? ` to ${r.plates[r.plates.length - 1].no}` : ''}`);
      p.bump();
    } catch (e) {
      p.notify(e instanceof Error ? e.message : String(e), 'bad');
    }
  };
  return (
    <>
      <div className="w-tiles">
        <Tile label="In a bin" value={num(c.stored ?? 0)} sub="pallets, cartons and totes in stock" onClick={() => setStatus('stored')} />
        <Tile label="On the dock" value={num(c.open ?? 0)} sub="being filled, receipt not posted" tone={c.open ? 'warn' : undefined} onClick={() => setStatus('open')} />
        <Tile label="Staged to ship" value={num(c.staged ?? 0)} sub="picked, waiting for the truck" tone={c.staged ? 'info' : undefined} onClick={() => setStatus('staged')} />
        <Tile label="Not as the bin says" value={num(data.drift.length)} sub={data.drift.length ? 'plates hold more than the bin does' : 'plates and bins agree'} tone={data.drift.length ? 'bad' : 'ok'} />
        {data.is_bc && <Tile label="Not yet in Business Central" value={num(data.unsynced)} sub={data.sync_error ? 'the last attempt failed' : data.unsynced ? 'sent as soon as it can be' : 'mirrored'} tone={data.sync_error ? 'bad' : data.unsynced ? 'warn' : 'ok'} />}
      </div>

      {data.sync_error && <div className="w-notice">License plates could not be mirrored to Business Central: {data.sync_error}</div>}

      {data.drift.length > 0 && (
        <Section title="Plates that do not agree with their bin"
          hint="The plates in a bin hold more of an item than the bin does: the stock was moved or adjusted without the plate. Count the bin from the handheld and tick the plates that are really there; that puts both right.">
          <table className="w-table">
            <thead><tr><th>Bin</th><th>Item</th><th className="r">On plates</th><th className="r">In the bin</th><th>Plates</th><th /></tr></thead>
            <tbody>
              {data.drift.map((d: Json) => (
                <tr key={`${d.bin}|${d.item_no}`}>
                  <td><b>{d.bin || '—'}</b></td><td>{d.item_no}</td><td className="r">{num(d.on_plates)}</td><td className="r bad">{num(d.in_bin)}</td>
                  <td>{d.plates.join(', ')}</td>
                  <td className="r">{d.bin && <button className="w-btn" onClick={() => void run(() => post('/plates/count', { bin: d.bin, item_no: d.item_no }), (r) => ((r as Json).tasks ? `Count of ${d.bin} queued for the handheld` : `A count of ${d.bin} is already queued`))}>Count this bin</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}

      <Section title="License plates"
        hint={`A plate is a number on a pallet, carton or tote that knows what is on it and which bin it is in, so the whole thing is put away, moved, picked or counted with one scan. ${data.sscc ? 'Shipping plates are numbered with an SSCC.' : 'Enter a GS1 company prefix under Setup to number shipping plates with an SSCC.'}${data.is_bc ? ' Plates are mirrored to Business Central, where they can be found as "Takt License Plates".' : ''}`}
        actions={(
          <>
            <select className="w-input" style={{ width: 110 }} value={fresh.kind} onChange={(e) => setFresh({ ...fresh, kind: e.target.value })}>
              {data.kinds.map((k: string) => <option key={k} value={k}>{k}</option>)}
            </select>
            <input className="w-input" style={{ width: 64 }} type="number" min={1} max={200} value={fresh.count}
              onChange={(e) => setFresh({ ...fresh, count: Math.max(1, Math.min(200, Number(e.target.value) || 1)) })} />
            <button className="w-btn primary" onClick={() => void blank()} title="Numbers and labels for plates to stick on later; scanning one on the dock starts filling it">New labels</button>
            {data.is_bc && data.unsynced > 0 && <button className="w-btn" onClick={() => void run(() => post('/plates/sync'), (r) => { const j = r as Json; return j.error ? `Not sent: ${j.error}` : `${plural(j.sent, 'plate')} sent to Business Central`; })}>Send to Business Central</button>}
          </>
        )}>
        <div className="w-chips">
          {FILTERS.map((f) => <button key={f.id} className={status === f.id ? 'on' : ''} onClick={() => setStatus(f.id)}>{f.label}</button>)}
          <input className="w-input" placeholder="Plate, bin, item or order" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        {data.plates.length === 0 ? <Empty>No plates{status || q ? ' match' : ' yet. Create labels above, or start a pallet from Receive on the handheld'}.</Empty> : (
          <table className="w-table">
            <thead><tr><th>Plate</th><th>Kind</th><th>Status</th><th>Bin</th><th>On it</th><th className="r">Quantity</th><th>Order</th><th>Changed</th></tr></thead>
            <tbody>
              {data.plates.map((r: Json) => (
                <Fragment key={r.no}>
                  <tr className={`click ${open === r.no ? 'open' : ''}`} onClick={() => setOpen(open === r.no ? null : r.no)}>
                    <td><b>{r.no}</b>{r.sscc && <> <Pill tone="info">SSCC</Pill></>}{data.is_bc && !r.synced && <> <Pill tone="warn">not sent</Pill></>}</td>
                    <td>{r.kind}</td>
                    <td><Pill tone={STATUS[r.status]?.tone ?? 'mute'}>{STATUS[r.status]?.label ?? r.status}</Pill></td>
                    <td>{r.bin || '—'}{r.parent && <span className="dim"> on {r.parent}</span>}</td>
                    <td>{r.what}{r.item_count > 1 && <span className="dim"> ({r.items.join(', ')}{r.item_count > 3 ? '…' : ''})</span>}</td>
                    <td className="r">{num(r.qty)}</td>
                    <td>{r.document_no || '—'}</td>
                    <td className="dim">{r.updated_ts.slice(5, 16).replace('T', ' ')}</td>
                  </tr>
                  {open === r.no && <tr className="detail"><td colSpan={8}><PlateDetail no={r.no} p={p} onDone={() => setOpen(null)} /></td></tr>}
                </Fragment>
              ))}
            </tbody>
          </table>
        )}
        {data.total > data.plates.length && <div className="w-empty">Showing the first {data.plates.length} of {num(data.total)}: narrow the search.</div>}
      </Section>
    </>
  );
}
