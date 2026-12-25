import { useCallback, useEffect, useMemo, useState } from 'react';
import type { FocusEvent } from './FocusView';

type KeyDef = { key: string; label: string; dir: 'asc' | 'desc' };
type SortKey = { key: string; dir?: 'asc' | 'desc' };
type Preset = { id: string; name: string; keys: SortKey[]; mode?: string; shared?: boolean; mine?: boolean };
type Metrics = {
  ops: number;
  late: number;
  setups: number;
  idle_hours: number;
  changeover_hours?: number; // only where the work center has color changeovers
  first_slip: string | null;
  finish: string | null;
};
type Proposal = {
  ranked: string[];
  placements: { op_id: string; lane: number; start: string; end: string }[];
  kept: string[];
  metrics: { current: Metrics; proposed: Metrics };
};

type Props = {
  wc: string;
  wcName: string;
  events: FocusEvent[];
  onChanged: () => void;
};

// Personal presets need a stable identity; Easy Auth supplies one when sign-in is on.
export function userHeaders(): Record<string, string> {
  let id = localStorage.getItem('takt-user');
  if (!id) {
    id = `browser-${(crypto.randomUUID?.() ?? Math.random().toString(16).slice(2)).slice(0, 8)}`;
    localStorage.setItem('takt-user', id);
  }
  return { 'X-Takt-User': id };
}

const json = (body: unknown) => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json', ...userHeaders() },
  body: JSON.stringify(body),
});

const fmtDate = (s: string | null) => (s ? s.slice(0, 16).replace('T', ' ') : '—');

function MetricsTable({ m }: { m: Proposal['metrics'] }) {
  const row = (label: string, a: any, b: any, better?: boolean) => (
    <tr>
      <td>{label}</td>
      <td>{a}</td>
      <td className={better === undefined ? '' : better ? 'good' : 'bad'}>{b}</td>
    </tr>
  );
  return (
    <table className="ap-metrics">
      <thead>
        <tr>
          <th />
          <th>Current</th>
          <th>Proposed</th>
        </tr>
      </thead>
      <tbody>
        {row('Late ops', m.current.late, m.proposed.late, m.proposed.late === m.current.late ? undefined : m.proposed.late < m.current.late)}
        {row('Setups', m.current.setups, m.proposed.setups, m.proposed.setups === m.current.setups ? undefined : m.proposed.setups < m.current.setups)}
        {row('Idle hours', m.current.idle_hours, m.proposed.idle_hours, m.proposed.idle_hours === m.current.idle_hours ? undefined : m.proposed.idle_hours < m.current.idle_hours)}
        {m.proposed.changeover_hours != null &&
          m.current.changeover_hours != null &&
          row(
            'Changeover hours',
            m.current.changeover_hours,
            m.proposed.changeover_hours,
            m.proposed.changeover_hours === m.current.changeover_hours ? undefined : m.proposed.changeover_hours < m.current.changeover_hours
          )}
        {row('First to slip', m.current.first_slip || '—', m.proposed.first_slip || '—')}
        {row('Finishes', fmtDate(m.current.finish), fmtDate(m.proposed.finish))}
      </tbody>
    </table>
  );
}

