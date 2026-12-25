import { useEffect, useState } from 'react';

// Animated brand splash: gantt bars slide in, the time cursor sweeps down,
// the beat dot pulses on the bottleneck row, then the overlay fades away.
export default function Splash() {
  const [phase, setPhase] = useState<'in' | 'out' | 'gone'>('in');

  useEffect(() => {
    const t1 = setTimeout(() => setPhase('out'), 3200);
    const t2 = setTimeout(() => setPhase('gone'), 3950);
    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
    };
  }, []);

  if (phase === 'gone') return null;

  return (
    <div
      className={`splash ${phase === 'out' ? 'splash-out' : ''}`}
      onClick={() => setPhase('out')}
      role="presentation"
    >
      <div className="splash-grid" />
      <div className="splash-center">
        <svg className="splash-logo" viewBox="0 0 64 64" aria-label="Takt logo">
          <defs>
            <linearGradient id="splash-amber" x1="0" y1="0" x2="1" y2="0">
              <stop offset="0" stopColor="#ffb347" />
              <stop offset="1" stopColor="#ff8c42" />
            </linearGradient>
          </defs>
          <rect className="sp-bar sp-bar-1" x="10" y="13" width="44" height="8" rx="4" fill="url(#splash-amber)" />
          <rect className="sp-bar sp-bar-2" x="10" y="27" width="17" height="8" rx="4" fill="#39445a" />
          <rect className="sp-bar sp-bar-3" x="37" y="27" width="17" height="8" rx="4" fill="#39445a" />
          <rect className="sp-bar sp-bar-4" x="10" y="41" width="12" height="8" rx="4" fill="#2c3547" />
          <rect className="sp-bar sp-bar-5" x="42" y="41" width="12" height="8" rx="4" fill="#2c3547" />
          <rect className="sp-cursor" x="29.5" y="13" width="5" height="42" rx="2.5" fill="url(#splash-amber)" />
          <circle className="sp-beat" cx="32" cy="45" r="5.5" fill="#ffb347" />
          <circle className="sp-ring sp-ring-1" cx="32" cy="45" r="6" fill="none" stroke="#ffb347" strokeWidth="2" />
          <circle className="sp-ring sp-ring-2" cx="32" cy="45" r="6" fill="none" stroke="#ffb347" strokeWidth="2" />
        </svg>
        <div className="splash-word">
          {['T', 'A', 'K', 'T'].map((c, i) => (
            <span key={i} style={{ animationDelay: `${0.9 + i * 0.12}s` }}>
              {c}
            </span>
          ))}
        </div>
        <div className="splash-tag">Every machine to the beat of the bottleneck</div>
        <div className="splash-sub">Takt · finite-capacity planning for Business Central</div>
      </div>
    </div>
  );
}
