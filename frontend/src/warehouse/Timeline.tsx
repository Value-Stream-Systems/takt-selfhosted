import { Fragment } from 'react';
import type { Json } from './api';
import { hhmm } from './api';

type Props = {
  data: Json; // { now, start, end, lanes: [{ id, group, label, hint, bars, markers }] }
  onOpen?: (tab: string) => void;
};

const ms = (iso: string) => new Date(iso).getTime();

/** The day on one clock: dock doors, pick waves, production staging. */
export default function Timeline({ data, onOpen }: Props) {
  const t0 = ms(data.start);
  const t1 = ms(data.end);
  const pct = (iso: string) => Math.max(0, Math.min(100, ((ms(iso) - t0) / (t1 - t0)) * 100));
  const hours: string[] = [];
  for (let t = t0; t <= t1; t += 3600_000) hours.push(new Date(t).toISOString());
  const nowPct = pct(data.now);
  let lastGroup = '';

  return (
    <div className="tl">
      <div className="tl-head">
        <div className="tl-label" />
        <div className="tl-track">
          {hours.map((_, i) => (
            <span key={i} className="tl-hour" style={{ left: `${(i / (hours.length - 1)) * 100}%` }}>
              {String(new Date(t0 + i * 3600_000).getHours()).padStart(2, '0')}
            </span>
          ))}
        </div>
      </div>
      {data.lanes.map((lane: Json) => {
        const header = lane.group !== lastGroup ? lane.group : '';
        lastGroup = lane.group;
        return (
          <div key={lane.id}>
            {header && <div className="tl-group">{header}</div>}
            <div className="tl-row">
              <div className="tl-label">
                <b>{lane.label}</b>
                {lane.hint && <span>{lane.hint}</span>}
              </div>
              <div className="tl-track">
                {hours.map((_, i) => (
                  <i key={i} className="tl-grid" style={{ left: `${(i / (hours.length - 1)) * 100}%` }} />
                ))}
                {(lane.markers ?? []).map((m: Json) => (
                  <span key={m.at} className="tl-marker" style={{ left: `${pct(m.at)}%` }} title={`${m.label} ${hhmm(m.at)}`}>
                    <em>{hhmm(m.at)}</em>
                  </span>
                ))}
                {lane.bars.map((b: Json) => {
                  const left = pct(b.start);
                  const width = Math.max(pct(b.end) - left, 0.9);
                  const narrow = width < 7; // too short to hold its own name: write it beside the bar
                  return (
                    <Fragment key={b.id}>
                      <button
                        className={`tl-bar k-${b.kind} ${b.issue ? 'issue' : ''}`}
                        style={{ left: `${left}%`, width: `${width}%` }}
                        title={`${b.label} · ${hhmm(b.start)}–${hhmm(b.end)}\n${b.detail}${b.issue ? `\n⚠ ${b.issue}` : ''}`}
                        onClick={() => onOpen?.(b.tab)}
                      >
                        {!narrow && <span>{b.label}</span>}
                      </button>
                      {narrow && <span className="tl-out" style={{ left: `${left + width}%` }}>{b.label}</span>}
                    </Fragment>
                  );
                })}
                <i className="tl-now" style={{ left: `${nowPct}%` }} />
              </div>
            </div>
          </div>
        );
      })}
      <div className="tl-foot">
        <span className="tl-key k-in">Inbound truck</span>
        <span className="tl-key k-out">Outbound load</span>
        <span className="tl-key k-ok">Wave on time</span>
        <span className="tl-key k-at_risk">Tight</span>
        <span className="tl-key k-late">Misses cut-off</span>
        <span className="tl-key k-released">Released</span>
        <span className="tl-key now">Now {hhmm(data.now)}</span>
      </div>
    </div>
  );
}
