import { useCallback, useEffect, useRef, useState } from 'react';
import type { Json } from './api';
import { api, authApi, configureApi, hhmm, num, packOf, parseScan, plateNo, post } from './api';
import { BADGE_KEY, SESSION_KEY, TOKEN_KEY, deviceHeaders, deviceToken } from './device';

const KIND: Record<string, { label: string; verb: string }> = {
  pick: { label: 'Pick', verb: 'Pick' },
  putaway: { label: 'Put-away', verb: 'Take' },
  replen: { label: 'Replenish', verb: 'Take' },
  move: { label: 'Re-slot', verb: 'Take' },
  count: { label: 'Count', verb: 'Count' },
};

type Step = 'from' | 'track' | 'to' | 'qty';
/** One part of a task as it was really done: quantity in base units, where from, which lot. */
type Part = { qty: number; bin: string; to_bin: string; lot: string; serial: string; uom: string; plate?: string };
const NO_HINTS: Json = { plates: [], whole: [], putaway: null };
const PLATE: Record<string, string> = {
  new: 'not used yet', open: 'on the dock, not received yet', stored: 'in a bin', staged: 'staged for shipping',
  shipped: 'shipped', closed: 'closed', missing: 'missing',
};

const MOVES = ['putaway', 'replen', 'move'];
const same = (a: unknown, b: unknown) => String(a ?? '').trim().toUpperCase() === String(b ?? '').trim().toUpperCase();
const afterTrack = (t: Json): Step => (MOVES.includes(t.kind) && t.to_bin ? 'to' : 'qty');
const afterFrom = (t: Json): Step => (t.tracking && t.kind !== 'count' ? 'track' : afterTrack(t));
const shortDate = (iso: string) => (iso ? new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '');

/** A scanned pairing QR is "takt://pair?u=…&c=CODE"; a typed code is just the code. */
function pairingCode(text: string): string {
  const m = /[?&]c=([^&]+)/.exec(text);
  return (m ? decodeURIComponent(m[1]) : text).trim();
}

/** Handheld task app: one task at a time, confirmed by scanning the bin.
 *  Scans arrive from the Android app, or as keystrokes from a keyboard-wedge scanner. */
