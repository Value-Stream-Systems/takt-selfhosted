import { Fragment, useMemo, useState } from 'react';
import type { Json } from './api';
import { dayLabel, money, num, plural, post, useData } from './api';
import { Bar, Empty, Loading, Pill, Preview, Section, Tile, runner } from './ui';
import type { Tone, ViewProps } from './ui';

const STATUS: Record<string, { label: string; tone: Tone }> = {
  ready: { label: 'Ships now', tone: 'ok' },
  letdown: { label: 'After let-down', tone: 'info' },
  partial: { label: 'Partly short', tone: 'warn' },
  short: { label: 'No stock', tone: 'bad' },
};
const GROUPS = [['customer', 'Customer'], ['ship_to', 'Ship-to'], ['order', 'Order']] as const;
const SORTS = [['amount', 'Highest value'], ['ship_date', 'Earliest ship date'], ['fill', 'Best fill now'], ['orders', 'Most orders']] as const;
const COMBINE = [['ship_to', 'Same ship-to'], ['customer', 'Same customer'], ['all', 'All selected'], ['none', 'One per order']] as const;
type GroupBy = (typeof GROUPS)[number][0];
type Combine = (typeof COMBINE)[number][0];
type SortBy = (typeof SORTS)[number][0];
type Group = { key: string; label: string; sub: string; orders: Json[]; amount: number; lines: number; units: number; first: string; fill: number };

