import { useCallback, useEffect, useRef, useState } from 'react';

// The warehouse API returns plain JSON shapes that change as engines grow;
// views read them structurally instead of mirroring every field in a type.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Json = any;

// Office pages are signed in by cookie: a 401 means the session ended, so go and sign in.
// The handheld replaces both hooks: it sends its device and worker tokens, and handles 401 itself.
let extraHeaders: () => Record<string, string> = () => ({});
let onUnauthorized: (detail: string) => void = () => {
  window.location.href = `/auth/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;
};

export function configureApi(opts: { headers?: () => Record<string, string>; onUnauthorized?: (detail: string) => void }) {
  if (opts.headers) extraHeaders = opts.headers;
  if (opts.onUnauthorized) onUnauthorized = opts.onUnauthorized;
}

export async function request<T = Json>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...extraHeaders(), ...(init?.headers ?? {}) },
  });
  if (!r.ok) {
    let detail = `HTTP ${r.status}`;
    try {
      const body = await r.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      /* keep the status text */
    }
    if (r.status === 401) onUnauthorized(detail);
    throw new Error(detail);
  }
  return r.json();
}

/** Warehouse API by default; a path starting with /api/ is used as it is. */
export const api = <T = Json>(path: string, init?: RequestInit) =>
  request<T>(path.startsWith('/api/') ? path : `/api/warehouse${path}`, init);

export const authApi = <T = Json>(path: string, init?: RequestInit) => request<T>(`/api/auth${path}`, init);

export const post = <T = Json>(path: string, body?: unknown) =>
  api<T>(path, { method: 'POST', body: JSON.stringify(body ?? {}) });

export const put = <T = Json>(path: string, body?: unknown) =>
  api<T>(path, { method: 'PUT', body: JSON.stringify(body ?? {}) });

/** Load `path`, and again whenever `version` changes (after any write). */
export function useData<T = Json>(path: string, version: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState('');
  const latest = useRef(0);
  const load = useCallback(async () => {
    const ticket = ++latest.current;
    try {
      const d = await api<T>(path);
      if (ticket === latest.current) {
        setData(d);
        setError('');
      }
    } catch (e) {
      if (ticket === latest.current) setError(e instanceof Error ? e.message : String(e));
    }
  }, [path]);
  useEffect(() => {
    void load();
  }, [load, version]);
  return { data, error, reload: load };
}

// ---- formatting -----------------------------------------------------------------

/** Base units per pack when a task is a whole number of packs (24 pieces of a 12-pack), else 1. */
export function packOf(t: { kind?: string; qty?: number; pack_qty?: number } | null | undefined): number {
  if (!t || t.kind === 'count' || !t.pack_qty || t.pack_qty <= 1 || !t.qty) return 1;
  const packs = t.qty / t.pack_qty;
  return Math.abs(packs - Math.round(packs)) < 1e-9 ? t.pack_qty : 1;
}

const GS1_FIXED: Record<string, number> = { '00': 18, '01': 14, '02': 14, '11': 6, '12': 6, '13': 6, '15': 6, '16': 6, '17': 6, '20': 2 };
const GS1_OPEN = ['10', '21', '22', '30', '37'];

/** What a scanned barcode says. A GS1 barcode (GS1-128, DataMatrix) carries the item, lot,
 *  serial number and expiry together; any other barcode is taken as it is. */
export function parseScan(text: string): { raw: string; lot?: string; serial?: string; expiry?: string; gtin?: string } {
  const raw = text.trim();
  const out: { raw: string; lot?: string; serial?: string; expiry?: string; gtin?: string } = { raw };
  const put = (ai: string, v: string) => {
    if (ai === '10') out.lot = v;
    else if (ai === '21') out.serial = v;
    else if (ai === '01') out.gtin = v;
    else if (ai === '17' && /^\d{6}$/.test(v)) out.expiry = `20${v.slice(0, 2)}-${v.slice(2, 4)}-${v.slice(4) === '00' ? '01' : v.slice(4)}`;
  };
  if (/^\(\d{2,4}\)/.test(raw)) { // as printed under the bars: (01)…(10)…
    for (const m of raw.matchAll(/\((\d{2,4})\)([^(]*)/g)) put(m[1], m[2].trim());
    return out;
  }
  // as the scanner sends it: fixed-length fields run on, open ones end at a group separator.
  // Only read this way when it is plainly GS1, so a lot that happens to start "10" stays a lot.
  const GS = String.fromCharCode(29);
  const marked = /^\](C1|d2|Q3|e0)/.test(raw);
  let s = raw.replace(/^\](C1|d2|Q3|e0)/, '');
  if (!marked && !s.includes(GS) && !/^01\d{14}(1[0-7]|2[01])/.test(s)) return out;
  while (s.length > 2) {
    const ai = s.slice(0, 2);
    let v: string;
    if (GS1_FIXED[ai]) {
      v = s.slice(2, 2 + GS1_FIXED[ai]);
      s = s.slice(2 + GS1_FIXED[ai]);
    } else if (GS1_OPEN.includes(ai)) {
      const end = s.indexOf(GS);
      v = end < 0 ? s.slice(2) : s.slice(2, end);
      s = end < 0 ? '' : s.slice(end);
    } else break;
    put(ai, v);
    while (s.startsWith(GS)) s = s.slice(1);
  }
  return out;
}

/** A scanned license plate as Takt stores it. A GS1-128 shipping label reads application
 *  identifier 00 in front of the eighteen digits of the SSCC. */
export function plateNo(text: string): string {
  const t = text.trim().toUpperCase().replace(/^\]C1/, '');
  const m = /^\(00\)\s*(\d{18})$/.exec(t) ?? /^00(\d{18})$/.exec(t);
  return m ? m[1] : t;
}

export const num = (v: number | null | undefined, digits = 0) =>
  v == null ? '—' : v.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: 0 });

export const money = (v: number | null | undefined) =>
  v == null ? '—' : `$${Math.round(v).toLocaleString()}`;

export const hhmm = (iso: string | null | undefined) => (iso ? iso.slice(11, 16) : '—');

export function dayLabel(iso: string | null | undefined, today?: string): string {
  if (!iso) return '—';
  const day = iso.slice(0, 10);
  if (today && day === today.slice(0, 10)) return 'Today';
  const d = new Date(`${day}T00:00:00`);
  return d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
}

export function duration(minutes: number | null | undefined): string {
  if (minutes == null) return '—';
  const m = Math.round(Math.abs(minutes));
  const text = m >= 60 ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m` : `${m} min`;
  return minutes < 0 ? `−${text}` : text;
}

export const plural = (n: number, one: string, many = `${one}s`) => `${num(n)} ${n === 1 ? one : many}`;
