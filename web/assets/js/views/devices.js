import { icons } from '../ui/icons.js';
import { fmt1, fmt2, fmt0, fmtDate } from '../ui/format.js';
import { reveal, sectionHead, pill, bar, COLORS } from '../ui/components.js';
import { DEVICE, SENSORS } from '../data/fixtures.js';
import { HOUR } from '../store.js';

export function render({ sim }) {
  const r = sim.latest();
  const pw = sim.power();
  const n = sim.readings.length;
  const valid = sim.readings.filter(x => x.flag === 'valid').length;
  const buffered = sim.readings.filter(x => x.buffered).length;
  const calibrated = sim.session.startedAt - 9 * 24 * HOUR;
  const rssi = -61 + Math.round(Math.sin(r.k / 9) * 3);
  const bars = rssi > -60 ? 4 : rssi > -67 ? 3 : 2;

  return `
  <section class="container page-head">
    <div class="eyebrow" ${reveal(0)}>${pill('ok', 'Online')}<span>Last seen <span data-ago="${r.t}"></span></span></div>
    <h1 class="display display--md" ${reveal(1)}>${DEVICE.id}, keeping watch.</h1>
    <p class="lead" ${reveal(2)}>${DEVICE.board} on the outside wall of ${sim.session.barn}. It runs on solar power, writes every reading to its SD card first, and keeps controlling the barn when the network or grid is down.</p>
  </section>

  <section class="container section--tight">
    <div class="health">
      <article class="tile" ${reveal(3)}>
        <header class="tile__head"><h3>${icons.sun}Power</h3>${pw.charging ? '<span class="chip chip--green">Charging</span>' : '<span class="chip">On battery</span>'}</header>
        <div class="big-stat">${fmt0(pw.soc)}<small>%</small></div>
        ${bar(pw.soc / 100, pw.soc < 30 ? COLORS.orange : COLORS.green)}
        <dl class="dl"><div><dt>Battery</dt><dd>${fmt1(pw.volts)} V · 12 V 18 Ah</dd></div><div><dt>Solar</dt><dd>${fmt0(pw.solarW)} W of 100 W</dd></div><div><dt>Without sun</dt><dd>${fmt0(pw.runtimeH)} h (target ≥ 14 h)</dd></div></dl>
      </article>
      <article class="tile" ${reveal(4)}>
        <header class="tile__head"><h3>${icons.wifi}Connectivity</h3><span class="chip chip--green">TLS</span></header>
        <div class="big-stat">${rssi}<small>dBm</small></div>
        <span class="signal">${[1, 2, 3, 4].map(i => `<i class="${i <= bars ? 'is-on' : ''}" style="height:${i * 5 + 4}px"></i>`).join('')}</span>
        <dl class="dl"><div><dt>Transport</dt><dd>${DEVICE.transport}</dd></div><div><dt>GSM fallback</dt><dd>${DEVICE.gsm} · SMS ready</dd></div><div><dt>Network gaps this cure</dt><dd>1 · ${buffered} readings buffered</dd></div></dl>
      </article>
      <article class="tile" ${reveal(5)}>
        <header class="tile__head"><h3>${icons.sd}Storage</h3><span class="chip chip--green">Queue empty</span></header>
        <div class="big-stat">${fmt2((valid / n) * 100)}<small>%</small></div>
        <span class="muted small">Data completeness · target ≥ 98%</span>
        <dl class="dl"><div><dt>Readings this cure</dt><dd>${n.toLocaleString()}</dd></div><div><dt>Upload queue</dt><dd>0 waiting</dd></div><div><dt>SD card</dt><dd>${fmt0(38 + n * 0.004)} MB of 16 GB</dd></div></dl>
      </article>
      <article class="tile" ${reveal(6)}>
        <header class="tile__head"><h3>${icons.chip}Firmware</h3><span class="chip">Signed</span></header>
        <div class="big-stat">${DEVICE.firmware}</div>
        <span class="muted small">Previous ${DEVICE.previousFirmware} kept for rollback</span>
        <dl class="dl"><div><dt>Updates</dt><dd>Only between cures</dd></div><div><dt>Clock</dt><dd>RTC, battery-backed</dd></div><div><dt>Sampling</dt><dd>Every 5 min · 3-sample median</dd></div></dl>
      </article>
    </div>
  </section>

  <section class="container section">
    ${sectionHead('Sensor health.', 'Every value is range-checked, calibrated and flagged before it can drive control.')}
    <div class="card table-card" ${reveal(1)}>
      <table class="table">
        <thead><tr><th>Sensor</th><th>Model · bus</th><th>Position</th><th class="num-col">Reading</th><th class="num-col">Offset</th><th>Calibrated</th><th>Health</th></tr></thead>
        <tbody>${SENSORS.map(s => {
          const suspect = r.flag !== 'valid' && r.flagSensor === s.key;
          const v = r[s.key];
          const f = s.key === 'airflow' ? fmt2 : s.key === 'smoke' || s.key === 'rh' ? fmt0 : fmt1;
          return `<tr>
            <td><b>${s.name}</b></td>
            <td>${s.model} · ${s.bus}</td>
            <td>${s.position}</td>
            <td class="num-col">${f(v)}${s.unit}</td>
            <td class="num-col">${s.offset > 0 ? '+' : ''}${s.offset}${s.unit}</td>
            <td>${fmtDate(calibrated)}</td>
            <td>${suspect ? pill('watch', 'Suspect') : pill('ok', 'Valid')}</td>
          </tr>`;
        }).join('')}</tbody>
      </table>
    </div>
  </section>`;
}
