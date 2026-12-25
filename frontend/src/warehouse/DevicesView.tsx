import { useEffect, useMemo, useState } from 'react';
import qrcode from 'qrcode-generator';
import type { Json } from './api';
import { authApi, dayLabel, hhmm, useData } from './api';
import { Empty, Loading, Pill, Section, Tile, runner } from './ui';
import type { ViewProps } from './ui';

function Qr({ text }: { text: string }) {
  const svg = useMemo(() => {
    const qr = qrcode(0, 'M');
    qr.addData(text);
    qr.make();
    return qr.createSvgTag({ cellSize: 6, margin: 3, scalable: true });
  }, [text]);
  // the library returns markup it built itself from the pairing text; nothing user-typed is in it
  return <div className="dv-qr" dangerouslySetInnerHTML={{ __html: svg }} />;
}

function ago(ts: string, today: string): string {
  if (!ts) return 'never';
  return `${dayLabel(ts, today)} ${hhmm(ts)}`;
}

/** Pair scanners, revoke them, and set worker PINs. */
export function DevicesView(p: ViewProps) {
  const devices = useData<Json>('/api/auth/devices', p.version);
  const pins = useData<Json>('/api/auth/workers', p.version);
  const workers = useData<Json[]>('/workers', p.version);
  const [pairing, setPairing] = useState<Json | null>(null);
  const [left, setLeft] = useState(0);
  const [pinFor, setPinFor] = useState<Json | null>(null);
  const [pin, setPin] = useState('');
  const run = runner(p);
  const known = devices.data?.devices?.length ?? 0;

  useEffect(() => {
    if (!pairing) return;
    const tick = () => setLeft(Math.max(0, Math.round((pairing.deadline - Date.now()) / 1000)));
    tick();
    const t = window.setInterval(tick, 1000);
    return () => window.clearInterval(t);
  }, [pairing]);
  // while a code is showing, watch for the scanner that uses it
  useEffect(() => {
    if (!pairing) return;
    const t = window.setInterval(p.bump, 3000);
    return () => window.clearInterval(t);
  }, [pairing, p.bump]);
  useEffect(() => {
    if (pairing && (left === 0 || known > pairing.known)) {
      if (known > pairing.known) p.notify('Scanner paired');
      setPairing(null);
    }
  }, [left, known, pairing, p]);

  if (!devices.data || !workers.data) return <Loading error={devices.error || workers.error} />;
  const on = devices.data.auth !== 'off';
  const list: Json[] = devices.data.devices;
  const pinState: Record<string, Json> = pins.data?.pins ?? {};
  const withPin = workers.data.filter((w) => pinState[w.badge]?.has_pin).length;

  const startPairing = async () => {
    try {
      const issued = await authApi('/pairings', { method: 'POST' });
      // count down on this browser's clock: the server's time zone may differ
      setLeft(issued.minutes * 60);
      setPairing({ ...issued, known, deadline: Date.now() + issued.minutes * 60_000 });
    } catch (e) {
      p.notify(e instanceof Error ? e.message : String(e), 'bad');
    }
  };

  return (
    <>
      <div className="w-tiles">
        <Tile label="Sign-in" value={on ? 'Required' : 'Off'} tone={on ? 'ok' : 'warn'}
          sub={on ? 'Microsoft Entra for the office, paired scanners on the floor' : 'anyone who can reach this address can use Takt'} />
        <Tile label="Paired scanners" value={list.length} sub={`${list.filter((d) => d.badge).length} in use now`} />
        <Tile label="Workers with a PIN" value={`${withPin} / ${workers.data.length}`}
          tone={on && withPin < workers.data.length ? 'warn' : 'mute'} sub={on ? 'needed to sign in on a scanner' : 'not asked for while sign-in is off'} />
      </div>
      {!on && (
        <div className="w-notice">
          Sign-in is off on this instance, so scanners work without pairing and workers without a PIN. It turns on when
          the Microsoft Entra settings are present. You can still pair scanners and set PINs now, ready for the switch.
        </div>
      )}
      <Section
        title="Scanners"
        hint="Each scanner is paired once and then identifies itself with its own token. Revoke a lost or retired scanner and it stops working at once."
        actions={<button className="w-btn primary" onClick={() => void startPairing()}>Pair a scanner</button>}
      >
        {pairing && (
          <div className="dv-pair">
            <Qr text={pairing.uri} />
            <div>
              <h3>Scan this with the Takt app on the scanner</h3>
              <p>Or type these into the app:</p>
              <p className="dim">Takt address</p>
              <div className="dv-addr">{new URLSearchParams(pairing.uri.split('?')[1]).get('u')}</div>
              <p className="dim">Pairing code</p>
              <div className="dv-code">{pairing.code}</div>
              <p className="dim">
                Works once. Expires in {Math.floor(left / 60)}:{String(left % 60).padStart(2, '0')}.
              </p>
              <button className="w-btn ghost" onClick={() => setPairing(null)}>Close</button>
            </div>
          </div>
        )}
        {list.length === 0 ? <Empty>No scanners paired yet.</Empty> : (
          <table className="w-table">
            <thead><tr><th>Scanner</th><th>Type</th><th>Paired</th><th>By</th><th>Last seen</th><th>In use by</th><th /></tr></thead>
            <tbody>
              {list.map((d) => (
                <tr key={d.id}>
                  <td><b>{d.name}</b></td><td>{d.platform || '—'}</td><td>{ago(d.created_ts, p.today)}</td>
                  <td>{d.created_by || '—'}</td><td>{ago(d.last_seen_ts, p.today)}</td>
                  <td>{d.worker || d.badge || <span className="dim">nobody</span>}</td>
                  <td className="r">
                    <button className="w-btn" onClick={() => {
                      if (window.confirm(`Revoke ${d.name}? It will have to be paired again before it can be used.`)) {
                        void run(() => authApi(`/devices/${d.id}`, { method: 'DELETE' }), () => `${d.name} revoked`);
                      }
                    }}>Revoke</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
      <Section title="Worker PINs" hint="A worker signs in on a scanner with badge and PIN. Setting a new PIN signs them out everywhere. Five wrong tries lock the badge for five minutes.">
        {pinFor && (
          <form className="w-inline" onSubmit={(e) => {
            e.preventDefault();
            void run(() => authApi(`/workers/${encodeURIComponent(pinFor.badge)}/pin`, { method: 'PUT', body: JSON.stringify({ pin }) }),
              () => `PIN set for ${pinFor.name}`);
            setPinFor(null);
            setPin('');
          }}>
            <b>{pinFor.name}</b>
            <label>New PIN <input autoFocus type="password" inputMode="numeric" pattern="[0-9]{4,8}" title="4 to 8 digits"
              value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 8))} /></label>
            <button className="w-btn primary" disabled={pin.length < 4}>Set PIN</button>
            <button type="button" className="w-btn ghost" onClick={() => { setPinFor(null); setPin(''); }}>Cancel</button>
          </form>
        )}
        <table className="w-table">
          <thead><tr><th>Worker</th><th>Badge</th><th>Role</th><th>PIN</th><th /></tr></thead>
          <tbody>
            {workers.data.map((w) => {
              const s = pinState[w.badge];
              return (
                <tr key={w.badge}>
                  <td><b>{w.name}</b></td><td>{w.badge}</td><td>{w.role}</td>
                  <td>{s?.locked ? <Pill tone="bad">Locked</Pill> : s?.has_pin ? <Pill tone="ok">Set</Pill> : <Pill tone="warn">Not set</Pill>}</td>
                  <td className="r"><button className="w-btn" onClick={() => { setPinFor(w); setPin(''); }}>{s?.has_pin ? 'Reset PIN' : 'Set PIN'}</button></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Section>
    </>
  );
}
