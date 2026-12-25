import { useRef, useState } from 'react';
import { money } from './InsightsPanel';

type Scenario = {
  name: string;
  status: string;
  applied: Record<string, unknown>;
  warnings: string[];
  baseline: { orders_late: number; total_tardiness_hours: number; makespan_end: string | null };
  scenario: { orders_late: number; total_tardiness_hours: number; makespan_end: string | null };
  delta: { orders_late: number | null; total_tardiness_hours: number | null; makespan_days: number | null };
  date_proposals: {
    order_id: string;
    sales_order: string;
    customer: string;
    current_due: string;
    proposed_due: string;
    slip_days: number;
  }[];
  date_proposals_total: number;
  customer_impact?: {
    customers_improved: number;
    customers_worsened: number;
    revenue_derisked: number;
    baseline: { revenue_at_risk: number };
    scenario: { revenue_at_risk: number };
    top_movers: { customer: string; before: number; after: number; delta: number }[];
  } | null;
  request: Record<string, unknown>;
  applied_to_board: boolean;
};

type Msg = { role: 'user' | 'ai'; text: string; scenario?: Scenario };

/** Safe lite-markdown: renders **bold**, #### headings and --- rules without HTML injection. */
export function Rich({ text }: { text: string }) {
  const lines = text.split('\n');
  return (
    <>
      {lines.map((line, i) => {
        if (/^\s*-{3,}\s*$/.test(line)) return <hr key={i} className="ai-hr" />;
        const heading = /^#{1,6}\s+(.*)$/.exec(line);
        const content = (heading ? heading[1] : line)
          .split('**')
          .map((seg, j) => (j % 2 === 1 ? <b key={j}>{seg}</b> : seg));
        return heading ? (
          <div key={i} className="ai-h">{content}</div>
        ) : (
          <div key={i}>{content.length === 1 && content[0] === '' ? '\u00a0' : content}</div>
        );
      })}
    </>
  );
}

