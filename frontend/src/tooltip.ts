// Shared operation tooltip (main board + work-center focus view).
const esc = (v: unknown) =>
  String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);

export function eventTooltipHtml(eventRecord: any): string {
  const list = (vals: string[], color: string) =>
    vals.map((v) => `<span style="color:${color}">${esc(v)}</span>`).join('<br/>');
  const feeds: string[] = eventRecord.getData('feeds') || [];
  const consumes: string[] = eventRecord.getData('consumes') || [];
  const gatedBy: string[] = eventRecord.getData('gatedBy') || [];
  const components: any[] = eventRecord.getData('components') || [];
  const fmt = (n: number) => (n >= 1000 ? Math.round(n).toLocaleString() : String(Math.round(n * 10) / 10));
  const matRows = components
    .map((c) => {
      const covered = c.onHand >= c.need;
      const color = c.made ? '#f5b84e' : covered ? '#7fd4a8' : c.onPo > 0 ? '#ffd166' : '#ff8fa3';
      const supply = c.made
        ? 'made in-house'
        : covered
          ? `OH ${fmt(c.onHand)}`
          : `OH ${fmt(c.onHand)} · PO ${fmt(c.onPo)}${c.nextDate ? ` → ${esc(c.nextDate)}${c.nextPo ? ` (${esc(c.nextPo)})` : ''}` : c.onPo ? '' : ` · lead ${c.leadDays}d`}`;
      return `<tr><td style="padding-right:8px;color:${color}" title="${esc(c.desc)}">${esc(c.item)}</td>` +
        `<td style="text-align:right;padding-right:8px">${fmt(c.need)}</td>` +
        `<td style="color:${color}">${supply}</td></tr>`;
    })
    .join('');
  const matSection = components.length
    ? `<hr style="border-color:#333"/><b>Materials</b> <span style="color:#8a94a6">(need · supply)</span>` +
      `<table style="font-size:11px;border-spacing:0;margin-top:2px">${matRows}</table>`
    : '';
  const progress = eventRecord.getData('progress');
  const orderProgress = eventRecord.getData('orderProgress');
  // machine-by-machine work centers: which machine runs it and the resin color
  const machineId: string = eventRecord.getData('machineId') || '';
  const colorCode: string = eventRecord.getData('color') || '';
  const hex: string = eventRecord.getData('colorHex') || '';
  const swatch = /^#[0-9a-fA-F]{3,8}$/.test(hex)
    ? `<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:${hex};border:1px solid rgba(255,255,255,.45);margin-right:4px;vertical-align:-1px"></span>`
    : '';
  const machineLine =
    machineId || colorCode
      ? `${machineId ? `Machine: <b>${esc(machineId)}</b>` : ''}${machineId && colorCode ? ' · ' : ''}${colorCode ? `Color: ${swatch}${esc(colorCode)}` : ''}<br/>`
      : '';
  return `
    <div style="font-size:12px;line-height:1.5;max-width:340px">
      <b>${esc(eventRecord.name)}</b> — ${esc(eventRecord.getData('operation'))}<br/>
      Item: ${esc(eventRecord.getData('itemNo') || '—')}<br/>
      ${machineLine}
      Due: ${esc((eventRecord.getData('dueDate') || '').slice(0, 10))}
      ${eventRecord.getData('late') ? ' <span style="color:#ff6b81;font-weight:600">LATE</span>' : ''}<br/>
      ${eventRecord.startDate.toLocaleString()} → ${eventRecord.endDate.toLocaleString()}<br/>
      ${eventRecord.getData('pinConflict') ? `<span style="color:#ffd166">⚠ Pin not honored: ${esc(eventRecord.getData('pinConflict'))}</span><br/>` : ''}
      Setup ${Math.round(eventRecord.getData('setupMinutes'))}m ·
      Run ${Math.round(eventRecord.getData('runMinutes'))}m
      ${orderProgress || progress
        ? `<br/>Complete: <b style="color:#7fd4a8">order ${orderProgress || 0}%</b>${progress ? ` · this op ${progress}%` : ''}`
        : ''}
      ${feeds.length ? `<hr style="border-color:#333"/><b>Feeds demand</b><br/>${list(feeds, '#7fd4a8')}` : ''}
      ${consumes.length ? `<hr style="border-color:#333"/><b>Consumes output of</b><br/>${list(consumes, '#f5b84e')}` : ''}
      ${gatedBy.length ? `<hr style="border-color:#333"/><b>Material gated by</b><br/>${list(gatedBy, '#ff8fa3')}` : ''}
      ${matSection}
    </div>`;
}