/** Released sales orders the warehouse has not been given yet: group, rank, check stock, release. */
export function ShipmentsView(p: ViewProps) {
  const { data, error } = useData('/shipments', p.version);
  const [groupBy, setGroupBy] = useState<GroupBy>('customer');
  const [sortBy, setSortBy] = useState<SortBy>('amount');
  const [only, setOnly] = useState('');
  const [combine, setCombine] = useState<Combine>('ship_to');
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(null);
  const [openOrder, setOpenOrder] = useState<string | null>(null);
  const [preview, setPreview] = useState<Json | null>(null);
  const run = runner(p);

  const groups = useMemo(() => {
    const out = new Map<string, Group>();
    for (const o of (data?.orders ?? []) as Json[]) {
      if (only && o.status !== only) continue;
      const key = groupBy === 'customer' ? o.customer_no || o.customer : groupBy === 'ship_to' ? o.ship_to : o.document_no;
      let g = out.get(key);
      if (!g) {
        g = {
          key, orders: [], amount: 0, lines: 0, units: 0, first: o.ship_date, fill: 0,
          label: groupBy === 'order' ? o.document_no : groupBy === 'ship_to' ? o.ship_to_name : o.customer,
          sub: groupBy === 'order' ? o.customer : groupBy === 'ship_to' ? [o.customer !== o.ship_to_name ? o.customer : '', o.ship_to_place].filter(Boolean).join(' · ') : '',
        };
        out.set(key, g);
      }
      g.orders.push(o);
      g.amount += o.amount;
      g.lines += o.lines;
      g.fill += o.units * o.fill_now;
      g.units += o.units;
      if (o.ship_date < g.first) g.first = o.ship_date;
    }
    const rows = [...out.values()];
    for (const g of rows) g.fill = g.units ? g.fill / g.units : 0;
    const by: Record<SortBy, (a: Group, b: Group) => number> = {
      amount: (a, b) => b.amount - a.amount,
      ship_date: (a, b) => a.first.localeCompare(b.first) || b.amount - a.amount,
      fill: (a, b) => b.fill - a.fill || b.amount - a.amount,
      orders: (a, b) => b.orders.length - a.orders.length || b.amount - a.amount,
    };
    return rows.sort(by[sortBy]);
  }, [data, groupBy, sortBy, only]);

  if (!data) return <Loading error={error} />;
  const s = data.summary;
  const shown = groups.flatMap((g) => g.orders.map((o) => o.document_no as string));
  const chosen = (data.orders as Json[]).filter((o) => picked.has(o.document_no));
  const toggle = (docs: string[], on: boolean) => {
    const next = new Set(picked);
    for (const d of docs) if (on) next.add(d); else next.delete(d);
    setPicked(next);
  };
  // which of the selected orders travel on the same warehouse shipment
  const batches = (): string[][] => {
    if (combine === 'none') return chosen.map((o) => [o.document_no]);
    if (combine === 'all') return chosen.length ? [chosen.map((o) => o.document_no)] : [];
    const by = new Map<string, string[]>();
    for (const o of chosen) {
      const key = combine === 'customer' ? o.customer_no || o.customer : o.ship_to;
      by.set(key, [...(by.get(key) ?? []), o.document_no]);
    }
    return [...by.values()];
  };
  const places = (docs: string[]) => new Set(chosen.filter((o) => docs.includes(o.document_no)).map((o) => o.ship_to)).size;
  const mixed = batches().filter((b) => places(b) > 1).length;
  const send = (execute: boolean) => post('/shipments/create', { groups: batches(), execute });
  const create = async () => {
    if (!p.isBc) {
      await run(() => send(true), (r) => `${plural((r as Json).shipments, 'warehouse shipment')} created for ${plural((r as Json).orders, 'order')}`);
      setPicked(new Set());
      return;
    }
    try {
      setPreview(await send(false));
    } catch (e) {
      p.notify(e instanceof Error ? e.message : String(e), 'bad');
    }
  };
  const mix = (orders: Json[]) => Object.keys(STATUS)
    .map((k) => [k, orders.filter((o) => o.status === k).length] as const)
    .filter(([, n]) => n > 0);

  return (
    <>
      <div className="w-tiles">
        <Tile label="Orders waiting" value={s.orders} sub={`${plural(s.customers, 'customer')} · ${plural(s.ship_tos, 'ship-to')}`} />
        <Tile label="Value waiting" value={money(s.amount)} sub={`${num(s.lines)} lines`} />
        <Tile label="Ships now" value={s.ready} tone={s.ready ? 'ok' : 'mute'} sub={`${money(s.amount_ready)} from pick bins`} />
        <Tile label="After let-down" value={s.letdown} tone={s.letdown ? 'info' : 'mute'} sub={`${money(s.amount_letdown)} · stock is in reserve`} />
        <Tile label="Short" value={s.partial + s.short} tone={s.partial + s.short ? 'warn' : 'ok'} sub={`${s.short} with nothing to ship`} />
        <Tile label="Already with the warehouse" value={s.on_shipments} sub="warehouse shipments open" />
      </div>
      <Section
        title="Orders to release to the warehouse"
        hint="Released sales orders with no warehouse shipment yet, checked against what can be picked once the shipments already out there have had theirs. Choose what to send next; Business Central creates one shipment at a time or by filter."
        actions={
          <>
            <button className="w-btn primary" disabled={chosen.length === 0} onClick={() => void create()}>
              {chosen.length ? `Create ${plural(batches().length, 'shipment')} for ${plural(chosen.length, 'order')}…` : 'Create warehouse shipments…'}
            </button>
          </>
        }
      >
        <div className="w-inline">
          <span className="dim">Group by</span>
          <div className="w-chips tight">{GROUPS.map(([k, label]) => <button key={k} className={groupBy === k ? 'on' : ''} onClick={() => { setGroupBy(k); setOpen(null); }}>{label}</button>)}</div>
          <span className="dim">Rank by</span>
          <div className="w-chips tight">{SORTS.map(([k, label]) => <button key={k} className={sortBy === k ? 'on' : ''} onClick={() => setSortBy(k)}>{label}</button>)}</div>
          <span className="dim">Show</span>
          <div className="w-chips tight">
            <button className={only === '' ? 'on' : ''} onClick={() => setOnly('')}>All</button>
            {Object.entries(STATUS).map(([k, v]) => <button key={k} className={only === k ? 'on' : ''} onClick={() => setOnly(k)}>{v.label}</button>)}
          </div>
        </div>
        <div className="w-inline">
          <span className="dim">Combine on one shipment</span>
          <div className="w-chips tight">{COMBINE.map(([k, label]) => <button key={k} className={combine === k ? 'on' : ''} onClick={() => { setCombine(k); setPreview(null); }}>{label}</button>)}</div>
          <span className="dim">
            {chosen.length === 0 ? 'Tick the orders to release.'
              : `${plural(chosen.length, 'order')} selected, ${money(chosen.reduce((a, o) => a + o.amount, 0))} → ${plural(batches().length, 'warehouse shipment')}`}
            {mixed > 0 && ` · ${mixed} going to more than one address`}
          </span>
        </div>
        {preview && (
          <Preview
            title={`${plural(preview.shipments, 'warehouse shipment')} for ${plural(preview.orders, 'order')} to create in Business Central`}
            actions={preview.actions}
            confirm="Create shipments"
            onConfirm={() => {
              void run(() => send(true), (r) => `${plural((r as Json).shipments, 'warehouse shipment')} created in Business Central`);
              setPreview(null);
              setPicked(new Set());
            }}
            onCancel={() => setPreview(null)}
          >
            {mixed > 0 && <div className="warn">{plural(mixed, 'shipment')} {mixed === 1 ? 'combines' : 'combine'} orders for more than one ship-to address. They are picked and staged together; Business Central still posts a separate sales shipment for each order.</div>}
            <div className="dim">The orders then appear under Orders and Waves. No pick is created yet: stock still in reserve is brought down first.</div>
          </Preview>
        )}
        {groups.length === 0 ? <Empty>{s.orders ? 'No orders match.' : 'Every released order is already on a warehouse shipment.'}</Empty> : (
          <table className="w-table">
            <thead>
              <tr>
                <th><input type="checkbox" checked={shown.length > 0 && shown.every((d) => picked.has(d))} onChange={(e) => toggle(shown, e.target.checked)} title="Select all shown" /></th>
                <th>{GROUPS.find(([k]) => k === groupBy)?.[1]}</th><th className="r">Orders</th><th className="r">Lines</th>
                <th className="r">Value</th><th>Earliest ship</th><th>Stock</th><th>Fill now</th>
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => {
                const docs = g.orders.map((o) => o.document_no as string);
                const all = docs.every((d) => picked.has(d));
                return (
                  <Fragment key={g.key}>
                    <tr className={`click ${open === g.key ? 'open' : ''}`} onClick={() => setOpen(open === g.key ? null : g.key)}>
                      <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={all} onChange={(e) => toggle(docs, e.target.checked)} /></td>
                      <td><b>{g.label}</b>{g.sub && <div className="dim">{g.sub}</div>}</td>
                      <td className="r">{g.orders.length}</td><td className="r">{num(g.lines)}</td>
                      <td className="r"><b>{money(g.amount)}</b></td>
                      <td>{dayLabel(g.first, p.today)}</td>
                      <td>{mix(g.orders).map(([k, n]) => <Pill key={k} tone={STATUS[k].tone}>{n} {STATUS[k].label.toLowerCase()}</Pill>)}</td>
                      <td><Bar value={g.fill} tone={g.fill >= 99.5 ? 'ok' : g.fill > 0 ? 'warn' : 'bad'} /> <span className="dim">{num(g.fill)}%</span></td>
                    </tr>
                    {open === g.key && g.orders.map((o) => (
                      <Fragment key={o.document_no}>
                        <tr className="sub click" onClick={() => setOpenOrder(openOrder === o.document_no ? null : o.document_no)}>
                          <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={picked.has(o.document_no)} onChange={(e) => toggle([o.document_no], e.target.checked)} /></td>
                          <td>{o.document_no}{o.external_no && <span className="dim"> · {o.external_no}</span>}
                            <div className="dim">{groupBy === 'ship_to' ? o.customer : [o.ship_to_name, o.ship_to_place].filter(Boolean).join(' · ')}</div></td>
                          <td /><td className="r">{o.lines}</td><td className="r">{money(o.amount)}</td>
                          <td>{dayLabel(o.ship_date, p.today)}{o.ship_complete && <span className="w-tag">ships complete</span>}</td>
                          <td><Pill tone={STATUS[o.status].tone}>{STATUS[o.status].label}</Pill></td>
                          <td><span className="dim">{o.fill_now}% now{o.fill_after_letdown > o.fill_now ? ` · ${o.fill_after_letdown}% after let-down` : ''}</span></td>
                        </tr>
                        {openOrder === o.document_no && o.detail.map((d: Json) => (
                          <tr key={d.line_no} className="sub">
                            <td /><td colSpan={3}><span className="dim">{d.item_no}</span> {d.description}</td>
                            <td className="r">{money(d.amount)}</td>
                            <td className="r">{num(d.qty)}</td>
                            <td colSpan={2} className="dim">
                              {d.now > 0 && `${num(d.now)} now`}{d.after_letdown > 0 && `${d.now > 0 ? ' · ' : ''}${num(d.after_letdown)} after let-down`}{d.short > 0 && `${d.now + d.after_letdown > 0 ? ' · ' : ''}${num(d.short)} short`}
                              {d.reason && <div>{d.reason}</div>}
                            </td>
                          </tr>
                        ))}
                      </Fragment>
                    ))}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        )}
      </Section>
    </>
  );
}

/** Sandbox only: clear open picks and warehouse shipments so the same orders can be planned again. */
export function SandboxTools(p: ViewProps) {
  const [ask, setAsk] = useState<Json | null>(null);
  const [busy, setBusy] = useState('');
  const [done, setDone] = useState<Json | null>(null);

  const look = async (what: string) => {
    setDone(null);
    try {
      setAsk(await post('/sandbox/clear', { what, execute: false }));
    } catch (e) {
      p.notify(e instanceof Error ? e.message : String(e), 'bad');
    }
  };
  const clear = async (what: string) => {
    setAsk(null);
    const total = { what, deleted: 0, failed: 0, reasons: {} as Record<string, number> };
    const skip: string[] = [];
    try {
      for (;;) {
        setBusy(`Deleting ${what}… ${total.deleted} done`);
        const r: Json = await post('/sandbox/clear', { what, execute: true, limit: 20, skip });
        total.deleted += r.deleted;
        total.failed += r.failed;
        skip.push(...r.failed_nos);
        for (const [k, n] of Object.entries(r.reasons as Record<string, number>)) total.reasons[k] = (total.reasons[k] ?? 0) + n;
        if (r.remaining <= 0) break;
      }
      p.notify(`${total.deleted} ${what} deleted in the sandbox${total.failed ? `, ${total.failed} left alone` : ''}`);
    } catch (e) {
      p.notify(e instanceof Error ? e.message : String(e), 'bad');
    }
    setBusy('');
    setDone(total);
    p.bump();
  };

  return (
    <Section
      title="Sandbox utilities"
      hint="This Business Central environment is a sandbox. Clear the open picks, then the warehouse shipments, to plan the same orders again from scratch. Shipments with anything picked or shipped are left alone. Business Central refuses both actions outside a sandbox."
      actions={
        <>
          <button className="w-btn" disabled={!!busy} onClick={() => void look('picks')}>Clear open picks…</button>
          <button className="w-btn" disabled={!!busy} onClick={() => void look('shipments')}>Clear warehouse shipments…</button>
        </>
      }
    >
      {ask && (
        <Preview
          title={`${num(ask.found)} ${ask.what === 'picks' ? 'open picks' : 'warehouse shipments'} to delete in Business Central`}
          actions={ask.found ? [{ detail: `${ask.sample.join(', ')}${ask.found > ask.sample.length ? ` and ${ask.found - ask.sample.length} more` : ''}` }] : []}
          confirm={`Delete ${num(ask.found)} ${ask.what}`}
          onConfirm={() => void clear(ask.what)}
          onCancel={() => setAsk(null)}
        >
          <div className="warn">This cannot be undone. {ask.what === 'picks' ? 'What the picks had reserved becomes free again.' : 'Their sales orders go back to waiting for a warehouse shipment.'}</div>
        </Preview>
      )}
      {busy && <div className="w-inline">{busy}</div>}
      {done && (
        <div className="w-inline col">
          <b>{num(done.deleted)} {done.what} deleted{done.failed ? `, ${num(done.failed)} left alone` : ''}</b>
          {Object.entries(done.reasons as Record<string, number>).map(([why, n]) => <div key={why} className="dim">{n} × {why}</div>)}
        </div>
      )}
      {!ask && !busy && !done && <Empty>Nothing running.</Empty>}
    </Section>
  );
}


// ---- Receiving: what the dock has counted, waiting to be posted -----------------------------

export function ReceivingPanel(p: ViewProps) {
  const { data } = useData('/receiving', p.version);
  const [preview, setPreview] = useState<Json | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const run = runner(p);
  if (!data) return null;
  const waiting: Json[] = data.waiting;
  const send = (execute: boolean) => post('/receiving/post', { execute });
  const posted = (r: unknown) => {
    const j = r as Json;
    return `${plural(j.documents, 'receipt')} posted${j.tasks ? `, ${plural(j.tasks, 'put-away task')} on the floor` : ''}`;
  };
  const post_ = async () => {
    if (!p.isBc) return run(() => send(true), posted);
    try {
      setPreview(await send(false));
    } catch (e) {
      p.notify(e instanceof Error ? e.message : String(e), 'bad');
    }
  };
  return (
    <Section
      title="Counted on the dock"
      hint={`Deliveries are counted on the handheld under Receive, against the purchase order, the transfer order or the sales return they belong to. Nothing reaches ${p.isBc ? 'Business Central' : 'stock'} until the receipt is posted here; ${p.isBc ? 'Business Central then creates the put-aways' : 'the put-aways are then queued'}. ${plural(data.documents.length, 'order')} ${data.documents.length === 1 ? 'has' : 'have'} something to receive.`}
      actions={waiting.length > 0 && <button className="w-btn primary" onClick={() => void post_()}>{p.isBc ? 'Post receipts in Business Central…' : 'Post receipts'}</button>}
    >
      {preview && (
        <Preview
          title={`${plural(preview.actions.length, 'receipt')} to post in Business Central`}
          actions={preview.actions}
          confirm="Post receipts"
          onConfirm={() => { void run(() => send(true), posted); setPreview(null); }}
          onCancel={() => setPreview(null)}
        >
          <div className="dim">Posting a receipt adds the stock to the receiving bin and cannot be undone from here. Where the dock scanned a lot or serial number the order did not expect, the number scanned is what is posted.</div>
        </Preview>
      )}
      {waiting.length === 0 ? <Empty>Nothing counted is waiting to be posted.</Empty> : (
        <table className="w-table">
          <thead><tr><th>Order</th><th>From</th><th>Warehouse receipt</th><th className="r">Lines counted</th><th className="r">Units</th><th>Lots and serial numbers</th></tr></thead>
          <tbody>
            {waiting.map((d) => { const id = `${d.source}:${d.document_no}`; return (
              <Fragment key={id}>
                <tr className={`click ${open === id ? 'open' : ''}`} onClick={() => setOpen(open === id ? null : id)}>
                  <td><b>{d.document_no}</b> <span className="dim">{d.source_label}</span></td><td>{d.vendor || '—'}</td>
                  <td>{d.receipt_no || <span className="dim">created when posted</span>}</td>
                  <td className="r">{d.lines.length}</td><td className="r">{num(d.qty)}</td>
                  <td>{d.lines.flatMap((ln: Json) => ln.tracking).length || '—'}{d.notes.length > 0 && <> <span className="w-pill t-warn" title={d.notes.join('\n')}>{plural(d.notes.length, 'line')} not as expected</span></>}</td>
                </tr>
                {open === id && d.notes.map((n: string) => (
                  <tr key={n} className="sub"><td /><td colSpan={5}><span className="w-pill t-warn">not as expected</span> {n}</td></tr>
                ))}
                {open === id && d.lines.map((ln: Json) => (
                  <tr key={ln.line_no} className="sub">
                    <td /><td colSpan={2}><b>{ln.item_no}</b></td><td /><td className="r">{num(ln.qty)}</td>
                    <td>{ln.tracking.map((t: Json) => `${t.serial ? `serial ${t.serial}` : `lot ${t.lot}`}${t.serial ? '' : ` × ${num(t.qtyBase)}`}${t.expiry ? ` (exp ${t.expiry})` : ''}`).join(' · ') || '—'}</td>
                  </tr>
                ))}
              </Fragment>
            ); })}
          </tbody>
        </table>
      )}
    </Section>
  );
}