function ScenarioCard({
  sc,
  onApplied,
  busy,
  setBusy,
}: {
  sc: Scenario;
  onApplied?: () => void;
  busy: boolean;
  setBusy: (b: boolean) => void;
}) {
  const [applied, setApplied] = useState(sc.applied_to_board);
  const fmtDate = (s: string | null) => (s ? s.slice(0, 10) : '—');
  const good = (n: number | null) => (n ?? 0) < 0;
  const apply = async () => {
    setBusy(true);
    try {
      const r = await fetch('/api/schedule/scenario', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...sc.request, apply: true }),
      });
      if (r.ok) {
        setApplied(true);
        onApplied?.();
      }
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="scenario-card">
      <div className="sc-title">
        What-if: {sc.name} <span className={`sc-status ${sc.status.toLowerCase()}`}>{sc.status}</span>
      </div>
      <table className="sc-kpis">
        <thead>
          <tr><th></th><th>Baseline</th><th>Scenario</th><th>Δ</th></tr>
        </thead>
        <tbody>
          <tr>
            <td>Late orders</td>
            <td>{sc.baseline.orders_late}</td>
            <td>{sc.scenario.orders_late}</td>
            <td className={good(sc.delta.orders_late) ? 'sc-good' : 'sc-bad'}>{sc.delta.orders_late ?? '—'}</td>
          </tr>
          <tr>
            <td>Tardiness h</td>
            <td>{sc.baseline.total_tardiness_hours?.toLocaleString()}</td>
            <td>{sc.scenario.total_tardiness_hours?.toLocaleString()}</td>
            <td className={good(sc.delta.total_tardiness_hours) ? 'sc-good' : 'sc-bad'}>
              {sc.delta.total_tardiness_hours?.toLocaleString() ?? '—'}
            </td>
          </tr>
          <tr>
            <td>Complete by</td>
            <td>{fmtDate(sc.baseline.makespan_end)}</td>
            <td>{fmtDate(sc.scenario.makespan_end)}</td>
            <td className={good(sc.delta.makespan_days) ? 'sc-good' : 'sc-bad'}>
              {sc.delta.makespan_days != null ? `${sc.delta.makespan_days}d` : '—'}
            </td>
          </tr>
        </tbody>
      </table>
      {sc.customer_impact && (
        <div className="sc-customers">
          <b>Customer effect:</b> {sc.customer_impact.customers_improved} improved ·{' '}
          {sc.customer_impact.customers_worsened} worse · revenue at risk{' '}
          {money(sc.customer_impact.baseline.revenue_at_risk)} →{' '}
          <b className={sc.customer_impact.revenue_derisked >= 0 ? 'sc-good' : 'sc-bad'}>
            {money(sc.customer_impact.scenario.revenue_at_risk)}
          </b>
          {sc.customer_impact.top_movers.length > 0 && (
            <div className="sc-movers">
              {sc.customer_impact.top_movers.slice(0, 4).map((m) => (
                <span key={m.customer} className={m.delta < 0 ? 'sc-good' : 'sc-bad'}>
                  {m.customer} {m.delta < 0 ? '−' : '+'}{money(Math.abs(m.delta))}
                </span>
              ))}
            </div>
          )}
        </div>
      )}
      {sc.date_proposals_total > 0 && (
        <div className="sc-proposals">
          <b>{sc.date_proposals_total} promise-date proposals</b> (completion + buffer):
          <table>
            <tbody>
              {sc.date_proposals.slice(0, 6).map((p) => (
                <tr key={p.order_id}>
                  <td>{p.order_id}</td>
                  <td>{p.sales_order ? `${p.sales_order} · ${p.customer}` : '—'}</td>
                  <td>
                    {p.current_due} → <b>{p.proposed_due}</b> (+{p.slip_days}d)
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {sc.date_proposals_total > 6 && <div className="sc-more">…and {sc.date_proposals_total - 6} more</div>}
        </div>
      )}
      {sc.warnings.length > 0 && <div className="sc-warn">{sc.warnings.join(' · ')}</div>}
      <div className="sc-actions">
        {applied ? (
          <span className="sc-applied">✓ Applied to board</span>
        ) : (
          <button onClick={apply} disabled={busy}>Apply to board</button>
        )}
      </div>
    </div>
  );
}

export default function AiPanel({
  onClose,
  onScheduleChanged,
}: {
  onClose: () => void;
  onScheduleChanged?: () => void;
}) {
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);

  const scrollDown = () =>
    setTimeout(() => bodyRef.current?.scrollTo({ top: bodyRef.current.scrollHeight }), 50);

  const ask = async (question: string, label?: string) => {
    if (!question.trim() || busy) return;
    setMessages((m) => [...m, { role: 'user', text: label ?? question }]);
    setInput('');
    setBusy(true);
    scrollDown();
    try {
      const r = await fetch('/api/ai/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question }),
      });
      const data = await r.json();
      setMessages((m) => [
        ...m,
        { role: 'ai', text: data.answer ?? data.detail ?? 'No answer', scenario: data.scenario ?? undefined },
      ]);
    } catch {
      setMessages((m) => [...m, { role: 'ai', text: 'Request failed — is the backend running?' }]);
    } finally {
      setBusy(false);
      scrollDown();
    }
  };

  const brief = async () => {
    if (busy) return;
    setMessages((m) => [...m, { role: 'user', text: 'Morning meeting briefing' }]);
    setBusy(true);
    scrollDown();
    try {
      const r = await fetch('/api/ai/explain', { method: 'POST' });
      const data = await r.json();
      setMessages((m) => [...m, { role: 'ai', text: data.answer ?? data.detail ?? 'No answer' }]);
    } finally {
      setBusy(false);
      scrollDown();
    }
  };

  const suggestions: [string, string][] = [
    ['Balance the plan', 'Build a balanced plan: run a scenario with rebalance_due_dates so every late order gets an achievable promise date. Summarize the before/after KPIs and the biggest date moves, and tell me which sales orders need new promises.'],
    ['Fix the bottleneck', 'Run a scenario adding one machine (an extra shift) at the biggest bottleneck work center. Compare the KPIs and tell me whether it is worth it, and where the constraint moves next.'],
    ['Biggest bottleneck?', 'Which work center is the biggest bottleneck and what should we do about it?'],
    ['Worst orders', 'Which 5 orders are the most late, and what is driving each one?'],
    ['Quick wins', 'Which late orders could realistically be pulled in this week, and how?'],
  ];

  return (
    <div className="ai-panel">
      <div className="ai-header">
        <b>AI planner assistant</b>
        <span className="spacer" />
        <button onClick={onClose}>✕</button>
      </div>
      <div className="ai-suggestions">
        <button onClick={brief} disabled={busy}>Morning briefing</button>
        {suggestions.map(([label, q]) => (
          <button key={label} onClick={() => ask(q, label)} disabled={busy}>
            {label}
          </button>
        ))}
      </div>
      <div className="ai-body" ref={bodyRef}>
        {messages.length === 0 && (
          <div className="ai-empty">
            Ask anything about the current schedule — lateness causes, bottlenecks, material
            gates, or what to tell a customer.
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={`ai-msg ${m.role}`}>
            {m.role === 'ai' ? <Rich text={m.text} /> : m.text}
            {m.scenario && (
              <ScenarioCard sc={m.scenario} onApplied={onScheduleChanged} busy={busy} setBusy={setBusy} />
            )}
          </div>
        ))}
        {busy && <div className="ai-msg ai">Thinking…</div>}
      </div>
      <div className="ai-input">
        <input
          value={input}
          placeholder="Ask about the schedule…"
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && ask(input)}
          disabled={busy}
        />
        <button onClick={() => ask(input)} disabled={busy || !input.trim()}>
          Send
        </button>
      </div>
    </div>
  );
}