export default function AlignPanel({ wc, wcName, events, onChanged }: Props) {
  const [tab, setTab] = useState<'align' | 'sequence'>('align');
  const [keyDefs, setKeyDefs] = useState<KeyDef[]>([]);
  const [builtin, setBuiltin] = useState<Preset[]>([]);
  const [saved, setSaved] = useState<Preset[]>([]);
  const [keys, setKeys] = useState<SortKey[]>([{ key: 'tier' }, { key: 'due' }]);
  const [mode, setMode] = useState<'backfill' | 'strict'>('backfill');
  const [keepManual, setKeepManual] = useState(true);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [source, setSource] = useState('tier_due');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [sequence, setSequence] = useState<string[]>([]);

  const loadKeys = useCallback(() => {
    fetch('/api/focus/keys', { headers: userHeaders() })
      .then((r) => r.json())
      .then((j) => {
        setKeyDefs(j.keys);
        setBuiltin(j.builtin);
        setSaved(j.saved);
      })
      .catch(() => setMsg('Could not load sort keys'));
  }, []);
  useEffect(loadKeys, [loadKeys]);

  // reset when switching work centers
  useEffect(() => {
    setProposal(null);
    setMsg('');
  }, [wc]);

  const byStart = useMemo(() => [...events].sort((a, b) => a.startDate.localeCompare(b.startDate)), [events]);
  useEffect(() => setSequence(byStart.map((e) => e.id)), [byStart]);
  const evById = useMemo(() => Object.fromEntries(events.map((e) => [e.id, e])), [events]);

  const label = (k: string) => keyDefs.find((d) => d.key === k)?.label || k;
  const defaultDir = (k: string) => keyDefs.find((d) => d.key === k)?.dir || 'asc';

  const choosePreset = (id: string) => {
    const p = [...builtin, ...saved].find((x) => x.id === id);
    if (!p) return;
    setKeys(p.keys.map((k) => ({ ...k })));
    if (p.mode === 'strict' || p.mode === 'backfill') setMode(p.mode);
    setSource(p.id);
    setProposal(null);
  };

  const preview = async (body: object, src: string) => {
    setBusy(true);
    setMsg('');
    try {
      const r = await fetch('/api/focus/align', json({ wc, mode, keep_manual: keepManual, ...body }));
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || r.statusText);
      setProposal(j);
      setSource(src);
    } catch (e: any) {
      setMsg(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    if (!proposal) return;
    setBusy(true);
    const r = await fetch(
      '/api/focus/apply',
      json({ wc, source, placements: proposal.placements.map((p) => ({ op_id: p.op_id, lane: p.lane, start: p.start, locked: false })) })
    );
    setBusy(false);
    if (!r.ok) {
      setMsg(`Apply failed (${r.status})`);
      return;
    }
    setProposal(null);
    setMsg('Applied as 📍 suggestions — pin the lineup when it looks right.');
    onChanged();
  };

  const lock = async (pinMode: 'time' | 'order', locked = true) => {
    const r = await fetch('/api/focus/pins/lock', json({ wc, mode: pinMode, locked }));
    setMsg(r.ok ? (locked ? `Lineup pinned (${pinMode === 'time' ? '📌 time' : '🔗 sequence'})` : 'Pins released to suggestions') : `Failed (${r.status})`);
    onChanged();
  };

  const clearPins = async () => {
    if (!window.confirm(`Remove all pins and suggestions on ${wcName}?`)) return;
    const r = await fetch(`/api/focus/pins?wc=${encodeURIComponent(wc)}`, { method: 'DELETE' });
    setMsg(r.ok ? 'Pins cleared — solver positions restored' : `Failed (${r.status})`);
    onChanged();
  };

  const savePreset = async () => {
    const name = window.prompt('Name this sort order');
    if (!name?.trim()) return;
    const shared = window.confirm('Share with all planners? (Cancel = only you)');
    const r = await fetch('/api/focus/presets', json({ name: name.trim(), keys, mode, shared }));
    setMsg(r.ok ? `Saved “${name.trim()}”${shared ? ' (shared)' : ''}` : `Save failed (${r.status})`);
    loadKeys();
  };

  const deletePreset = async (id: string) => {
    const r = await fetch(`/api/focus/presets/${encodeURIComponent(id)}`, { method: 'DELETE', headers: userHeaders() });
    setMsg(r.ok ? 'Preset deleted' : `Delete failed (${r.status})`);
    loadKeys();
  };

  const moveSeq = (i: number, d: number) => {
    const j = i + d;
    if (j < 0 || j >= sequence.length) return;
    const next = [...sequence];
    [next[i], next[j]] = [next[j], next[i]];
    setSequence(next);
    setProposal(null);
  };

  const pinnedHere = events.filter((e) => e.pinned).length;
  const suggestedHere = events.filter((e) => e.suggested).length;

  return (
    <aside className="align-panel">
      <div className="ap-title">
        Plan <b>{wcName}</b>
        <span className="fc-muted">
          {events.length} ops · 📌 {pinnedHere} · 📍 {suggestedHere}
        </span>
      </div>
      <div className="ap-tabs">
        <button className={tab === 'align' ? 'on' : ''} onClick={() => setTab('align')}>
          Auto-align
        </button>
        <button className={tab === 'sequence' ? 'on' : ''} onClick={() => setTab('sequence')}>
          Sequence
        </button>
      </div>

      {tab === 'align' && (
        <div className="ap-section">
          <label className="ap-label">Preset</label>
          <select className="ap-input" value="" onChange={(e) => choosePreset(e.target.value)}>
            <option value="">Choose a preset…</option>
            <optgroup label="Built-in">
              {builtin.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </optgroup>
            {saved.length > 0 && (
              <optgroup label="Saved">
                {saved.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                    {p.shared ? ' (shared)' : ''}
                  </option>
                ))}
              </optgroup>
            )}
          </select>

          <label className="ap-label">Sort by (first key wins)</label>
          <div className="ap-keys">
            {keys.map((k, i) => (
              <span key={k.key} className="ap-key">
                <span className="ap-key-n">{i + 1}</span>
                {label(k.key)}
                <button
                  title="Flip direction"
                  onClick={() => {
                    const next = [...keys];
                    const cur = k.dir || defaultDir(k.key);
                    next[i] = { ...k, dir: cur === 'asc' ? 'desc' : 'asc' };
                    setKeys(next);
                    setProposal(null);
                  }}
                >
                  {(k.dir || defaultDir(k.key)) === 'asc' ? '↑' : '↓'}
                </button>
                <button
                  title="Remove"
                  onClick={() => {
                    setKeys(keys.filter((_, j) => j !== i));
                    setProposal(null);
                  }}
                >
                  ✕
                </button>
              </span>
            ))}
            <select
              className="ap-input ap-add"
              value=""
              onChange={(e) => {
                if (e.target.value) setKeys([...keys, { key: e.target.value }]);
                setProposal(null);
              }}
            >
              <option value="">+ key</option>
              {keyDefs
                .filter((d) => !keys.some((k) => k.key === d.key))
                .map((d) => (
                  <option key={d.key} value={d.key}>
                    {d.label}
                  </option>
                ))}
            </select>
          </div>

          <div className="ap-row">
            <label title="Lower-ranked orders may fill idle gaps, but never delay a higher-ranked one">
              <input type="radio" checked={mode === 'backfill'} onChange={() => setMode('backfill')} /> Backfill gaps
            </label>
            <label title="No order starts before the one ranked above it">
              <input type="radio" checked={mode === 'strict'} onChange={() => setMode('strict')} /> Strict order
            </label>
          </div>
          <label className="ap-row">
            <input type="checkbox" checked={keepManual} onChange={(e) => setKeepManual(e.target.checked)} /> Keep my hand-placed pins
          </label>

          <div className="ap-row">
            <button disabled={busy || !keys.length} onClick={() => preview({ keys }, source || 'custom')}>
              {busy ? 'Working…' : 'Preview'}
            </button>
            <button disabled={!keys.length} onClick={savePreset}>
              Save as preset
            </button>
          </div>
          {saved.some((p) => p.mine) && (
            <div className="ap-mine">
              {saved
                .filter((p) => p.mine)
                .map((p) => (
                  <span key={p.id} className="ap-key">
                    {p.name}
                    <button title="Delete preset" onClick={() => deletePreset(p.id)}>
                      ✕
                    </button>
                  </span>
                ))}
            </div>
          )}
        </div>
      )}

      {tab === 'sequence' && (
        <div className="ap-section">
          <div className="fc-muted">Put orders in the order you want them run, then Pack to place them.</div>
          <ol className="ap-seq">
            {sequence.map((id, i) => {
              const e = evById[id];
              if (!e) return null;
              return (
                <li key={id} className={e.late ? 'late' : ''}>
                  <span className="ap-seq-main">
                    <b>
                      {e.pinned ? (e.pinMode === 'order' ? '🔗 ' : '📌 ') : e.suggested ? '📍 ' : ''}
                      {e.name}
                    </b>{' '}
                    <span className="fc-muted">
                      {e.itemNo} · due {(e.dueDate || '').slice(0, 10)}
                    </span>
                  </span>
                  <button disabled={i === 0} onClick={() => moveSeq(i, -1)}>
                    ▲
                  </button>
                  <button disabled={i === sequence.length - 1} onClick={() => moveSeq(i, 1)}>
                    ▼
                  </button>
                </li>
              );
            })}
          </ol>
          <div className="ap-row">
            <button disabled={busy || !sequence.length} onClick={() => preview({ order: sequence }, 'sequence')}>
              Pack (preview)
            </button>
          </div>
        </div>
      )}

      {proposal && (
        <div className="ap-section ap-proposal">
          <b>Proposed lineup</b>
          {proposal.kept.length > 0 && (
            <div className="fc-muted">
              {proposal.kept.length} hand-placed {proposal.kept.length === 1 ? 'pin' : 'pins'} kept in place
            </div>
          )}
          <MetricsTable m={proposal.metrics} />
          <div className="ap-row">
            <button className="solve-cta" onClick={apply} disabled={busy}>
              Apply
            </button>
            <button onClick={() => setProposal(null)}>Discard</button>
          </div>
        </div>
      )}

      <div className="ap-section">
        <b>Lineup</b>
        <div className="ap-row">
          <button onClick={() => lock('time')} title="Lock every card here at its current start time">
            📌 Pin by time
          </button>
          <button onClick={() => lock('order')} title="Lock the sequence; times may slide when the plant is re-planned">
            🔗 Pin by sequence
          </button>
        </div>
        <div className="ap-row">
          <button onClick={() => lock('time', false)} disabled={!pinnedHere}>
            Unpin (keep as suggestions)
          </button>
          <button onClick={clearPins} disabled={!pinnedHere && !suggestedHere}>
            Clear all
          </button>
        </div>
      </div>
      {msg && <div className="ap-msg">{msg}</div>}
    </aside>
  );
}
