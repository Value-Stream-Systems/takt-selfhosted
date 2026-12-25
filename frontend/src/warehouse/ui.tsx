import type { ReactNode } from 'react';

export type Tone = 'ok' | 'warn' | 'bad' | 'info' | 'mute';

export type ViewProps = {
  version: number;
  bump: () => void;
  notify: (message: string, tone?: 'ok' | 'bad') => void;
  go: (tab: string) => void;
  today: string;
  isBc: boolean;
  sandbox: boolean; // Business Central says the connected environment is a sandbox
  standalone: boolean; // Takt Warehouse installed on its own: no scheduler behind it
};

export function Tile(p: { label: string; value: ReactNode; sub?: ReactNode; tone?: Tone; onClick?: () => void }) {
  return (
    <div className={`w-tile ${p.tone ? `t-${p.tone}` : ''} ${p.onClick ? 'click' : ''}`} onClick={p.onClick}>
      <div className="w-tile-label">{p.label}</div>
      <div className="w-tile-value">{p.value}</div>
      {p.sub && <div className="w-tile-sub">{p.sub}</div>}
    </div>
  );
}

export function Pill({ tone = 'mute', children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`w-pill t-${tone}`}>{children}</span>;
}

export function Section(p: { title: string; hint?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="w-section">
      <header>
        <div>
          <h2>{p.title}</h2>
          {p.hint && <p>{p.hint}</p>}
        </div>
        {p.actions && <div className="w-actions">{p.actions}</div>}
      </header>
      {p.children}
    </section>
  );
}

export function Loading({ error }: { error?: string }) {
  return error ? <div className="w-error">{error}</div> : <div className="w-loading">Loading…</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="w-empty">{children}</div>;
}

export function Bar({ value, tone = 'info' }: { value: number; tone?: Tone }) {
  return (
    <span className="w-bar">
      <i className={`t-${tone}`} style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />
    </span>
  );
}

/** What a Business Central write would do, shown before it is sent. */
export function Preview({ title, actions, children, confirm, onConfirm, onCancel }: {
  title: string; actions: { detail: string; kind?: string; response?: string }[]; children?: ReactNode;
  confirm: string; onConfirm: () => void; onCancel: () => void;
}) {
  return (
    <div className="w-inline col">
      <b>{title}</b>
      {children}
      {actions.slice(0, 40).map((a, i) => <div key={i} className={a.kind === 'manual' ? 'dim' : ''}>{a.detail}{a.response && ` — ${a.response}`}</div>)}
      {actions.length > 40 && <div className="dim">…and {actions.length - 40} more</div>}
      <div>
        {actions.length > 0 && <button className="w-btn primary" onClick={onConfirm}>{confirm}</button>}
        <button className="w-btn ghost" onClick={onCancel}>{actions.length > 0 ? 'Cancel' : 'Close'}</button>
      </div>
    </div>
  );
}

/** Requests Business Central turned down in a write that was really sent (not a dry run). */
function refusals(result: unknown): { target: string; response: string }[] {
  const r = result as { dry_run?: boolean; actions?: { kind: string; sent: boolean; target: string; response: string }[] } | null;
  if (!r || r.dry_run !== false) return [];
  return (r.actions ?? []).filter((a) => !a.sent && a.kind !== 'manual');
}

/** Wraps a write: reports success or the server's reason, then refreshes every view. */
export function runner(p: ViewProps) {
  return async (work: () => Promise<unknown>, done: (result: unknown) => string) => {
    try {
      const result = await work();
      const refused = refusals(result);
      if (refused.length) {
        const first = refused[0];
        p.notify(`${done(result)} · Business Central refused ${refused.length === 1 ? first.target : `${refused.length} requests`}: ${first.response || 'no reason given'}`, 'bad');
      } else {
        p.notify(done(result));
      }
      p.bump();
    } catch (e) {
      p.notify(e instanceof Error ? e.message : String(e), 'bad');
    }
  };
}
