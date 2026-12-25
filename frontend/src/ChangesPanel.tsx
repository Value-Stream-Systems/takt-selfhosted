import { useEffect, useState } from 'react';

type Change = {
  id: string;
  ts: string;
  source: 'ai' | 'manual';
  kind: string;
  order_id: string;
  description: string;
  old: string;
  new: string;
  writable: boolean;
};

type SaveAction = { kind: string; document_no: string; new_date: string; detail: string; sent: boolean };
type SaveResult = { dry_run: boolean; actions: SaveAction[]; board_only: Change[]; saved: boolean };

const KIND_LABEL: Record<string, string> = {
  due_date: 'Due date',
  promise_date: 'Promise date',
  operation_move: 'Board move',
  assumption: 'Assumption',
};

export default function ChangesPanel({
  onClose,
  onSaved,
}: {
  onClose: () => void;
  onSaved?: () => void;
}) {
  const [changes, setChanges] = useState<Change[]>([]);
  const [view, setView] = useState<'list' | 'preview' | 'done'>('list');
  const [preview, setPreview] = useState<SaveResult | null>(null);
  const [result, setResult] = useState<SaveResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = async () => {
    const r = await fetch('/api/changes');
    if (r.ok) setChanges((await r.json()).changes ?? []);
  };
  useEffect(() => {
    load();
  }, []);

  const discard = async (id: string) => {
    await fetch(`/api/changes/${id}`, { method: 'DELETE' });
    await load();
    onSaved?.();
  };

  const discardAll = async () => {
    await fetch('/api/changes', { method: 'DELETE' });
    await load();
    onSaved?.();
  };

  const save = async (execute: boolean) => {
    setBusy(true);
    setError('');
    try {
      const r = await fetch('/api/changes/save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ execute }),
      });
      const data = await r.json();
      if (!r.ok) {
        setError(data.detail ?? 'Save failed');
        return;
      }
      if (execute) {
        setResult(data);
        setView('done');
        onSaved?.();
      } else {
        setPreview(data);
        setView('preview');
      }
    } finally {
      setBusy(false);
    }
  };

  const row = (c: Change) => (
    <div key={c.id} className="chg-row">
      <span className={`chg-badge ${c.source}`}>{c.source === 'ai' ? 'AI' : 'Manual'}</span>
      <span className="chg-kind">{KIND_LABEL[c.kind] ?? c.kind}</span>
      <span className="chg-desc" title={c.description}>
        {c.description}
        {c.old && c.new && (
          <span className="chg-dates">
            {' '}
            {c.old} → <b>{c.new}</b>
          </span>
        )}
      </span>
      <button className="chg-x" title="Discard this change" onClick={() => discard(c.id)}>
        ✕
      </button>
    </div>
  );

  const writable = changes.filter((c) => c.writable && (c.kind === 'due_date' || c.kind === 'promise_date'));

  return (
    <div className="changes-overlay" onClick={onClose}>
      <div className="changes-modal" onClick={(e) => e.stopPropagation()}>
        <div className="changes-header">
          <b>
            {view === 'list' && `Pending changes (${changes.length})`}
            {view === 'preview' && 'Review before saving'}
            {view === 'done' && 'Save result'}
          </b>
          <span className="spacer" />
          <button onClick={onClose}>✕</button>
        </div>

        {view === 'list' && (
          <>
            <div className="changes-body">
              {changes.length === 0 && (
                <div className="chg-empty">
                  No pending changes. Apply an AI scenario or drag operations on the board — every
                  change is staged here for review before anything is written to Business Central.
                </div>
              )}
              {changes.map(row)}
            </div>
            <div className="changes-footer">
              <button onClick={discardAll} disabled={busy || changes.length === 0}>
                Discard all
              </button>
              <span className="spacer" />
              <span className="chg-note">
                {writable.length} date change{writable.length === 1 ? '' : 's'} will be written to BC
              </span>
              <button className="primary" onClick={() => save(false)} disabled={busy || changes.length === 0}>
                Save…
              </button>
            </div>
          </>
        )}

        {view === 'preview' && preview && (
          <>
            <div className="changes-body">
              <div className="chg-section">
                You are about to write <b>{preview.actions.length}</b> change
                {preview.actions.length === 1 ? '' : 's'} to BC:
              </div>
              {preview.actions.map((a) => (
                <div key={a.document_no + a.kind} className="chg-row">
                  <span className="chg-badge nav">BC</span>
                  <span className="chg-desc">
                    {a.detail} — <b>{a.new_date}</b>
                  </span>
                </div>
              ))}
              {preview.actions.length === 0 && (
                <div className="chg-empty">No BC-writable date changes — board-only changes will be acknowledged.</div>
              )}
              {preview.board_only.length > 0 && (
                <>
                  <div className="chg-section">
                    Board-only (kept on the schedule, not written to BC): {preview.board_only.length}
                  </div>
                  {preview.board_only.map((c) => (
                    <div key={c.id} className="chg-row">
                      <span className={`chg-badge ${c.source}`}>{c.source === 'ai' ? 'AI' : 'Manual'}</span>
                      <span className="chg-desc">{c.description}</span>
                    </div>
                  ))}
                </>
              )}
            </div>
            <div className="changes-footer">
              <button onClick={() => setView('list')} disabled={busy}>
                Back
              </button>
              <span className="spacer" />
              {error && <span className="chg-error">{error}</span>}
              <button className="primary" onClick={() => save(true)} disabled={busy}>
                {busy ? 'Saving…' : 'Confirm & save'}
              </button>
            </div>
          </>
        )}

        {view === 'done' && result && (
          <>
            <div className="changes-body">
              {result.actions.map((a) => (
                <div key={a.document_no + a.kind} className="chg-row">
                  <span className={`chg-badge ${a.sent ? 'ok' : 'fail'}`}>{a.sent ? '✓' : '✗'}</span>
                  <span className="chg-desc">{a.detail}</span>
                </div>
              ))}
              {result.actions.length === 0 && <div className="chg-empty">Board-only changes acknowledged.</div>}
            </div>
            <div className="changes-footer">
              <span className="spacer" />
              <button className="primary" onClick={onClose}>
                Close
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
