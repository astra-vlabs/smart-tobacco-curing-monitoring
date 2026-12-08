// Live cross-section of the barn (blueprint §9.2). Leaves turn from green to cured
// orange as the cure progresses; the fan, roof vent and burner reflect relay state;
// sensor hotspots sit where the probes are physically mounted.

import { fmt1, fmt2, fmt0 } from './format.js';

const VW = 640, VH = 520;
const RAILS = [206, 246, 286, 326, 366];
const LEAF_X = Array.from({ length: 24 }, (_, i) => 178 + i * 10.6);

// Fixed per-leaf thresholds so the same leaves cure first on every render.
const THRESHOLDS = (() => {
  let s = 7;
  const r = () => ((s = (s * 16807) % 2147483647) / 2147483647);
  return RAILS.map((_, ri) => LEAF_X.map(() => Math.min(0.98, r() * 0.9 + ri * 0.02)));
})();

const pos = (x, y) => `left:${(x / VW) * 100}%;top:${(y / VH) * 100}%`;

function hotspot({ x, y, side, level, label, value }) {
  return `<div class="hs hs--${side}" style="${pos(x, y)}">
    <i class="hs__dot hs__dot--${level}"></i>
    <div class="hs__label"><span>${label}</span><b>${value}</b></div>
  </div>`;
}

export function barnScene({ progress, controls, assess, reading, overall }) {
  const fanOn = controls.fan.value;
  const blowerOn = controls.blower.value;
  const damper = controls.damper.value;
  const flap = Math.min(80, damper * 0.85);

  const leaves = RAILS.map((y, ri) =>
    `<line class="b-rail" x1="166" y1="${y}" x2="434" y2="${y}"/>` +
    LEAF_X.map((x, li) => {
      const tilt = (((li * 7 + ri * 3) % 5) - 2) * 1.6;
      const len = 23 + ((li * 3 + ri) % 5);
      const cured = THRESHOLDS[ri][li] < progress;
      return `<rect class="b-leaf${cured ? ' is-cured' : ''}" x="${x - 2.6}" y="${y + 2}" width="5.2" height="${len}" rx="2.6" transform="rotate(${tilt} ${x} ${y})"/>`;
    }).join('')
  ).join('');

  const led = overall === 'ok' ? 'g' : 'o';

  return `<div class="barn ${fanOn ? 'is-fan' : ''} ${blowerOn ? 'is-firing' : ''}">
  <svg viewBox="0 0 ${VW} ${VH}" role="img" aria-label="Barn cross-section: fan ${fanOn ? 'running' : 'stopped'}, roof vent ${damper}% open, burner ${blowerOn ? 'firing' : 'resting'}">
    <line class="b-ground" x1="12" y1="470" x2="628" y2="470"/>

    <!-- Solar panel and control unit outside the wall -->
    <line class="b-ink" x1="598" y1="470" x2="598" y2="268"/>
    <polygon class="b-panel" points="546,276 618,242 636,262 564,296"/>
    <line class="b-panel-line" x1="570" y1="264" x2="588" y2="284"/>
    <line class="b-panel-line" x1="594" y1="253" x2="612" y2="273"/>
    <line class="b-cable" x1="598" y1="318" x2="552" y2="318"/>
    <line class="b-cable" x1="450" y1="304" x2="504" y2="304"/>
    <rect class="b-unit" x="504" y="282" width="48" height="66" rx="9"/>
    <rect class="b-screen" x="512" y="292" width="32" height="15" rx="3"/>
    <circle class="b-led ${led === 'g' ? 'is-on' : ''}" cx="516" cy="322" r="3.2" fill="#26593C"/>
    <circle class="b-led ${led === 'o' ? 'is-on is-blink' : ''}" cx="528" cy="322" r="3.2" fill="#CC5933"/>
    <circle class="b-led" cx="540" cy="322" r="3.2" fill="#121513"/>

    <!-- Furnace room -->
    <rect class="b-wall" x="54" y="386" width="96" height="84"/>
    <rect class="b-wall" x="72" y="322" width="18" height="64"/>
    <g class="b-puffs">
      <circle cx="81" cy="310" r="5"/><circle cx="84" cy="300" r="7"/><circle cx="80" cy="288" r="9"/>
    </g>
    <g transform="translate(110 458)">
      <path class="b-flame" d="M0 0C-11-3-10-18 0-32C1-22 12-16 9-5C7 0 3 0 0 0Z"/>
      <path class="b-flame b-flame--inner" d="M0 0C-5-2-5-9 0-16C1-10 6-7 4-2C3 0 1 0 0 0Z"/>
    </g>
    <rect class="b-grate" x="92" y="458" width="38" height="4" rx="2"/>

    <!-- Barn -->
    <rect class="b-wall" x="150" y="178" width="300" height="292"/>
    <polygon class="b-roof" points="134,184 300,92 466,184"/>
    <rect class="b-wall" x="282" y="62" width="36" height="34"/>
    <polyline class="b-roof" points="272,64 300,48 328,64"/>
    <g transform="rotate(${-flap} 300 80)"><line class="b-flap" x1="287" y1="80" x2="313" y2="80"/></g>

    <g class="b-flow">
      <path d="M206 392C222 330 246 250 296 108"/>
      <path d="M300 420C300 340 300 250 300 108"/>
      <path d="M440 458C384 444 352 330 306 108"/>
    </g>

    ${leaves}

    <rect class="b-flue" x="150" y="432" width="278" height="14" rx="7"/>
    <g transform="translate(198 404)">
      <circle class="b-fan-ring" r="17"/>
      <g class="b-fan"><ellipse rx="4.4" ry="11" cy="-7"/><ellipse rx="4.4" ry="11" cy="-7" transform="rotate(120)"/><ellipse rx="4.4" ry="11" cy="-7" transform="rotate(240)"/><circle r="2.6" class="b-hub"/></g>
    </g>
    <rect class="b-inlet" x="446" y="446" width="10" height="20"/>

    <!-- Probes -->
    <line class="b-probe" x1="288" y1="286" x2="288" y2="300"/>
    <line class="b-probe" x1="312" y1="286" x2="312" y2="300"/>
    <rect class="b-wick" x="307" y="304" width="10" height="7" rx="2"/>
    <rect class="b-sensor" x="364" y="190" width="14" height="9" rx="2.5"/>
    <rect class="b-sensor" x="90" y="416" width="14" height="9" rx="2.5"/>
  </svg>
  ${hotspot({ x: 288, y: 302, side: 'l', level: assess.db.level, label: 'Dry bulb', value: `${fmt1(reading.db)}°` })}
  ${hotspot({ x: 312, y: 302, side: 'r', level: assess.wb.level, label: 'Wet bulb', value: `${fmt1(reading.wb)}°` })}
  ${hotspot({ x: 371, y: 195, side: 'r', level: 'ok', label: 'Humidity', value: `${fmt0(reading.rh)}%` })}
  ${hotspot({ x: 446, y: 456, side: 'r', level: assess.airflow.level, label: 'Airflow', value: `${fmt2(reading.airflow)} m/s` })}
  ${hotspot({ x: 97, y: 420, side: 't', level: assess.smoke.level, label: 'Smoke', value: fmt0(reading.smoke) })}
  ${hotspot({ x: 318, y: 74, side: 'r', level: 'ok', label: 'Roof vent', value: `${damper}%` })}
</div>`;
}
