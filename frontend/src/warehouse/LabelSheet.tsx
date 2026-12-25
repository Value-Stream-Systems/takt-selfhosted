import { useEffect, useRef, useState } from 'react';
import JsBarcode from 'jsbarcode';
import type { Json } from './api';
import { api, configureApi, num } from './api';
import { BADGE_KEY, deviceHeaders } from './device';
import './labels.css';

/** One 4 x 6 inch label for a license plate. A plain plate number is Code 128; a shipping
 *  container code is GS1-128 with application identifier 00, as carriers and retailers read it. */
function Label({ l }: { l: Json }) {
  const bars = useRef<SVGSVGElement>(null);
  useEffect(() => {
    JsBarcode(bars.current, l.sscc ? `00${l.no}` : l.no, {
      format: 'CODE128', ean128: !!l.sscc, displayValue: false, height: 96, width: l.sscc ? 2 : 2.6, margin: 0,
    });
  }, [l]);
  const shipping = !!l.ship_to || l.status === 'staged' || l.status === 'shipped';
  return (
    <div className="lb">
      <div className="lb-head">
        <b>{l.kind}</b>
        <span>{l.location}{l.bin ? ` · ${l.bin}` : ''}</span>
      </div>
      <div className="lb-no">{l.sscc ? <><small>SSCC</small>{l.no.slice(0, 9)}<em>{l.no.slice(9)}</em></> : l.no}</div>
      {shipping && (
        <div className="lb-ship">
          <label>Ship to</label>
          <b>{l.ship_to || '—'}</b>
          <span>{[l.ship_to_city, l.document_no, l.carrier].filter(Boolean).join(' · ')}</span>
        </div>
      )}
      {!shipping && l.document_no && <div className="lb-ship"><label>Received on</label><b>{l.document_no}</b></div>}
      <table className="lb-rows">
        <tbody>
          {l.rows.map((r: Json, i: number) => (
            <tr key={i}>
              <td><b>{r.item_no}</b> {r.description}</td>
              <td>{r.serial ? `sn ${r.serial}` : r.lot ? `lot ${r.lot}` : ''}{r.expiry ? ` exp ${r.expiry}` : ''}</td>
              <td className="r">{num(r.qty)} {r.uom}</td>
            </tr>
          ))}
          {l.rows.length === 0 && <tr><td colSpan={3} className="dim">Nothing on it yet</td></tr>}
          {l.more > 0 && <tr><td colSpan={3} className="dim">and {l.more} more lines</td></tr>}
        </tbody>
      </table>
      <div className="lb-code">
        <svg ref={bars} />
        <span>{l.human}</span>
      </div>
      <div className="lb-foot">{l.plates_on_it > 0 ? `${l.plates_on_it} plate${l.plates_on_it === 1 ? '' : 's'} on it · ` : ''}printed {l.printed}</div>
    </div>
  );
}

/** A sheet of license plate labels, one to a page. Opened from the handheld or the Plates tab. */
export default function LabelSheet({ nos }: { nos: string }) {
  const [labels, setLabels] = useState<Json[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    configureApi({ headers: deviceHeaders, onUnauthorized: () => undefined });
    const badge = new URLSearchParams(window.location.search).get('badge') ?? sessionStorage.getItem(BADGE_KEY) ?? '';
    api(`/plates/labels?nos=${encodeURIComponent(nos)}&badge=${encodeURIComponent(badge)}`)
      .then((r) => setLabels(r.labels))
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [nos]);
  return (
    <div className="lb-sheet">
      <div className="lb-bar">
        <b>{labels ? `${labels.length} label${labels.length === 1 ? '' : 's'}` : 'Labels'}</b>
        <span>4 × 6 in, one to a page. Choose the label printer and "actual size" in the print dialog.</span>
        <button onClick={() => window.print()}>Print</button>
        <a href={`/api/warehouse/plates/labels.zpl?nos=${encodeURIComponent(nos)}`} download="plates.zpl">Zebra file (ZPL)</a>
      </div>
      {error && <div className="lb-error">{error}</div>}
      {labels?.length === 0 && <div className="lb-error">No such plate.</div>}
      {labels?.map((l) => <Label key={l.no} l={l} />)}
    </div>
  );
}