export default function TaskApp() {
  const [auth, setAuth] = useState<'unknown' | 'off' | 'entra'>('unknown');
  const [paired, setPaired] = useState(() => !!deviceToken());
  const [badge, setBadge] = useState(() => sessionStorage.getItem(BADGE_KEY) ?? '');
  const [pinFor, setPinFor] = useState<Json | null>(null);
  const [me, setMe] = useState<Json | null>(null);
  const [workers, setWorkers] = useState<Json[]>([]);
  const [task, setTask] = useState<Json | null>(null);
  const [remaining, setRemaining] = useState(0);
  const [walkLeft, setWalkLeft] = useState(0);
  const [step, setStep] = useState<Step>('from');
  const [scan, setScan] = useState('');
  const [qty, setQty] = useState('');
  const [src, setSrc] = useState<Json | null>(null); // the bin this part is taken from: free stock, units, lots
  const [parts, setParts] = useState<Part[]>([]); // parts of this task already taken
  const [lot, setLot] = useState(''); // scanned for this part
  const [serial, setSerial] = useState('');
  const [toBin, setToBin] = useState('');
  const [unit, setUnit] = useState<Json | null>(null); // the unit this part is counted in, when the worker chose
  const [again, setAgain] = useState(''); // another bin scanned once: scanning it again means it
  const [looking, setLooking] = useState(false); // the look-up screen is open
  const [found, setFound] = useState<Json | null>(null);
  const [receiving, setReceiving] = useState(false); // the receiving screen is open
  const [orders, setOrders] = useState<Json[]>([]); // purchase orders, transfers and returns with something to receive
  const [warned, setWarned] = useState(''); // the lot or serial number the worker was told the order does not expect
  const [order, setOrder] = useState<Json | null>(null); // the one being counted
  const [row, setRow] = useState<Json | null>(null); // the line being counted
  const [got, setGot] = useState({ qty: '', per: 1, lot: '', expiry: '' });
  const [tally, setTally] = useState<{ lot: string; serial: string; qty: number }[]>([]); // a count of a tracked item
  const [plate, setPlate] = useState(''); // the pallet this part is taken off, when one was scanned
  const [into, setInto] = useState<Record<string, string>>({}); // order -> the shipping plate its picks go into
  const [seen, setSeen] = useState<string[]>([]); // a count: the plates found in the bin
  const [onPlate, setOnPlate] = useState(''); // receiving: the pallet the next count goes onto
  const [moving, setMoving] = useState<'' | 'move' | 'nest'>(''); // look-up: the plate shown waits for a bin, or a plate to stand on
  const lastBin = useRef('');
  const [error, setError] = useState('');
  const [flash, setFlash] = useState('');
  const [loading, setLoading] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const onScan = useRef<(text: string) => void>(() => undefined);

  const fail = (e: unknown) => setError(e instanceof Error ? e.message : String(e));

  const dropWorker = useCallback(() => {
    sessionStorage.removeItem(BADGE_KEY);
    sessionStorage.removeItem(SESSION_KEY);
    setBadge('');
    setMe(null);
    setTask(null);
    setPinFor(null);
  }, []);

  useEffect(() => {
    configureApi({
      headers: deviceHeaders,
      onUnauthorized: (detail) => {
        if (detail.includes('badge and PIN')) {
          dropWorker(); // the worker session ended; the scanner is still paired
          return;
        }
        if (detail === 'Sign in required') {
          dropWorker(); // this scanner is not paired any more (revoked, or never was)
          localStorage.removeItem(TOKEN_KEY);
          setPaired(false);
          window.TaktNative?.unpair();
        }
      },
    });
    authApi('/status').then((s) => setAuth(s.auth)).catch(fail);
    window.taktScan = (text: string) => onScan.current(text);
    return () => {
      window.taktScan = undefined;
    };
  }, [dropWorker]);

  const needsDevice = auth === 'entra';
  const ready = auth === 'off' || (needsDevice && paired);

  const loadNext = useCallback(async (who: string) => {
    setLoading(true);
    try {
      const [n, w] = await Promise.all([
        api(`/tasks/next?badge=${encodeURIComponent(who)}`),
        api(`/workers/${encodeURIComponent(who)}`),
      ]);
      setMe(w);
      setRemaining(n.remaining);
      setWalkLeft(n.walk_remaining ?? 0);
      setTask((prev: Json | null) => {
        if (n.task && prev?.id !== n.task.id) {
          // still standing at the bin of the pick just confirmed: no need to scan it again
          setStep(n.task.kind === 'pick' && lastBin.current === n.task.from_bin ? afterFrom(n.task) : 'from');
          setScan('');
          setQty(n.task.kind === 'count' ? '' : String(n.task.qty / packOf(n.task)));
          setSrc(n.task.source ?? null);
          setParts([]);
          setLot('');
          setSerial('');
          setToBin(n.task.to_bin ?? '');
          setUnit(null);
          setAgain('');
          setTally([]);
          setPlate('');
          setSeen([]);
          setError('');
          if (n.task.status === 'open') void post(`/tasks/${n.task.id}/start`, { badge: who }).catch(() => undefined);
        }
        return n.task;
      });
    } catch (e) {
      fail(e);
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    if (ready && !badge) void api('/workers').then(setWorkers).catch(() => undefined);
  }, [ready, badge]);
  useEffect(() => {
    if (ready && badge) void loadNext(badge);
  }, [ready, badge, loadNext]);
  // idle handhelds pick up new work on their own
  useEffect(() => {
    if (!ready || !badge || task) return;
    const t = window.setInterval(() => void loadNext(badge), 15_000);
    return () => window.clearInterval(t);
  }, [ready, badge, task, loadNext]);
  useEffect(() => {
    // In the Android app scans arrive without a focused field, so only fields that are
    // typed into (PIN, quantity) take focus; otherwise the keyboard would cover the task.
    const typed = !!pinFor || (!looking && !receiving && !!task && step === 'qty' && !(task.kind === 'count' && task.tracking));
    if (window.TaktNative && !typed) (document.activeElement as HTMLElement | null)?.blur();
    else input.current?.focus();
  }, [task, step, pinFor, paired, auth, looking, found, receiving, order, row]);
  useEffect(() => {
    if (!flash) return;
    const t = window.setTimeout(() => setFlash(''), 2600);
    return () => window.clearTimeout(t);
  }, [flash]);

  // ---- pairing (browser only; the Android app pairs before it opens this page) ----
  const pair = async (text: string) => {
    const code = pairingCode(text);
    if (!code) return;
    try {
      const d = await authApi('/devices/pair', {
        method: 'POST',
        body: JSON.stringify({ code, name: `Browser ${new Date().toLocaleDateString()}`, platform: 'Browser' }),
      });
      localStorage.setItem(TOKEN_KEY, d.token);
      setError('');
      setPaired(true);
    } catch (e) {
      fail(e);
    }
    setScan('');
  };

  // ---- worker sign-in ----
  const chooseBadge = async (value: string) => {
    const b = value.trim();
    if (!b) return;
    setError('');
    if (needsDevice) {
      setPinFor(workers.find((w) => w.badge === b) ?? { badge: b, name: `Badge ${b}` });
      setScan('');
      return;
    }
    try {
      await api(`/workers/${encodeURIComponent(b)}`);
      sessionStorage.setItem(BADGE_KEY, b);
      setBadge(b);
    } catch (e) {
      fail(e);
    }
    setScan('');
  };
  const submitPin = async (pin: string) => {
    if (!pinFor) return;
    try {
      const r = await authApi('/worker/login', { method: 'POST', body: JSON.stringify({ badge: pinFor.badge, pin }) });
      sessionStorage.setItem(SESSION_KEY, r.session);
      sessionStorage.setItem(BADGE_KEY, r.worker.badge);
      setError('');
      setPinFor(null);
      setBadge(r.worker.badge);
    } catch (e) {
      fail(e);
    }
    setScan('');
  };
  const signOut = () => {
    if (needsDevice) void authApi('/worker/logout', { method: 'POST' }).catch(() => undefined);
    dropWorker();
  };

  const isMove = task && MOVES.includes(task.kind);
  const isCount = task?.kind === 'count';
  const bySerial = !!task?.tracking?.includes('serial');
  const elsewhere = !!task && !isCount; // the rest of a task can come from, or go to, another bin
  const taken = parts.reduce((a, p) => a + p.qty, 0);
  const left = task ? task.qty - taken : 0; // base units still to confirm
  const here: string = src?.bin ?? task?.from_bin ?? '';
  // Stock held in cases is shown and confirmed in cases; Takt keeps the pieces
  const pack: number = unit ? unit.per : packOf(task ? { ...task, qty: left } : null);
  const unitName: string = unit ? unit.uom : task ? (pack > 1 ? task.pack_uom : task.uom) || '' : '';
  const planned = task ? left / pack : 0;
  const expected = step === 'to' ? toBin : here;
  // the lot Business Central put on the line holds for the first part taken from its own bin
  const lineLot: string = task && parts.length === 0 && src?.own !== false ? (bySerial ? task.serial_no : task.lot_no) || '' : '';
  const scanned = bySerial ? serial : lot;
  const lotRow = (src?.lots ?? []).find((r: Json) => same(bySerial ? r.serial : r.lot, scanned || lineLot));
  const tracks = bySerial ? 'serial' : 'lot';
  // pallets: the ones in this bin that hold the item, whole ones elsewhere, the one a put-away arrived on
  const hints: Json = task?.plate_hints ?? NO_HINTS;
  const intoPlate: string = task?.kind === 'pick' ? into[task.document_no] ?? '' : '';
  const byPlate = isCount && (hints.plates.length > 0 || seen.length > 0); // a count that names the pallets it saw
  const who = `badge=${encodeURIComponent(badge)}`;

  const next = (to: Step, n = left, u: Json | null = unit) => {
    setError('');
    setAgain('');
    setScan('');
    // a count starts blank: the worker says what is there, without a number to agree with
    setQty(isCount ? '' : bySerial ? '1' : String(n / (u ? u.per : packOf(task ? { ...task, qty: n } : null))));
    setStep(to);
  };

  /** Take this part from another bin: Takt says how much is free there, in which units and lots.
   *  off: the pallet in that bin it comes off, when a plate was scanned instead of the bin. */
  const takeFrom = async (code: string, off = '', n = left) => {
    if (!task) return;
    try {
      const s: Json = await api(`/tasks/${task.id}/source?bin=${encodeURIComponent(code)}&${who}`);
      const u = !s.own && s.units.length > 0 && !off ? s.units[0] : null;
      setSrc(s);
      setUnit(u);
      setLot('');
      setSerial('');
      setPlate(off);
      next(afterFrom(task), Math.min(n, left), u);
    } catch (e) {
      fail(e);
      setScan('');
    }
  };
  const toggleSeen = (no: string) => setSeen((was) => (was.some((p) => same(p, no)) ? was.filter((p) => !same(p, no)) : [...was, no]));

  const submitTrack = (value: string) => {
    if (!task) return;
    const read = parseScan(value);
    const code = ((bySerial ? read.serial : read.lot) ?? read.raw).toUpperCase();
    setScan('');
    if (!code) {
      setError(`Scan the ${tracks} number`);
      return;
    }
    const rows: Json[] = src?.lots ?? [];
    const row = rows.find((r) => same(bySerial ? r.serial : r.lot, code));
    if (!row && rows.length > 0 && (src?.lots_total ?? rows.length) <= rows.length) {
      setError(`${bySerial ? 'Serial' : 'Lot'} ${code} is not in ${here}.`);
      return;
    }
    if (row?.blocked) {
      setError(`${bySerial ? 'Serial' : 'Lot'} ${code} is blocked in Business Central.`);
      return;
    }
    if (bySerial) {
      setSerial(code);
      setLot(String(row?.lot ?? read.lot ?? '').toUpperCase());
    } else setLot(code);
    next(afterTrack(task));
  };

  const submitScan = (value: string) => {
    if (!task) return;
    const v = value.trim();
    if (step === 'track') {
      submitTrack(v);
      return;
    }
    if (step === 'from') {
      // a pallet scanned instead of the bin: it says where the worker is and what the stock comes off
      const no = plateNo(v);
      const mine = hints.plates.find((p: Json) => same(p.no, no));
      const far = hints.whole.find((p: Json) => same(p.no, no));
      if (mine && isCount) {
        setSeen([mine.no]);
        next('qty');
        return;
      }
      if (mine && parts.length === 0) {
        setPlate(mine.no);
        next(afterFrom(task), Math.min(left, mine.qty));
        return;
      }
      if (mine || far) {
        void takeFrom(mine ? task.from_bin : far.bin, (mine ?? far).no, (mine ?? far).qty);
        return;
      }
    }
    if (step === 'from' && parts.length > 0) {
      void takeFrom(v); // the rest of the task: any bin that holds the item
      return;
    }
    if (step === 'to' && !toBin) { // the rest of a put-away: wherever the worker puts it
      if (v) {
        setToBin(v.toUpperCase());
        next('qty');
      }
      return;
    }
    if (same(v, expected)) {
      next(step === 'from' ? afterFrom(task) : 'qty');
      return;
    }
    // another bin: scanning it a second time says it was meant
    const may = v !== '' && (step === 'to' ? isMove : elsewhere && task.kind !== 'putaway');
    if (may && same(v, again)) {
      if (step === 'to') {
        setToBin(v.toUpperCase());
        next('qty');
      } else void takeFrom(v);
      return;
    }
    setAgain(may ? v : '');
    setError(`Wrong bin: ${v || 'nothing scanned'}. Go to ${expected}`
      + (may ? ` — or scan ${v.toUpperCase()} again to ${step === 'to' ? 'place it there' : 'take it from there'} instead.` : '.'));
    setScan('');
  };

  /** Look-up: what is in a bin, where an item or a lot is, what is on a pallet. */
  const find = async (text: string) => {
    const read = parseScan(text);
    const code = (read.lot ?? read.serial ?? read.raw).trim();
    setScan('');
    if (!code) return;
    if (moving && found?.kind === 'plate') {
      await (moving === 'move' ? movePlate(found.no, code) : nestPlate(found.no, code));
      return;
    }
    try {
      setFound(await api(`/inquiry?code=${encodeURIComponent(code)}&${who}`));
      setError('');
    } catch (e) {
      setFound(null);
      fail(e);
    }
  };
  const look = (open: boolean) => {
    setLooking(open);
    setReceiving(false);
    setFound(null);
    setMoving('');
    setScan('');
    setError('');
  };
  /** A pallet and everything on it goes to another bin: the plate was scanned, now the bin is. */
  const movePlate = async (no: string, bin: string) => {
    try {
      const r: Json = await post(`/plates/${encodeURIComponent(no)}/move`, { badge, to_bin: bin });
      setMoving('');
      setFound(null);
      setLooking(false);
      setFlash(`${no} is in ${r.to_bin}${r.broken_down ? ': broken down into the pick bin' : ''} · ${r.tasks} line${r.tasks === 1 ? '' : 's'} moved`);
      setError('');
      setTask(null);
      await loadNext(badge);
    } catch (e) {
      fail(e);
    }
  };
  const nestPlate = async (no: string, parent: string) => {
    try {
      setFound({ ...(await post(`/plates/${encodeURIComponent(no)}/nest`, { badge, parent: plateNo(parent) })) });
      setMoving('');
      setError('');
    } catch (e) {
      fail(e);
    }
  };
  /** Straight from a put-away task to moving the pallet its stock arrived on. */
  const putAwayPlate = async (no: string) => {
    setLooking(true);
    setReceiving(false);
    setScan('');
    setError('');
    try {
      setFound(await api(`/inquiry?code=${encodeURIComponent(no)}&${who}`));
      setMoving('move');
    } catch (e) {
      fail(e);
    }
  };
  /** The shipping plate the picks of this order go into: an empty one, or one already started for it. */
  const pickInto = async (code: string) => {
    if (!task || !code) return;
    try {
      const p: Json = await api(`/plates/${encodeURIComponent(code)}?${who}`);
      if (p.status !== 'new' && !(p.status === 'staged' && (!p.document_no || p.document_no === task.document_no))) {
        setError(p.status === 'staged' ? `Plate ${p.no} is for order ${p.document_no}.` : `Plate ${p.no} is ${PLATE[p.status] ?? p.status}: pick into an empty plate.`);
        return;
      }
      setInto({ ...into, [task.document_no]: p.no });
      setError('');
      setFlash(`Picking ${task.document_no} into ${p.plate_kind} ${p.no}`);
    } catch (e) {
      fail(e);
    }
  };
  const newInto = async (kind: string) => {
    if (!task) return;
    try {
      const r: Json = await post('/plates', { badge, kind, document_no: task.document_no, shipping: true });
      setInto({ ...into, [task.document_no]: r.plates[0].no });
      setFlash(`New ${kind} ${r.plates[0].no}: put its label on`);
      setError('');
    } catch (e) {
      fail(e);
    }
  };

  // ---- receiving: count a delivery against its order. The supervisor posts it. ----
  const receive = async (open: boolean) => {
    setReceiving(open);
    setLooking(false);
    setOrder(null);
    setRow(null);
    setScan('');
    setError('');
    setWarned('');
    setOnPlate('');
    if (open) {
      try {
        setOrders((await api(`/receiving?${who}`)).documents);
      } catch (e) {
        fail(e);
      }
    }
  };
  // two kinds of document can share a number: the kind travels with every call
  const orderPath = (no: string, source = '', tail = '') =>
    `/receiving/${encodeURIComponent(no.trim())}${tail}?${who}${source ? `&source=${source}` : ''}`;
  const openOrder = async (no: string, source = '') => {
    setScan('');
    if (!no.trim()) return;
    try {
      setOrder(await api(orderPath(no, source)));
      setRow(null);
      setError('');
    } catch (e) {
      fail(e);
    }
  };
  const openRow = (r: Json) => {
    const per = r.pack_qty > 1 && r.remaining % r.pack_qty === 0 ? r.pack_qty : 1;
    setRow(r);
    setGot({ qty: r.tracking.includes('serial') ? '1' : String(r.remaining / per), per, lot: '', expiry: '' });
    setScan('');
    setError('');
    setWarned('');
  };
  /** The number Business Central already has on the line, when this is one of them. */
  const expectedLot = (r: Json, lot: string, serial: string): Json | undefined =>
    r.expected_lots.find((e: Json) => same(e.lot, lot) && same(e.serial, serial));
  const said = (lot: string, serial: string) => (serial ? `Serial ${serial}` : `Lot ${lot}`);
  /** Expected numbers that have not been counted in full yet. */
  const toCome = (r: Json): Json[] => r.expected_lots.filter((e: Json) => e.counted < e.qty);
  /** A lot the order expects: take it, with what is still to come of it. */
  const takeExpected = (e: Json) => {
    if (!row || e.serial) return;
    const left = Math.min(row.remaining, Math.max(e.qty - e.counted, 0)) || row.remaining;
    const per = got.per > 1 && left % got.per === 0 ? got.per : 1;
    setGot({ qty: String(left / per), per, lot: e.lot, expiry: e.expiry || '' });
    setError('');
    setWarned('');
  };
  const saveCount = async (serial = '') => {
    if (!order || !row) return;
    const n = serial ? 1 : Number(got.qty);
    if (!serial && (got.qty === '' || Number.isNaN(n) || n <= 0)) {
      setError('Enter a quantity');
      return;
    }
    // a number the order does not expect is taken only when the worker says so a second time
    const lot = row.tracking.includes('lot') ? got.lot.trim().toUpperCase() : '';
    const other = row.expected_lots.length > 0 && !!(lot || serial) && !expectedLot(row, lot, serial);
    if (other && !row.lots_fixed && warned !== `${lot}|${serial}`) {
      setWarned(`${lot}|${serial}`);
      setError(`${said(lot, serial)} is not what this order expects. ${serial ? 'Scan it again' : 'Save again'} to receive it instead.`);
      setScan('');
      return;
    }
    try {
      const fresh: Json = await post(orderPath(order.document_no, order.source, '/count'), {
        badge, line_no: row.line_no, qty: serial ? 1 : n * got.per, lot: got.lot, serial, expiry: got.expiry, other_lot: other,
        plate: onPlate,
      });
      setOrder(fresh);
      setError('');
      setWarned('');
      const now = fresh.rows.find((r: Json) => r.line_no === row.line_no);
      // serial numbers are scanned one after another on the same line
      if (serial && now && now.remaining > 0) setRow(now);
      else {
        setRow(null);
        setFlash(`Counted ${num(n)} ${got.per > 1 ? row.pack_uom : row.uom} × ${row.item_no}`);
      }
    } catch (e) {
      fail(e);
    }
    setScan('');
  };
  const uncount = async (id: string) => {
    if (!order) return;
    try {
      await api(`/receiving/count/${id}?${who}`, { method: 'DELETE' });
      const fresh: Json = await api(orderPath(order.document_no, order.source));
      setOrder(fresh);
      if (row) setRow(fresh.rows.find((r: Json) => r.line_no === row.line_no) ?? null);
    } catch (e) {
      fail(e);
    }
  };
  /** A scan while receiving: an order number, then an item on it, then its lot or serial numbers. */
  const receiveScan = (text: string) => {
    const read = parseScan(text);
    setScan('');
    if (!order) {
      void openOrder(read.raw);
      return;
    }
    if (!row) {
      const hit = order.rows.find((r: Json) => same(r.item_no, read.raw) && r.remaining > 0)
        ?? order.rows.find((r: Json) => same(r.item_no, read.raw));
      if (hit) openRow(hit);
      else void ontoPlate(read.raw, `${read.raw || 'That'} is not on order ${order.document_no}.`);
      return;
    }
    if (row.tracking.includes('serial')) void saveCount((read.serial ?? read.raw).toUpperCase());
    else if (row.tracking.includes('lot')) {
      const lot = (read.lot ?? read.raw).toUpperCase();
      const known = expectedLot(row, lot, '');
      if (known) {
        takeExpected(known);
        return;
      }
      setGot({ ...got, lot, expiry: read.expiry ?? got.expiry });
      if (row.expected_lots.length === 0) setError('');
      else if (row.lots_fixed) setError(`Lot ${lot} was not shipped on this transfer.`);
      else {
        // the scan is the first say-so; saving the count is the second
        setWarned(`${lot}|`);
        setError(`Lot ${lot} is not what this order expects. Save the count to receive it instead, or scan the right lot.`);
      }
    }
  };
  /** A pallet label scanned on the dock: the counts that follow go onto it. */
  const ontoPlate = async (code: string, otherwise: string) => {
    try {
      const p: Json = await api(`/plates/${encodeURIComponent(code)}?${who}`);
      if (p.status === 'new' || (p.status === 'open' && order && p.document_no === order.document_no)) {
        setOnPlate(p.no);
        setError('');
        setFlash(`Counting onto ${p.plate_kind} ${p.no}`);
      } else setError(`Plate ${p.no} is ${PLATE[p.status] ?? p.status}${p.document_no ? ` (${p.document_no})` : ''}: receive onto a new plate.`);
    } catch {
      setError(otherwise);
    }
  };
  const newPallet = async () => {
    try {
      const r: Json = await post('/plates', { badge, kind: 'pallet' });
      setOnPlate(r.plates[0].no);
      setFlash(`New pallet ${r.plates[0].no}: put its label on`);
      setError('');
    } catch (e) {
      fail(e);
    }
  };
  const asUnits = (r: Json, qty: number) => (r.pack_qty > 1 && qty % r.pack_qty === 0
    ? `${num(qty / r.pack_qty)} ${r.pack_uom}` : `${num(qty)} ${r.uom}`);
  const held = (r: Json) => (r.pack_qty > 1
    ? `${num(r.packs)} ${r.pack_uom}${r.loose > 0 ? ` + ${num(r.loose)} ${r.uom}` : ''}`
    : `${num(r.qty)} ${r.uom}`);

  // where a scan from the Android app goes, depending on what is on screen
  onScan.current = (text: string) => {
    if (auth === 'unknown') return;
    if (needsDevice && !paired) void pair(text);
    else if (!badge && !pinFor) void chooseBadge(text);
    else if (receiving) receiveScan(text);
    else if (looking) void find(text);
    else if (task && step !== 'qty') submitScan(text);
    else if (task && task.kind === 'count') countScan(text);
    else if (task && task.kind === 'pick') void pickInto(plateNo(text));
  };

  const part = (n: number): Part => ({
    qty: n * pack, bin: here, to_bin: toBin || task?.to_bin || '', lot, serial, uom: unit?.uom ?? '',
    ...(plate ? { plate } : {}),
  });

  /** Part of the quantity is confirmed; the rest comes from (or, for a put-away, goes to) elsewhere. */
  const rest = () => {
    if (!task) return;
    const n = Number(qty);
    if (qty === '' || Number.isNaN(n) || n <= 0 || n * pack >= left) {
      setError('Enter what was taken here, less than the whole quantity');
      return;
    }
    setParts([...parts, part(n)]);
    setLot('');
    setSerial('');
    setUnit(null);
    setPlate('');
    if (task.kind === 'putaway') setToBin('');
    next(task.kind === 'putaway' ? 'to' : 'from', left - n * pack, null);
  };

  /** Counting a tracked item: every lot found, with its quantity; every serial number, one scan each. */
  const countScan = (text: string) => {
    const read = parseScan(text);
    setScan('');
    const code = ((bySerial ? read.serial : read.lot) ?? read.raw).toUpperCase();
    if (!code) return;
    setError('');
    // a pallet in the bin is counted by its label, not by what is on it
    const no = plateNo(text);
    if (!task?.tracking || hints.plates.some((p: Json) => same(p.no, no))) {
      toggleSeen(no);
      return;
    }
    if (!bySerial) {
      setLot(code);
      setQty('');
    } else if (tally.some((c) => c.serial === code)) setError(`Serial ${code} is already in this count.`);
    else setTally([...tally, { lot: (read.lot ?? '').toUpperCase(), serial: code, qty: 1 }]);
  };
  const addLot = () => {
    const n = Number(qty);
    if (!lot || qty === '' || Number.isNaN(n) || n <= 0) {
      setError('Enter how many of this lot are in the bin');
      return;
    }
    setTally([...tally, { lot, serial: '', qty: n }]);
    setLot('');
    setQty('');
    setError('');
  };
  const confirmTally = async () => {
    if (!task) return;
    try {
      await post(`/tasks/${task.id}/confirm`, { badge, item_no: task.item_no, qty: 0, parts: tally, ...(byPlate ? { plates: seen } : {}) });
      setFlash(`Counted ${task.from_bin}${seen.length ? ` · ${seen.length} pallet${seen.length === 1 ? '' : 's'}` : ''}${tally.length ? ` · ${num(tally.reduce((a, c) => a + c.qty, 0))} loose` : ''}`);
      lastBin.current = '';
      setTask(null);
      await loadNext(badge);
    } catch (e) {
      fail(e);
    }
  };

  const confirm = async () => {
    if (!task) return;
    // a keyboard scanner types into the quantity field: letters, or a number as long as an SSCC, is a plate label
    if (/[^0-9.,\s]/.test(qty) || qty.replace(/\D/g, '').length >= 12) {
      const code = plateNo(qty);
      setQty(isCount ? '' : String(planned));
      if (isCount) toggleSeen(code);
      else if (task.kind === 'pick') void pickInto(code);
      else setError('Enter a quantity');
      return;
    }
    const n = Number(qty === '' && byPlate ? '0' : qty);
    if ((qty === '' && !byPlate) || Number.isNaN(n) || n < 0) {
      setError('Enter a quantity');
      return;
    }
    const all = [...parts, ...(n > 0 && !isCount ? [part(n)] : [])];
    // one part that is simply the line needs nothing said about it
    const plain = all.length === 1 && same(all[0].bin, task.from_bin) && same(all[0].to_bin, task.to_bin)
      && !all[0].lot && !all[0].serial && !all[0].uom && !all[0].plate;
    const extra = { ...(intoPlate ? { into_plate: intoPlate } : {}), ...(byPlate ? { plates: seen } : {}) };
    try {
      const r = await post(`/tasks/${task.id}/confirm`, isCount || plain || all.length === 0
        ? { badge, qty: n * pack, bin: task.from_bin, to_bin: isMove ? task.to_bin : '', item_no: task.item_no, ...extra }
        : { badge, item_no: task.item_no, parts: all, ...extra });
      const total = all.reduce((a, p) => a + p.qty, 0);
      const said = isCount ? '' : pack > 1 && all.length <= 1 ? `${num(n)} ${unitName}` : `${num(total)} ${task.uom || ''}`.trim();
      setFlash(
        r.status === 'short'
          ? `Short pick recorded: ${said} of ${num(task.qty)} ${task.uom || ''}. The bin will be counted.`
          : isCount ? `Counted ${num(r.qty_done)} in ${task.from_bin}${seen.length ? ` · ${seen.length} pallet${seen.length === 1 ? '' : 's'} and ${num(n)} loose` : ''}`
            : `${KIND[task.kind]?.label ?? 'Task'} done · ${said} × ${task.item_no}${all.length > 1 ? ` in ${all.length} parts` : ''}${intoPlate ? ` · into ${intoPlate}` : ''}`,
      );
      lastBin.current = task.kind === 'pick' ? here : '';
      setTask(null);
      await loadNext(badge);
    } catch (e) {
      fail(e);
    }
  };

  const skip = async () => {
    if (!task) return;
    const reason = window.prompt('Why skip this task? (aisle blocked, damaged, cannot reach…)');
    if (reason === null) return;
    try {
      await post(`/tasks/${task.id}/skip`, { badge, reason });
      setFlash('Skipped — the supervisor has been told');
      setTask(null);
      await loadNext(badge);
    } catch (e) {
      fail(e);
    }
  };

  const brand = <div className="tk-brand"><img src="/takt.svg" alt="" /><b>Takt</b><span>Warehouse</span></div>;

  // a count: the pallets Takt has in the bin, ticked off as they are seen; one not in the list can be scanned too
  const plateList = task && (hints.plates.length > 0 || seen.length > 0) && (
    <div className="tk-expect">
      <label>Pallets in this bin: scan or tap the ones that are there</label>
      {[...hints.plates, ...seen.filter((no) => !hints.plates.some((p: Json) => same(p.no, no))).map((no) => ({ no, qty: null }))].map((p: Json) => {
        const there = seen.some((no) => same(no, p.no));
        return (
          <button key={p.no} className={`tk-btn tk-pick ${there ? 'on' : ''}`} onClick={() => toggleSeen(p.no)}>
            <b>{there ? '✓ ' : ''}{p.no}</b>
            <span>{p.qty == null ? 'not expected here' : `${num(p.qty)} ${task.uom} on it`}{there ? '' : ' · not seen yet'}</span>
          </button>
        );
      })}
    </div>
  );

  if (auth === 'unknown') {
    return <div className="tk"><div className="tk-login">{brand}{error ? <div className="tk-error">{error}</div> : <p className="tk-dim">Connecting…</p>}</div></div>;
  }

  if (needsDevice && !paired) {
    return (
      <div className="tk">
        <div className="tk-login">
          {brand}
          <h1>Pair this scanner</h1>
          <p className="tk-dim">Ask a supervisor to open <b>Scanners &amp; PINs</b> in Takt Warehouse and choose <b>Pair a scanner</b>. Scan the code on their screen, or type it here.</p>
          <form onSubmit={(e) => { e.preventDefault(); void pair(scan); }}>
            <input ref={input} autoFocus placeholder="Pairing code" autoCapitalize="characters" value={scan} onChange={(e) => setScan(e.target.value)} />
            <button className="tk-btn primary">Pair</button>
          </form>
          {error && <div className="tk-error">{error}</div>}
        </div>
      </div>
    );
  }

  if (!badge && pinFor) {
    return (
      <div className="tk">
        <div className="tk-login">
          {brand}
          <h1>{pinFor.name}</h1>
          <form onSubmit={(e) => { e.preventDefault(); void submitPin(scan); }}>
            <input ref={input} autoFocus type="password" inputMode="numeric" autoComplete="off" placeholder="PIN" value={scan}
              onChange={(e) => setScan(e.target.value.replace(/\D/g, '').slice(0, 8))} />
            <button className="tk-btn primary" disabled={scan.length < 4}>Sign in</button>
          </form>
          {error && <div className="tk-error">{error}</div>}
          <button className="tk-btn ghost" onClick={() => { setPinFor(null); setScan(''); setError(''); }}>Not you? Go back</button>
        </div>
      </div>
    );
  }

  if (!badge) {
    return (
      <div className="tk">
        <div className="tk-login">
          {brand}
          <h1>Scan your badge</h1>
          <form onSubmit={(e) => { e.preventDefault(); void chooseBadge(scan); }}>
            <input ref={input} autoFocus={!window.TaktNative} inputMode="numeric" placeholder="Badge" value={scan} onChange={(e) => setScan(e.target.value)} />
            <button className="tk-btn primary">{needsDevice ? 'Next' : 'Start'}</button>
          </form>
          {error && <div className="tk-error">{error}</div>}
          {workers.length > 0 && (
            <div className="tk-people">
              {workers.map((w) => (
                <button key={w.badge} onClick={() => void chooseBadge(w.badge)}>
                  <b>{w.name}</b><span>{w.badge}{w.role === 'supervisor' ? ' · supervisor' : ''}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="tk">
      <header className="tk-top">
        <div className="tk-brand small"><img src="/takt.svg" alt="" /><span>Warehouse</span></div>
        <div className="tk-me"><b>{me?.name ?? badge}</b><span>{me ? `${me.done_today} done today` : ''}</span></div>
        {(looking || receiving) && <button className="tk-btn ghost" onClick={() => (receiving ? void receive(false) : look(false))}>Close</button>}
        <button className="tk-btn ghost" onClick={signOut}>Sign out</button>
      </header>
      {!looking && !receiving && (
        <div className="tk-tools">
          <button onClick={() => void receive(true)}>Receive</button>
          <button onClick={() => look(true)}>Look up</button>
        </div>
      )}
      {flash && <div className="tk-flash">{flash}</div>}

      {receiving ? (
        <main className="tk-task">
          {!order ? (
            <>
              <form className="tk-scan" onSubmit={(e) => { e.preventDefault(); receiveScan(scan); }}>
                <input ref={input} placeholder="Scan an order" value={scan} autoCapitalize="characters"
                  onChange={(e) => setScan(e.target.value)} />
                <button className="tk-btn primary">Open</button>
              </form>
              {error && <div className="tk-error">{error}</div>}
              {orders.length === 0 && !error && <p className="tk-dim">No order has anything to receive here.</p>}
              {orders.slice(0, 14).map((d) => (
                <button className="tk-row" key={`${d.source}:${d.document_no}`} onClick={() => void openOrder(d.document_no, d.source)}>
                  <div><b>{d.document_no}</b><span>{d.source === 'purchase' ? d.vendor : `${d.source_label} · ${d.vendor}`}</span></div>
                  <div className="tk-row-qty"><b>{d.lines} line{d.lines === 1 ? '' : 's'}</b><span>{d.late ? 'overdue' : shortDate(d.expected)}</span></div>
                  {d.counted_lines > 0 && <em className="ok">{d.counted_lines} of {d.lines} lines counted, not yet posted</em>}
                  {!d.released && <em className="bad">not released in Business Central</em>}
                </button>
              ))}
              {orders.length > 14 && <p className="tk-dim">and {orders.length - 14} more: scan the order.</p>}
            </>
          ) : !row ? (
            <>
              <div className="tk-goto">
                <label>{order.source_label} · {order.vendor}</label>
                <div className="tk-bin small">{order.document_no}</div>
                <span>{order.counted_lines} of {order.lines} lines counted</span>
              </div>
              <form className="tk-scan" onSubmit={(e) => { e.preventDefault(); receiveScan(scan); }}>
                <input ref={input} placeholder="Scan an item, or a pallet label" value={scan} autoCapitalize="characters"
                  onChange={(e) => setScan(e.target.value)} />
                <button className="tk-btn primary">OK</button>
              </form>
              {error && <div className="tk-error">{error}</div>}
              <div className="tk-plate">
                <div>
                  <label>Counting onto</label>
                  {onPlate ? <b>{onPlate}</b> : <span>no pallet: the stock stays loose</span>}
                </div>
                {onPlate && <button className="tk-btn" onClick={() => setOnPlate('')}>No pallet</button>}
                <button className="tk-btn" onClick={() => void newPallet()}>New pallet</button>
              </div>
              {(order.plates ?? []).filter((p: Json) => !same(p.no, onPlate)).map((p: Json) => (
                <button className="tk-btn tk-pick" key={p.no} onClick={() => setOnPlate(p.no)}>
                  <b>{p.no}</b><span>{p.what} · {num(p.qty)} on it · carry on filling</span>
                </button>
              ))}
              {order.rows.map((r: Json) => (
                <button className="tk-row" key={r.line_no} onClick={() => openRow(r)}>
                  <div><b>{r.item_no}</b><span>{r.description}</span></div>
                  <div className="tk-row-qty"><b>{asUnits(r, r.counted)} / {asUnits(r, r.expected)}</b></div>
                  {r.counted > 0 && <em className={r.remaining > 0 ? '' : 'ok'}>{r.remaining > 0 ? `${asUnits(r, r.remaining)} still to come` : '✓ counted in full'}</em>}
                  {r.tracking && r.remaining > 0 && (
                    <em>{toCome(r).length > 0
                      ? `${r.lots_fixed ? 'in transit' : 'expected'}: ${toCome(r).slice(0, 3).map((e: Json) => e.serial || e.lot).join(', ')}${toCome(r).length > 3 ? ` and ${toCome(r).length - 3} more` : ''}`
                      : `${r.tracking.replace('+', ' and ')} number needed`}</em>
                  )}
                </button>
              ))}
              <p className="tk-dim">Counts are kept here until the supervisor posts the receipt.</p>
              <button className="tk-btn big" onClick={() => void receive(true)}>Another order</button>
            </>
          ) : (
            <>
              <div className="tk-item">
                <div><b>{row.item_no}</b><span>{row.description}</span></div>
                <div className="tk-qty"><b>{num(row.remaining / got.per)}</b><span>{got.per > 1 ? row.pack_uom : row.uom} to come</span></div>
              </div>
              <div className="tk-pack">{order.document_no} · {order.source === 'transfer' ? 'shipped' : order.source === 'return' ? 'to come back' : 'ordered'} {asUnits(row, row.expected)}{row.counted > 0 ? ` · ${asUnits(row, row.counted)} counted` : ''}</div>
              {row.counts.map((c: Json) => (
                <div className="tk-parts" key={c.id}>
                  <div>✓ {asUnits(row, c.qty)}{(c.serial || c.lot) && ` · ${c.serial ? 'serial' : 'lot'} ${c.serial || c.lot}`}{c.expiry && ` · exp ${shortDate(c.expiry)}`}{c.plate && ` · on ${c.plate}`}{c.unexpected && <span className="tk-warn"> · not expected</span>} <button className="tk-x" onClick={() => void uncount(c.id)}>remove</button></div>
                </div>
              ))}
              {row.remaining > 0 && <div className="tk-pack">{onPlate ? `This count goes onto pallet ${onPlate}.` : 'No pallet chosen: this count stays loose on the dock.'}</div>}
              {row.remaining > 0 && row.expected_lots.length > 0 && (
                <div className="tk-expect">
                  <label>{row.lots_fixed ? 'In transit on this transfer' : 'Expected on this order'}</label>
                  {row.expected_lots.map((e: Json) => (
                    <button key={`${e.lot}|${e.serial}`} className={`tk-btn tk-pick ${e.counted >= e.qty ? 'done' : ''} ${!e.serial && same(e.lot, got.lot) ? 'on' : ''}`}
                      disabled={!!e.serial} onClick={() => takeExpected(e)}>
                      <b>{e.serial ? `Serial ${e.serial}` : `Lot ${e.lot}`}</b>
                      <span>{e.serial ? '' : `${asUnits(row, e.qty)}`}{e.expiry && ` · exp ${shortDate(e.expiry)}`}{e.counted > 0 && ` · ✓ ${e.serial ? 'counted' : asUnits(row, e.counted)}`}</span>
                    </button>
                  ))}
                </div>
              )}
              {error && <div className="tk-error">{error}</div>}
              {row.remaining <= 0 ? <div className="tk-pack">This line is counted in full.</div> : row.tracking.includes('serial') ? (
                <form className="tk-scan" onSubmit={(e) => { e.preventDefault(); receiveScan(scan); }}>
                  <input ref={input} placeholder="Scan each serial number" value={scan} autoCapitalize="characters"
                    onChange={(e) => setScan(e.target.value)} />
                  <button className="tk-btn primary">Add</button>
                </form>
              ) : (
                <div className="tk-confirm">
                  {row.tracking.includes('lot') && (
                    <>
                      <label>Lot number</label>
                      <form className="tk-scan" onSubmit={(e) => { e.preventDefault(); receiveScan(got.lot); }}>
                        <input ref={input} placeholder="Scan or type the lot" value={got.lot} autoCapitalize="characters"
                          onChange={(e) => setGot({ ...got, lot: e.target.value.toUpperCase() })} />
                      </form>
                      {row.expiry_dates && (
                        <>
                          <label>Expiration date{row.expiry_entry ? '' : ' (if it is a new lot)'}</label>
                          <input className="tk-date" type="date" value={got.expiry} onChange={(e) => setGot({ ...got, expiry: e.target.value })} />
                        </>
                      )}
                    </>
                  )}
                  <label>{got.per > 1 ? row.pack_uom : row.uom} received</label>
                  {row.pack_qty > 1 && (
                    <div className="tk-units">
                      {[{ uom: row.pack_uom, per: row.pack_qty }, { uom: row.uom, per: 1 }].map((u) => (
                        <button key={u.uom} className={got.per === u.per ? 'on' : ''}
                          onClick={() => setGot({ ...got, per: u.per, qty: String(Math.floor(row.remaining / u.per)) })}>
                          {u.uom}{u.per > 1 ? ` · ${num(u.per)} ${row.uom}` : ''}
                        </button>
                      ))}
                    </div>
                  )}
                  <div className="tk-stepper">
                    <button onClick={() => setGot({ ...got, qty: String(Math.max(Number(got.qty || 0) - 1, 0)) })}>−</button>
                    <input inputMode="decimal" value={got.qty} onChange={(e) => setGot({ ...got, qty: e.target.value })} />
                    <button onClick={() => setGot({ ...got, qty: String(Number(got.qty || 0) + 1) })}>+</button>
                  </div>
                  <button className="tk-btn primary big" onClick={() => void saveCount()}>Save count</button>
                </div>
              )}
              <button className="tk-btn big" onClick={() => { setRow(null); setError(''); setScan(''); }}>Back to the order</button>
            </>
          )}
        </main>
      ) : looking ? (
        <main className="tk-task">
          <form className="tk-scan" onSubmit={(e) => { e.preventDefault(); void find(scan); }}>
            <input ref={input} value={scan} autoCapitalize="characters" onChange={(e) => setScan(e.target.value)}
              placeholder={moving === 'move' ? 'Scan the bin it goes to' : moving === 'nest' ? 'Scan the plate it goes on' : 'Scan a bin, item, pallet or lot'} />
            <button className="tk-btn primary">{moving ? 'OK' : 'Look up'}</button>
          </form>
          {error && <div className="tk-error">{error}</div>}
          {!found && !error && <p className="tk-dim">Scan a bin to see what Takt has in it, an item to see where it is, or a pallet to see what is on it and move it.</p>}
          {found?.kind === 'plate' && (
            <>
              <div className={`tk-goto ${moving ? 'done' : ''}`}>
                <label>{found.plate_kind} · {PLATE[found.status] ?? found.status}{found.document_no ? ` · ${found.document_no}` : ''}</label>
                <div className="tk-bin small">{found.sscc ? `…${found.no.slice(-9)}` : found.no}</div>
                <span>{found.bin ? `in ${found.bin}${found.role_label ? ` · ${found.role_label}` : ''}` : 'not in a bin'}{found.parent ? ` · on ${found.parent}` : ''}</span>
              </div>
              {moving === 'move' && (
                <div className="tk-goto to now">
                  <label>Now go to bin</label>
                  <div className="tk-bin">{found.suggested_bin || 'Scan bin'}</div>
                  {found.suggested_bin && <span>where most of it is to be put away; any other bin will do</span>}
                </div>
              )}
              {moving === 'move' && found.suggested_bin && (
                <button className="tk-btn" onClick={() => void movePlate(found.no, found.suggested_bin)} title="No scanner on this device">It is in {found.suggested_bin}</button>
              )}
              {found.rows.length === 0 && found.children.length === 0 && <div className="tk-pack">Nothing is on this plate.</div>}
              {found.rows.map((r: Json) => (
                <button className="tk-row" key={`${r.item_no}|${r.lot}|${r.serial}`} onClick={() => !moving && void find(r.item_no)}>
                  <div><b>{r.item_no}</b><span>{r.description}</span></div>
                  <div className="tk-row-qty"><b>{num(r.qty)} {r.uom}</b></div>
                  {(r.lot || r.serial) && <em>{r.serial ? `serial ${r.serial}` : `lot ${r.lot}`}{r.expiry ? ` · exp ${shortDate(r.expiry)}` : ''}</em>}
                </button>
              ))}
              {found.children.map((c: Json) => (
                <button className="tk-row" key={c.no} onClick={() => !moving && void find(c.no)}>
                  <div><b>{c.no}</b><span>{c.kind} standing on this one</span></div>
                  <div className="tk-row-qty"><b>{num(c.qty)}</b><span>{c.what}</span></div>
                </button>
              ))}
              {!moving && (
                <div className="tk-acts">
                  {found.status === 'stored' && !found.parent && <button className="tk-btn primary" onClick={() => { setMoving('move'); setError(''); }}>Move</button>}
                  {(found.status === 'stored' || found.status === 'staged') && !found.parent && <button className="tk-btn" onClick={() => { setMoving('nest'); setError(''); }}>Put on a pallet</button>}
                  {found.parent && <button className="tk-btn" onClick={() => void nestPlate(found.no, '')}>Take off {found.parent}</button>}
                  <a className="tk-btn" href={`/warehouse/tasks?labels=${encodeURIComponent(found.no)}&${who}`} target="_blank" rel="noreferrer">Label</a>
                </div>
              )}
              {moving && <button className="tk-btn" onClick={() => { setMoving(''); setError(''); }}>Leave it where it is</button>}
              {!moving && found.events.length > 0 && (
                <div className="tk-pack">{found.events.slice(0, 3).map((e: Json) => `${e.ts.slice(5, 16).replace('T', ' ')} ${e.kind}${e.bin ? ` ${e.bin}` : ''}`).join(' · ')}</div>
              )}
            </>
          )}
          {found?.kind === 'bin' && (
            <>
              <div className="tk-goto">
                <label>{found.role_label}{found.zone ? ` · zone ${found.zone}` : ''}</label>
                <div className="tk-bin">{found.bin}</div>
                {found.block && <span className="tk-warn">Blocked: {found.block}</span>}
              </div>
              {found.contents.length === 0 && <div className="tk-pack">Takt has nothing in this bin.</div>}
              {found.contents.map((r: Json) => (
                <button className="tk-row" key={r.item_no} onClick={() => void find(r.item_no)}>
                  <div><b>{r.item_no}</b><span>{r.description}</span></div>
                  <div className="tk-row-qty"><b>{held(r)}</b>{r.pack_qty > 1 && <span>{num(r.qty)} {r.uom}</span>}</div>
                  <em>
                    {r.on_pick > 0 ? `${num(r.on_pick)} on open picks · ${num(r.free)} free` : 'none on open picks'}
                    {r.fixed ? ` · fixed bin${r.max_qty > 0 ? `, min ${num(r.min_qty)} max ${num(r.max_qty)}` : ''}` : ''}
                    {r.hold ? ' · on hold until counted' : ''}
                  </em>
                  {r.lots.slice(0, 4).map((l: Json) => (
                    <em key={l.serial || l.lot} className={l.expired || l.blocked ? 'bad' : ''}>
                      {l.serial ? `serial ${l.serial}` : `lot ${l.lot}`} · {num(l.qty)}{l.expiry ? ` · ${l.expired ? 'expired' : 'exp'} ${shortDate(l.expiry)}` : ''}{l.blocked ? ' · blocked' : ''}
                    </em>
                  ))}
                  {r.lots.length > 4 && <em>and {r.lots.length - 4} more</em>}
                </button>
              ))}
              {(found.plates ?? []).map((p: Json) => (
                <button className="tk-row" key={p.no} onClick={() => void find(p.no)}>
                  <div><b>{p.no}</b><span>{p.kind}{p.status !== 'stored' ? ` · ${PLATE[p.status] ?? p.status}` : ''}{p.parent ? ` · on ${p.parent}` : ''}</span></div>
                  <div className="tk-row-qty"><b>{num(p.qty)}</b><span>{p.what}</span></div>
                </button>
              ))}
              {found.tasks_total > 0 && (
                <div className="tk-pack">
                  {found.tasks_total} open task{found.tasks_total === 1 ? '' : 's'} here: {found.tasks.slice(0, 4).map((t: Json) => `${KIND[t.kind]?.label ?? t.kind} ${num(t.qty)} × ${t.item_no}`).join(' · ')}{found.tasks_total > 4 ? ' …' : ''}
                </div>
              )}
            </>
          )}
          {found?.kind === 'item' && (
            <>
              <div className="tk-item">
                <div><b>{found.item_no}</b><span>{found.description}</span></div>
                <div className="tk-qty"><b>{num(found.total)}</b><span>{found.uom}</span></div>
              </div>
              <div className="tk-pack">{num(found.free)} {found.uom} free in pick bins{found.tracking ? ` · tracked by ${found.tracking.replace('+', ' and ')}` : ''}</div>
              {found.bins.length === 0 && <div className="tk-pack">Not in any bin.</div>}
              {found.bins.map((r: Json) => (
                <button className="tk-row" key={r.bin} onClick={() => void find(r.bin)}>
                  <div><b>{r.bin}</b><span>{r.role_label}{r.zone ? ` · ${r.zone}` : ''}</span></div>
                  <div className="tk-row-qty"><b>{held(r)}</b>{r.pack_qty > 1 && <span>{num(r.qty)} {r.uom}</span>}</div>
                  {(r.on_pick > 0 || r.hold) && <em>{r.on_pick > 0 ? `${num(r.on_pick)} on open picks` : ''}{r.hold ? ' · on hold until counted' : ''}</em>}
                  {(found.plates ?? []).filter((p: Json) => p.bin === r.bin).map((p: Json) => <em key={p.no}>pallet {p.no} · {num(p.qty)} {found.uom}</em>)}
                </button>
              ))}
            </>
          )}
          {found?.kind === 'lot' && (
            <>
              <div className={`tk-lot ${found.expired || found.blocked ? 'expired' : ''}`}>
                <label>{found.serial ? 'Serial no.' : 'Lot'}</label>
                <b>{found.serial || found.lot}</b>
                {found.expiry && <span>{found.expired ? 'expired' : 'expires'} {shortDate(found.expiry)}</span>}
                {found.blocked && <span>blocked in Business Central</span>}
              </div>
              <div className="tk-item">
                <div><b>{found.item_no}</b><span>{found.description}</span></div>
                <div className="tk-qty"><b>{num(found.total)}</b><span>{found.uom}</span></div>
              </div>
              {found.bins.map((r: Json) => (
                <button className="tk-row" key={r.bin} onClick={() => void find(r.bin)}>
                  <div><b>{r.bin}</b><span>{r.role_label}</span></div>
                  <div className="tk-row-qty"><b>{num(r.qty)} {found.uom}</b></div>
                </button>
              ))}
            </>
          )}
          <button className="tk-btn big" onClick={() => look(false)}>{task ? 'Back to the task' : 'Done'}</button>
        </main>
      ) : !task ? (
        <div className="tk-idle">
          <div className="tk-check">✓</div>
          <h2>{loading ? 'Looking for work…' : 'All caught up'}</h2>
          <p>New tasks appear here on their own.</p>
          {error && <div className="tk-error">{error}</div>}
          <button className="tk-btn" onClick={() => void loadNext(badge)}>Check now</button>
        </div>
      ) : (
        <main className="tk-task">
          <div className="tk-meta">
            <span className={`tk-kind k-${task.kind} ${task.priority === 1 ? 'urgent' : ''}`}>{KIND[task.kind]?.label ?? task.kind}{task.priority === 1 ? ' · urgent' : ''}</span>
            <span className="tk-why">{task.why}</span>
            <span className="tk-left">{task.kind === 'pick' && walkLeft > 0 ? `${walkLeft} stops left in walk` : `${remaining} in queue`}</span>
          </div>

          <div className={`tk-goto ${step === 'from' ? 'now' : 'done'}`}>
            <label>{step !== 'from' ? (isCount ? 'Bin' : 'From bin') : parts.length > 0 ? 'Where is the rest?' : 'Go to bin'}</label>
            <div className="tk-bin">{step === 'from' && parts.length > 0 ? 'Scan bin' : here}</div>
            {here !== task.from_bin && !(step === 'from' && parts.length > 0) ? <span>instead of {task.from_bin}</span> : task.zone && parts.length === 0 && <span>Zone {task.zone}</span>}
          </div>
          {isMove && (toBin || task.to_bin) && (
            <div className={`tk-goto to ${step === 'to' ? 'now' : step === 'qty' ? 'done' : ''}`}>
              <label>{step === 'to' ? (toBin ? 'Now go to bin' : 'Where does the rest go?') : 'Then place in'}</label>
              <div className="tk-bin">{toBin || 'Scan bin'}</div>
              {toBin && !same(toBin, task.to_bin) && <span>instead of {task.to_bin}</span>}
            </div>
          )}

          <div className="tk-item">
            <div>
              <b>{task.item_no}</b>
              <span>{task.description}</span>
            </div>
            {!isCount && <div className="tk-qty"><b>{num(planned)}</b><span>{unitName || KIND[task.kind]?.verb}</span></div>}
          </div>
          {!isCount && task.pack_qty > 1 && !unit && (
            <div className="tk-pack">
              {pack > 1
                ? `${num(planned)} ${unitName} = ${num(left)} ${task.uom} · ${num(task.pack_qty)} per ${task.pack_uom}`
                : `${num(Math.floor(left / task.pack_qty))} ${task.pack_uom} + ${num(left % task.pack_qty)} ${task.uom} · ${num(task.pack_qty)} per ${task.pack_uom}`}
            </div>
          )}
          {isCount && task.pack_qty > 1 && <div className="tk-pack">Count in {task.uom} · {num(task.pack_qty)} per {task.pack_uom}</div>}
          {task.tracking && !isCount && (
            <div className={`tk-lot ${scanned && lineLot && !same(scanned, lineLot) ? 'changed' : ''} ${lotRow?.expired ? 'expired' : ''}`}>
              <label>{bySerial ? 'Serial no.' : 'Lot'}</label>
              <b>{scanned || lineLot || 'scan to choose'}</b>
              {(lotRow?.expiry || (!scanned && lineLot && task.expiry)) && (
                <span>{lotRow?.expired ? 'expired' : 'expires'} {shortDate(lotRow?.expiry || task.expiry)}</span>
              )}
              {scanned && lineLot && !same(scanned, lineLot) && <em>instead of {lineLot}</em>}
              {scanned && !lineLot && parts.length === 0 && src?.own !== false && <em>scanned</em>}
            </div>
          )}
          {parts.length > 0 && (
            <div className="tk-parts">
              {parts.map((p, i) => (
                <div key={i}>✓ {num(p.qty)} {task.uom}{isMove && task.kind === 'putaway' ? ` to ${p.to_bin}` : ` from ${p.bin}`}{(p.serial || p.lot) && ` · ${p.serial ? 'serial' : 'lot'} ${p.serial || p.lot}`}{p.plate && ` · off ${p.plate}`}</div>
              ))}
            </div>
          )}
          {plate && step !== 'from' && (
            <div className="tk-pack">
              Off pallet {plate}
              {[...hints.plates, ...hints.whole].some((p: Json) => same(p.no, plate) && p.single !== false && Math.abs(p.qty - Number(qty || 0) * pack) < 1e-9)
                && (task.kind === 'pick' ? ' · all of it: the pallet goes to shipping as it stands' : ' · the whole pallet')}
            </div>
          )}
          {task.kind === 'pick' && (
            <div className="tk-dest">
              {intoPlate && <span className="tk-tote">Into {intoPlate.length === 18 ? `…${intoPlate.slice(-9)}` : intoPlate}</span>}
              {task.tote && !intoPlate && <span className="tk-tote">Tote {task.tote}</span>}
              <span>{task.document_no}</span>
              {task.due_ts && <span>pick by {hhmm(task.due_ts)}</span>}
            </div>
          )}
          {task.note && !task.note.startsWith('skipped') && <div className="tk-note">{isCount ? `Why this bin: ${task.note}` : task.note}</div>}
          {error && <div className="tk-error">{error}</div>}

          {step === 'track' ? (
            <form className="tk-scan" onSubmit={(e) => { e.preventDefault(); submitScan(scan); }}>
              <input ref={input} placeholder={`Scan ${tracks} number`} value={scan} autoCapitalize="characters"
                onChange={(e) => setScan(e.target.value)} />
              <button className="tk-btn primary">OK</button>
              {lineLot ? (
                <button type="button" className="tk-btn" onClick={() => submitTrack(lineLot)} title="No scanner on this device">
                  It is {tracks} {lineLot}
                </button>
              ) : (src?.lots ?? []).filter((r: Json) => !r.blocked).slice(0, 5).map((r: Json) => (
                <button type="button" className="tk-btn tk-pick" key={r.serial || r.lot} onClick={() => submitTrack(bySerial ? r.serial : r.lot)}>
                  <b>{bySerial ? r.serial : r.lot}</b>
                  <span>{r.expiry ? `${r.expired ? 'expired' : 'exp'} ${shortDate(r.expiry)} · ` : ''}{num(r.qty)} here</span>
                </button>
              ))}
            </form>
          ) : step !== 'qty' ? (
            <form className="tk-scan" onSubmit={(e) => { e.preventDefault(); submitScan(scan); }}>
              <input ref={input} placeholder={expected && !(step === 'from' && parts.length > 0) ? `Scan bin ${expected}` : 'Scan bin'} value={scan} autoCapitalize="characters"
                onChange={(e) => setScan(e.target.value)} />
              <button className="tk-btn primary">OK</button>
              {step === 'from' && parts.length > 0 ? (
                <>
                  {task.tracking && (
                    <button type="button" className="tk-btn tk-pick" onClick={() => void takeFrom(here)}>
                      <b>{here}</b><span>same bin, another {tracks}</span>
                    </button>
                  )}
                  {(task.other_bins ?? []).filter((b: Json) => !same(b.bin, here)).map((b: Json) => (
                    <button type="button" className="tk-btn tk-pick" key={b.bin} onClick={() => void takeFrom(b.bin)}>
                      <b>{b.bin}</b><span>{num(b.free)} {task.uom} free{b.role !== 'pick' ? ' · reserve' : ''}</span>
                    </button>
                  ))}
                </>
              ) : expected && (
                <button type="button" className="tk-btn" onClick={() => submitScan(String(expected))} title="No scanner on this device">
                  I'm at {expected}
                </button>
              )}
              {step === 'from' && parts.length === 0 && hints.putaway && (
                <button type="button" className="tk-btn primary tk-pick" onClick={() => void putAwayPlate(hints.putaway.no)}>
                  <b>Put away pallet {hints.putaway.no} whole</b>
                  <span>{hints.putaway.lines} line{hints.putaway.lines === 1 ? '' : 's'} on it · one scan</span>
                </button>
              )}
              {step === 'from' && !hints.putaway && hints.plates.map((p: Json) => (
                <button type="button" className="tk-btn tk-pick" key={p.no} onClick={() => submitScan(p.no)}>
                  <b>{p.kind} {p.no}</b>
                  <span>{num(p.qty)} {task.uom} here{isCount ? '' : p.single ? ' · scan it to take from it' : ` · ${p.lines} items on it`}</span>
                </button>
              ))}
              {step === 'from' && hints.whole.map((p: Json) => (
                <button type="button" className="tk-btn tk-pick" key={p.no} onClick={() => submitScan(p.no)}>
                  <b>Whole pallet {p.no}</b>
                  <span>{num(p.qty)} {task.uom} in {p.bin} · {num(p.metres)} m · take it as it stands</span>
                </button>
              ))}
            </form>
          ) : isCount && task.tracking ? (
            <div className="tk-confirm">
              {plateList}
              <label>{byPlate ? 'Loose beside the pallets: ' : ''}{bySerial ? 'scan every serial number in the bin' : 'scan each lot in the bin and say how many of it'}</label>
              {tally.length > 0 && (
                <div className="tk-parts">
                  {tally.map((c, i) => (
                    <div key={`${c.lot}-${c.serial}-${i}`}>✓ {bySerial ? `serial ${c.serial}` : `lot ${c.lot} × ${num(c.qty)} ${task.uom}`}
                      <button className="tk-x" onClick={() => setTally(tally.filter((_, k) => k !== i))}>remove</button></div>
                  ))}
                </div>
              )}
              <form className="tk-scan" onSubmit={(e) => { e.preventDefault(); countScan(scan); }}>
                <input ref={input} placeholder={bySerial ? 'Scan a serial number' : 'Scan a lot'} value={scan} autoCapitalize="characters"
                  onChange={(e) => setScan(e.target.value)} />
                <button className="tk-btn">{bySerial ? 'Add' : 'Next'}</button>
              </form>
              {!bySerial && lot && (
                <>
                  <label>{task.uom} of lot {lot} in the bin</label>
                  <div className="tk-stepper">
                    <button onClick={() => setQty(String(Math.max(Number(qty || 0) - 1, 0)))}>−</button>
                    <input inputMode="decimal" value={qty} autoFocus onChange={(e) => setQty(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && addLot()} />
                    <button onClick={() => setQty(String(Number(qty || 0) + 1))}>+</button>
                  </div>
                  <button className="tk-btn big" onClick={addLot}>Add lot {lot}</button>
                </>
              )}
              {(bySerial || !lot) && (
                <button className="tk-btn primary big" onClick={() => void confirmTally()}>
                  {tally.length || seen.length
                    ? `Confirm count · ${seen.length ? `${seen.length} pallet${seen.length === 1 ? '' : 's'}` : ''}${seen.length && tally.length ? ' and ' : ''}${tally.length ? `${num(tally.reduce((a, c) => a + c.qty, 0))} ${task.uom}${byPlate ? ' loose' : ''}` : ''}`
                    : 'The bin is empty'}
                </button>
              )}
            </div>
          ) : (
            <div className="tk-confirm">
              {isCount && plateList}
              {task.kind === 'pick' && (
                <div className="tk-plate">
                  <div>
                    <label>Picking into</label>
                    {intoPlate ? <b>{intoPlate}</b> : <span>no plate: scan a carton or pallet label to fill it</span>}
                  </div>
                  {intoPlate
                    ? <button className="tk-btn" onClick={() => setInto({ ...into, [task.document_no]: '' })}>None</button>
                    : (
                      <>
                        <button className="tk-btn" onClick={() => void newInto('carton')}>New carton</button>
                        <button className="tk-btn" onClick={() => void newInto('pallet')}>New pallet</button>
                      </>
                    )}
                </div>
              )}
              <label>
                {isCount ? (byPlate ? `Loose ${task.uom} beside the pallets` : 'How many are in the bin?') : `${unitName || 'Quantity'} ${task.kind === 'pick' ? 'picked' : 'moved'}`}
                {src && !src.own && ` · ${num(src.free)} ${task.uom} free in ${here}`}
              </label>
              {!isCount && (src?.units?.length ?? 0) > 1 && (
                <div className="tk-units">
                  {src.units.map((u: Json) => (
                    <button key={u.uom} className={same(u.uom, unitName) ? 'on' : ''}
                      onClick={() => { setUnit(u); setQty(String(Math.floor(left / u.per))); }}>
                      {u.uom}{u.per > 1 ? ` · ${num(u.per)} ${task.uom}` : ''}
                    </button>
                  ))}
                </div>
              )}
              {bySerial ? <div className="tk-pack">One unit for each serial number.</div> : (
                <div className="tk-stepper">
                  <button onClick={() => setQty(String(Math.max(Number(qty || 0) - 1, 0)))}>−</button>
                  <input ref={input} inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && void confirm()} />
                  <button onClick={() => setQty(String(Number(qty || 0) + 1))}>+</button>
                </div>
              )}
              {!isCount && qty !== '' && Number(qty) < planned && (
                <div className="tk-short">
                  {num(planned - Number(qty))}{unitName ? ` ${unitName}` : ''} less than asked. Take the rest elsewhere, or confirm short: the bin is then put on hold and counted.
                </div>
              )}
              {elsewhere && !bySerial && qty !== '' && Number(qty) > 0 && Number(qty) < planned && (
                <button className="tk-btn big" onClick={rest}>
                  {task.kind === 'putaway' ? 'The rest goes elsewhere' : task.tracking ? `The rest is another ${tracks} or bin` : 'The rest is in another bin'}
                </button>
              )}
              <button className="tk-btn primary big" onClick={() => void confirm()}>
                {isCount ? 'Confirm count' : Number(qty) < planned ? 'Confirm short' : 'Confirm'}
              </button>
            </div>
          )}
          <button className="tk-btn ghost skip" onClick={() => void skip()}>Can't do this task</button>
        </main>
      )}
    </div>
  );
}
