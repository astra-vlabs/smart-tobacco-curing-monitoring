// Live barn: real readings from the Uno controller via the gateway, the ESP32-CAM
// relay, stored history, alerts and device commands. Unlike the simulated pages,
// this view renders once and then patches its slots, so the camera stream and
// charts are never rebuilt on a new reading.

import { icons } from '../ui/icons.js';
import { fmt0, fmt1, fmtTime, fmtDayTime, esc, pct } from '../ui/format.js';
import { pill, dot, reveal, sectionHead, bar, COLORS } from '../ui/components.js';
import { lineChart, extent } from '../ui/chart.js';
import { wetBulb } from '../domain/psychro.js';

export const selfUpdating = true;

const RANGES = [[15, '15 min'], [60, '1 h'], [360, '6 h'], [1440, '24 h']];
const SEVERITY_RANK = { high: 3, medium: 2, low: 1 };
const STAGE_ALERTS = ['db_extreme', 'db_high', 'db_low', 'wb_high', 'wb_low'];

// ---------- derived state ----------

const openAlerts = L => L.alerts.filter(a => !a.resolved_at);
const bySeverity = list => [...list].sort((a, b) => SEVERITY_RANK[b.severity] - SEVERITY_RANK[a.severity]);
const isLegacy = L => !!L.status?.device?.legacy;
const canCommand = L => L.status?.device?.online && !isLegacy(L);

function summary(L) {
  if (L.available === null) return { level: 'watch', word: 'Connecting', title: 'Connecting…', lead: 'Reaching the SmartCure server.' };
  if (L.available === false) {
    return { level: 'act', word: 'Server off', title: 'Live data is off.',
      lead: 'This page needs the SmartCure server, which start.bat runs. The simulated pages still work.' };
  }
  const dev = L.status?.device ?? {};
  const link = dev.link ?? {};
  const open = openAlerts(L);
  if (!dev.last_seen && !L.reading) {
    return { level: 'watch', word: 'Waiting', title: 'Waiting for the controller.',
      lead: `${link.error || 'Connecting to the barn controller'}. Plug the Uno into USB and it is picked up automatically.` };
  }
  if (!dev.online) {
    return { level: 'act', word: 'Offline', title: 'Controller offline.',
      lead: `${link.error ? `${link.error}. ` : ''}The buzzer still works on its own; readings resume when the link is back.` };
  }
  const gas = open.find(a => a.type === 'gas_high');
  if (gas) {
    return { level: 'act', word: 'Gas alarm', title: 'Gas detected.',
      lead: `The MQ-2 reads ${fmt0(L.reading?.gas ?? gas.value)} against the alarm level of ${fmt0(gas.limit_value)}.` };
  }
  const worst = bySeverity(open.filter(a => a.severity !== 'low'))[0];
  if (worst?.severity === 'high') return { level: 'act', word: 'Act now', title: `${worst.title}.`, lead: worst.action };
  if (worst) return { level: 'watch', word: 'Watch', title: 'Check the barn.', lead: `${worst.title}.` };
  const stage = L.status?.stage;
  return { level: 'ok', word: 'Online', title: 'All clear.',
    lead: `Gas is below the alarm level${stage ? ` and the barn is being checked against ${stage.name.toLowerCase()} limits` : ''}. A reading arrives every ${fmt0((dev.interval_ms ?? 2000) / 1000)} s.` };
}

function metricLevel(value, quality, band, alertOpen) {
  if (value == null || quality === 'rejected') return 'act';
  if (alertOpen) return 'act';
  if (quality === 'suspect') return 'watch';
  if (band && (value < band[0] || value > band[1])) return 'watch';
  return 'ok';
}

// ---------- slots ----------

function eyebrow(L) {
  const s = summary(L);
  const dev = L.status?.device;
  const parts = [dev?.name ?? 'Barn controller'];
  if (dev?.link?.port) parts.push(dev.link.port);
  if (dev?.firmware) parts.push(isLegacy(L) ? 'test sketch' : `firmware ${dev.firmware}`);
  return `${pill(s.level, s.word)}<span>${esc(parts.join(' · '))}</span>
    ${L.reading ? `<span class="muted">Updated <span data-ago-live="${L.reading.at}"></span></span>` : ''}
    ${L.available && !L.streaming ? '<span class="chip chip--orange">Reconnecting to live updates…</span>' : ''}`;
}

function callout(L) {
  if (!L.available) {
    return L.available === false ? `<div class="callout callout--watch"><span class="callout__icon">${icons.alert}</span>
      <div class="callout__body"><div class="callout__title">Start SmartCure with start.bat.</div>
      <div class="callout__text">It sets everything up on the first run and opens this page.</div></div>
      <a class="btn btn--ghost" href="#/overview">See the simulated cure</a></div>` : '';
  }
  const dev = L.status?.device ?? {};
  const open = openAlerts(L);
  const gas = open.find(a => a.type === 'gas_high');
  if (gas) {
    const r = L.reading;
    const silenced = r?.mute_s > 0;
    return `<div class="callout callout--act"><span class="callout__icon">${icons.smoke}</span>
      <div class="callout__body"><div class="callout__title">${esc(gas.title)}: ${fmt0(r?.gas ?? gas.value)} (alarm at ${fmt0(gas.limit_value)}).</div>
      <div class="callout__text">${esc(gas.action)}</div></div>
      ${canCommand(L) ? (silenced
        ? `<span class="chip">Buzzer silenced · <span data-countdown-live="${r.at + r.mute_s * 1000}"></span></span>`
        : `<button class="btn btn--light" data-live-action="ack" data-id="${gas.id}">${icons.bell}Silence and acknowledge</button>`)
        : (!gas.ack_at ? `<button class="btn btn--light" data-live-action="ack" data-id="${gas.id}">Acknowledge</button>` : '')}
    </div>`;
  }
  const pending = bySeverity(open).find(a => !a.ack_at && a.severity !== 'low');
  if (pending) {
    const high = pending.severity === 'high';
    return `<div class="callout callout--${high ? 'act' : 'watch'}"><span class="callout__icon">${icons.alert}</span>
      <div class="callout__body"><div class="callout__title">${esc(pending.title)}${pending.value != null ? `: ${fmt1(pending.value)}${esc(pending.unit ?? '')}` : ''}.</div>
      <div class="callout__text">${esc(pending.action)}</div></div>
      <button class="btn ${high ? 'btn--light' : 'btn--accent'}" data-live-action="ack" data-id="${pending.id}">Acknowledge</button></div>`;
  }
  if (!dev.last_seen && !L.reading) {
    const port = dev.link?.configured_port ?? 'COM10';
    return `<div class="callout callout--watch"><span class="callout__icon">${icons.chip}</span>
      <div class="callout__body"><div class="callout__title">Looking for the Uno on ${esc(port)}.</div>
      <div class="callout__text">If it shows up on another port, set SERIAL_PORT at the top of start.bat. Close the Arduino serial monitor; only one program can use the port.</div></div></div>`;
  }
  if (isLegacy(L)) {
    return `<div class="callout callout--watch"><span class="callout__icon">${icons.chip}</span>
      <div class="callout__body"><div class="callout__title">The Uno is running the original test sketch.</div>
      <div class="callout__text">Readings work, but the buzzer can't be silenced from here. Run <b>start.bat --flash</b> to install the SmartCure firmware.</div></div></div>`;
  }
  return '';
}

function readouts(L) {
  const r = L.reading;
  if (!r) {
    return `<div class="live-empty">${icons.clock}<b>No readings yet.</b>
      <span>${L.available === false ? 'The SmartCure server is not running.' : 'They appear here the moment the controller sends one.'}</span></div>`;
  }
  const stage = L.status?.stage;
  const open = openAlerts(L);
  const has = types => open.some(a => types.includes(a.type));
  const tempLevel = metricLevel(r.temp, r.quality.temp, stage?.db, has(['db_extreme', 'db_high', 'db_low']));
  const humLevel = metricLevel(r.hum, r.quality.hum, null, has(['wb_high', 'wb_low']));
  const tiles = [
    metric({
      icon: 'thermo', label: 'Temperature', level: tempLevel, value: r.temp, digits: 1, unit: '°C',
      note: r.notes.temp, quality: r.quality.temp,
      sub: stage ? `Dry bulb · ${stage.name} ${stage.db[0]}–${stage.db[1]}°` : 'Dry bulb · DHT11',
    }),
    metric({
      icon: 'drop', label: 'Humidity', level: humLevel, value: r.hum, digits: 0, unit: '%',
      note: r.notes.hum, quality: r.quality.hum,
      sub: r.wet_bulb != null ? `Wet bulb ${fmt1(r.wet_bulb)}° · depression ${fmt1(r.depression)}°` : 'Wet bulb needs both readings',
    }),
    gasTile(r, open),
    buzzerTile(L, r),
  ];
  if (L.status?.tank?.enabled) tiles.push(waterTile(r, L.status.tank, open));
  return tiles.join('');
}

function metric({ icon, label, level, value, digits, unit, sub, note, quality }) {
  const missing = value == null || quality === 'rejected';
  return `<div class="lm lm--${level}">
    <div class="lm__top"><span class="lm__icon">${icons[icon]}</span>${dot(level)}</div>
    <div class="lm__label">${label}</div>
    <div class="lm__value">${missing ? '<span class="lm__none">No reading</span>' : `${digits ? fmt1(value) : fmt0(value)}<small>${unit}</small>`}</div>
    <div class="lm__sub">${sub}</div>
    ${note ? `<div class="lm__note">${quality === 'rejected' ? 'Rejected' : 'Suspect'}: ${esc(note)}</div>` : ''}
  </div>`;
}

function gasTile(r, open) {
  const thr = r.threshold ?? 400;
  const level = r.gas == null ? 'act' : r.alarm ? 'act' : r.quality.gas === 'suspect' ? 'watch' : 'ok';
  const pctOf = v => Math.max(0, Math.min(100, (v / 1023) * 100));
  return `<div class="lm lm--${level}">
    <div class="lm__top"><span class="lm__icon">${icons.smoke}</span>${dot(level)}</div>
    <div class="lm__label">Gas and smoke</div>
    <div class="lm__value">${r.gas == null ? '<span class="lm__none">No reading</span>' : `${fmt0(r.gas)}<small>/ 1023</small>`}</div>
    <div class="meter ${r.alarm ? 'is-alarm' : ''}" role="img" aria-label="Gas ${r.gas} of 1023, alarm at ${thr}">
      <i style="width:${pctOf(r.gas ?? 0)}%"></i><b style="left:${pctOf(thr)}%"></b>
    </div>
    <div class="lm__sub">${r.alarm ? 'Above' : 'Below'} the alarm level of ${thr}${r.gas_digital != null ? ` · module output ${r.gas_digital}` : ''}</div>
    ${r.notes.gas ? `<div class="lm__note">Suspect: ${esc(r.notes.gas)}</div>` : ''}
  </div>`;
}

// Alerts the Uno beeps for (server: Gateway.beeping_wanted): it sounds gas itself.
const beepingFor = L => bySeverity(openAlerts(L).filter(a => !a.ack_at && a.severity !== 'low'
  && !['gas_high', 'controller_offline'].includes(a.type))).map(a => a.title.toLowerCase());

function buzzerTile(L, r) {
  const silenced = r.mute_s > 0;
  const beeping = !r.alarm && r.alert_level > 0;
  const level = silenced ? 'watch' : r.alarm || r.alert_level === 2 ? 'act' : beeping ? 'watch' : 'ok';
  const word = silenced ? 'Silenced' : r.alarm ? 'Sounding' : beeping ? 'Beeping' : 'Quiet';
  const why = beepingFor(L);
  const dev = L.status?.device ?? {};
  const oldFirmware = dev.online && dev.firmware && !dev.alert_beeps && !isLegacy(L);
  const sub = silenced ? `For <span data-countdown-live="${r.at + r.mute_s * 1000}"></span> more`
    : r.alarm ? 'Gas alarm: a steady tone'
    : beeping ? `${r.alert_level === 2 ? 'Fast' : 'Slow'} beeps${why.length ? ` for ${esc(why.join(', '))}` : ''}. Acknowledge to stop.`
    : dev.alert_beeps ? 'A steady tone for gas, beeps for the other alerts' : 'Sounds on its own when gas passes the alarm level';
  const controls = canCommand(L)
    ? `<div class="lm__actions">
        ${(r.alarm || beeping) && !silenced ? `<button class="btn btn--sm btn--accent" data-live-action="mute">Silence ${fmt0((L.status?.rules?.mute_seconds ?? 300) / 60)} min</button>` : ''}
        ${silenced ? `<button class="btn btn--sm btn--ghost" data-live-action="unmute">Sound again</button>` : ''}
        <button class="btn btn--sm btn--ghost" data-live-action="beep">Test</button>
      </div>`
    : `<div class="lm__sub">${isLegacy(L) ? 'Flash the SmartCure firmware to control it from here.' : 'Controls return when the controller is online.'}</div>`;
  return `<div class="lm lm--${level}">
    <div class="lm__top"><span class="lm__icon ${(r.alarm || beeping) && !silenced ? 'is-ringing' : ''}">${icons.bell}</span>${dot(level)}</div>
    <div class="lm__label">Barn buzzer</div>
    <div class="lm__value lm__value--word">${word}</div>
    <div class="lm__sub">${sub}</div>
    ${oldFirmware ? '<div class="lm__note">Run start.bat --flash so it also beeps for temperature and sensor alerts.</div>' : ''}
    ${controls}
  </div>`;
}

function waterTile(r, tank, open) {
  const w = r.water;
  const low = open.some(a => a.type === 'water_low');
  const ok = w && w.quality !== 'rejected';
  const level = !ok ? 'act' : low ? 'act' : w.quality === 'suspect' ? 'watch' : 'ok';
  const fill = ok ? Math.max(0, Math.min(100, w.level_pct)) : 0;
  return `<div class="lm lm--${level} lm--wide">
    <div class="tank" aria-hidden="true"><i style="height:${fill}%"></i><b style="bottom:${tank.low_pct}%"></b></div>
    <div class="lm__body">
      <div class="lm__label">Water tank</div>
      <div class="lm__value">${ok ? `${fmt0(w.level_pct)}<small>%</small>` : '<span class="lm__none">No reading</span>'}</div>
      <div class="lm__sub">${ok ? `${fmt1(w.volume_l)} L of ${fmt1(w.capacity_l)} L · level ${fmt1(w.level_cm)} cm${w.below_sensor ? ' (at or below the sensor)' : ''}` : 'Check the water-level sensor on A0'}</div>
      ${w?.note && ok ? `<div class="lm__note">Suspect: ${esc(w.note)}</div>` : ''}
    </div>
  </div>`;
}

function camStatus(L) {
  const cam = L.status?.camera;
  if (!cam?.configured) {
    return `<div class="cam__msg">${icons.alert}<b>No camera set up.</b><span>Set CAMERA at the top of start.bat to the ESP32-CAM's IP address.</span></div>`;
  }
  if (cam.connected) {
    return `<span class="cam__live"><i></i>Live${cam.fps ? ` · ${fmt0(cam.fps)} fps` : ''}</span>
      <a class="cam__snap" href="/api/camera/snapshot" download title="Save a photo">${icons.arrowUpRight}Photo</a>`;
  }
  return `<div class="cam__msg">${cam.error ? icons.alert : icons.clock}<b>${cam.error ? 'Camera unavailable' : 'Connecting to the camera…'}</b>
    <span>${esc(cam.error ?? cam.url)}</span>
    ${cam.error ? `<button class="btn btn--sm btn--light" data-live-action="cam-retry">Try again</button>` : ''}</div>`;
}

// ---------- leaf colour (server/leaf.py) ----------

const MIX = [['green', 'Green'], ['yellow', 'Yellow'], ['brown', 'Brown']];

function camLeaf(L) {
  const p = L.leaf?.latest;
  if (!p?.label || !L.status?.camera?.connected) return '';
  return `<span class="leaf-chip"><i style="background:${p.colour ?? 'transparent'}"></i>${p.unsure ? `Unsure · ${esc(p.name)}?` : `${esc(p.name)} leaf`} · ${pct(p.confidence)}</span>`;
}

function leafNow(L) {
  const lf = L.leaf;
  const head = chip => `<header class="tile__head"><h3>${icons.leaf}What the camera sees</h3>${chip}</header>`;
  if (!lf) return `${head('')}<div class="live-empty live-empty--sm">${icons.clock}<b>Leaf colour needs the SmartCure server.</b></div>`;
  if (!lf.available) return `${head('')}<div class="live-empty live-empty--sm">${icons.alert}<b>Leaf colour is off.</b><span>${esc(lf.reason)}</span></div>`;
  const m = lf.model;
  const chip = m ? `<span class="chip chip--green">Model v${m.version}</span>` : '<span class="chip">Not trained yet</span>';
  if (!lf.camera) return `${head(chip)}<div class="live-empty live-empty--sm">${icons.alert}<b>No camera set up.</b><span>Set CAMERA at the top of start.bat.</span></div>`;
  const p = lf.latest;
  if (!p || Date.now() - p.at > 15000) {
    return `${head(chip)}<div class="live-empty live-empty--sm">${icons.clock}<b>${m ? 'Waiting for a camera picture…' : 'Teach the model first.'}</b>
      <span>${m ? 'The leaf is labelled every 2 seconds while the camera streams.' : 'Capture photos of each leaf colour, then train. Until then this shows the colour mix while the camera streams.'}</span></div>`;
  }
  const probs = p.probs ? Object.entries(p.probs).sort((a, b) => b[1] - a[1]) : [];
  return `${head(chip)}
    ${p.label ? `<div class="leaf-hero">
        <i class="leaf-swatch" style="background:${p.colour ?? 'transparent'}" title="Average colour of the leaf in the picture"></i>
        <div><div class="leaf-word">${p.unsure ? 'Unsure' : esc(p.name)}</div>
          <div class="muted">${p.unsure ? `Best guess ${esc(p.name).toLowerCase()} · ` : ''}${pct(p.confidence)} sure</div></div>
      </div>
      <p class="leaf-advice">${esc(p.advice)}</p>
      <ul class="bars bars--stack">${probs.map(([k, v]) => `<li class="${k === p.label ? 'is-strong' : ''}"><span>${esc(lf.labels[k])}</span>${bar(v, k === p.label ? COLORS.green : '#C9CCC9')}<b>${pct(v)}</b></li>`).join('')}</ul>`
      : '<p class="leaf-advice">Not trained yet, so only the colour mix is shown. Teach the model on the right to name the leaf.</p>'}
    <div class="leaf-mix">
      <div class="leaf-mix__label">Colour of the leaf pixels <span class="muted">${pct(p.leaf_share)} of the picture</span></div>
      <div class="mixbar">${MIX.map(([k, name]) => p.mix[k] > 0.005 ? `<i style="width:${p.mix[k] * 100}%;background:${p.colours[k]}" title="${name} ${pct(p.mix[k])}"></i>` : '').join('')}</div>
      <div class="mixkey">${MIX.map(([k, name]) => `<span><i style="background:${p.colours[k] ?? 'transparent'}"></i>${name} ${pct(p.mix[k])}</span>`).join('')}</div>
    </div>`;
}

function trainedLine(lf) {
  const m = lf.model;
  if (!m) return '';
  const photos = Object.values(m.counts).reduce((a, b) => a + b, 0);
  const t = m.test;
  return `<div class="teach__result">
    <b>Model v${m.version}</b> · trained ${fmtDayTime(m.trained_at)} on ${photos} photos.
    ${t ? `Tested on ${t.captures} captures it had not seen: <b>${pct(t.accuracy)} right</b>.
      <div class="teach__recall">${Object.entries(t.recall).map(([k, v]) => `<span class="chip chip--sm ${v >= 0.8 ? 'chip--green' : 'chip--orange'}">${esc(lf.labels[k])} ${pct(v)}</span>`).join('')}</div>
      ${t.untested?.length ? `<div class="muted">Not tested, one capture only: ${t.untested.map(k => esc(lf.labels[k])).join(', ')}.</div>` : ''}`
      : 'Not tested yet: capture each colour at least twice so it can be tested on leaves it has not seen.'}
    ${m.skipped?.length ? `<div class="muted">Left out (fewer than ${lf.min_images} photos): ${m.skipped.map(k => esc(lf.labels[k])).join(', ')}.</div>` : ''}
  </div>`;
}

function leafTeach(L) {
  const lf = L.leaf;
  if (!lf?.available) return '';
  const busy = lf.busy;
  const free = L.available && !busy;
  const ready = Object.values(lf.samples).filter(s => s.images >= lf.min_images).length >= 2;
  const total = Object.values(lf.samples).reduce((a, s) => a + s.images, 0);
  const rows = Object.entries(lf.labels).map(([k, name]) => {
    const s = lf.samples[k];
    return `<li class="teach-row">
      ${s.images ? `<img class="teach-thumb" src="/api/leaf/photo/${k}?v=${encodeURIComponent(s.latest)}" alt="Latest ${esc(name).toLowerCase()} photo">` : '<span class="teach-thumb teach-thumb--empty"></span>'}
      <div class="teach-row__body"><b>${esc(name)}${k === 'none' ? ' <span class="muted">optional</span>' : ''}</b>
        <span class="muted">${s.images ? `${s.images} photos · ${s.captures} capture${s.captures === 1 ? '' : 's'}` : k === 'none' ? 'The empty view, so it can say "no leaf"' : 'No photos yet'}</span></div>
      <button class="btn btn--sm btn--ghost" data-live-action="leaf-capture" data-label="${k}" ${free && lf.camera ? '' : 'disabled'}>${busy === `capturing ${name.toLowerCase()}` ? 'Capturing…' : `${icons.plus}Capture`}</button>
    </li>`;
  }).join('');
  return `<header class="tile__head"><h3>${icons.spark}Teach the model</h3>${busy ? `<span class="chip chip--orange">${esc(busy[0].toUpperCase() + busy.slice(1))}…</span>` : ''}</header>
    <p class="teach__how">Hold one leaf in front of the camera and press Capture. It takes ${lf.burst.frames} photos over ${fmt0(lf.burst.seconds)} s: turn the leaf a little while it runs.
      Capture each colour at least twice, with different leaves, so the model can be tested on leaves it has not seen.</p>
    <ul class="teach">${rows}</ul>
    <div class="teach__actions">
      <button class="btn btn--primary" data-live-action="leaf-train" ${free && ready ? '' : 'disabled'}>${busy === 'training' ? 'Training…' : lf.model ? 'Train again' : 'Train the model'}</button>
      <button class="btn btn--sm btn--ghost" data-live-action="leaf-undo" ${free && total ? '' : 'disabled'}>${icons.undo}Undo last capture</button>
      <button class="btn btn--sm btn--ghost" data-live-action="leaf-clear" ${free && total ? '' : 'disabled'}>Delete all photos</button>
    </div>
    ${ready || lf.model ? '' : `<p class="muted small">Train needs two colours with at least ${lf.min_images} photos each.</p>`}
    ${trainedLine(lf)}`;
}

// The stage whose limits are being edited. Its slot is not re-rendered meanwhile, so
// live updates cannot wipe what is being typed.
let editing = null;

const PRESET_WORD = { demo: 'Demo limits, scaled down for the DHT11 in a room', barn: 'Barn limits from the blueprint',
  custom: 'Edited limits' };

function stagePicker(L) {
  const st = L.status;
  const current = st?.stage?.id ?? '';
  const options = [['', 'Not curing'], ...(st?.stages ?? []).map(s => [s.id, s.name])];
  const stage = st?.stage;
  const params = st?.stages?.find(s => s.id === current);
  const body = !stage
    ? `<p class="muted">Only gas, sensor and connection alerts are active${st?.device?.threshold ? `, with the gas alarm at ${st.device.threshold}` : ''}.
        Pick a stage to check the barn against its limits, or Demo to set limits around the room.</p>`
    : stage.demo ? demoPanel(stage, L)
    : editing === current ? stageForm(current, params, L)
    : stageLimits(current, stage, params, L);
  return `<div class="stage-pick">
    <div class="seg seg--wrap">${options.map(([id, name]) =>
      `<button data-live-action="stage" data-stage="${id}" class="${current === id ? 'is-active' : ''}" ${L.available ? '' : 'disabled'}>${name}</button>`).join('')}</div>
    ${body}
    ${presetLine(st)}
    ${stage && stage.db[1] > 50 ? `<p class="chip chip--orange">${icons.alert}The DHT11 reads up to 50 °C. Fit the DS18B20 probes before ${stage.name.toLowerCase()}.</p>` : ''}
  </div>`;
}

const delayWord = s => (s >= 60 ? `${+(s / 60).toFixed(1)} min` : `${fmt0(s)} s`);
const stageDelay = (p, L) => p.delay_s ?? (L.status?.rules?.persist_minutes ?? 10) * 60;

function stageLimits(id, stage, p, L) {
  const wait = `for ${delayWord(stageDelay(p, L))}`;
  const deg = v => `${fmt1(v)}<small>°C</small>`;
  const off = word => `<span class="limit__off">${word}</span>`;
  const items = [
    ['Too cold below', deg(p.db[0]), wait],
    ['Too hot above', deg(p.db[1]), wait],
    ['Overheating above', deg(p.extreme), 'alerts at once'],
    ['Wet bulb', p.wb ? `${fmt1(p.wb[0])}–${fmt1(p.wb[1])}<small>°C</small>` : off('Off'), p.wb ? wait : 'not checked'],
    ['Gas alarm', p.gas ? fmt0(p.gas) : off('Unchanged'), p.gas ? 'sent to the controller' : 'controller keeps its level'],
  ];
  return `<div class="limits">${items.map(([k, v, sub]) => `<div class="limit"><span>${k}</span><b>${v}</b><small>${sub}</small></div>`).join('')}</div>
    <button class="btn btn--sm btn--ghost" data-live-action="stage-edit" data-stage="${id}">${icons.sliders}Edit the ${esc(stage.name.toLowerCase())} limits</button>`;
}

function stageForm(id, p, L) {
  const field = (name, label, value, step = '0.5', extra = '') => `<label class="field"><span>${label}</span>
    <input name="${name}" type="number" step="${step}" ${extra} value="${value ?? ''}"></label>`;
  return `<form class="limits limits--form" data-live-form="stage-params" data-stage="${id}">
      ${field('db_lo', 'Too cold below, °C', p.db[0])}
      ${field('db_hi', 'Too hot above, °C', p.db[1])}
      ${field('extreme', 'Overheating above, °C', p.extreme)}
      ${field('wb_lo', 'Wet bulb from, °C', p.wb?.[0], '0.5', 'placeholder="Off"')}
      ${field('wb_hi', 'Wet bulb to, °C', p.wb?.[1], '0.5', 'placeholder="Off"')}
      ${field('gas', 'Gas alarm, 50–1023', p.gas, '1', 'min="50" max="1023" placeholder="Unchanged"')}
      ${field('delay_s', 'Alert after, seconds', stageDelay(p, L), '1', 'min="0" max="3600"')}
      <div class="limits__foot">
        <button class="btn btn--sm btn--primary" type="submit">Save</button>
        <button class="btn btn--sm btn--ghost" type="button" data-live-action="stage-cancel">Cancel</button>
        <span class="muted">The DHT11 reads 0–50 °C. Leave the wet bulb empty to switch it off.</span>
      </div>
    </form>`;
}

function presetLine(st) {
  const pr = st?.profile;
  if (!pr) return '';
  return `<div class="preset-line">
    <span class="muted">${PRESET_WORD[pr.preset] ?? 'Stage limits'} · version ${pr.version}${pr.updated_by ? ` · by ${esc(pr.updated_by)}, ${fmtDayTime(pr.updated_at)}` : ''}</span>
    ${pr.preset !== 'demo' ? '<button class="btn btn--sm btn--ghost" data-live-action="stage-preset" data-preset="demo">Use the demo limits</button>' : ''}
    ${pr.preset !== 'barn' ? '<button class="btn btn--sm btn--ghost" data-live-action="stage-preset" data-preset="barn">Use the barn limits</button>' : ''}
  </div>`;
}

// No room reaches the curing stages' 35–71 °C, so Demo sets its limits around the room
// as it was when Demo was picked (server: Gateway._start_demo).
function demoPanel(stage, L) {
  const d = stage.demo;
  const base = L.status?.gas_base;
  const gas = d.gas_threshold
    ? `Gas alarm at ${fmt0(d.gas_threshold)}: the MQ-2 rests at ${fmt0(d.gas_rest)}.${base ? ` It goes back to ${fmt0(base)} at Not curing.` : ''}`
    : 'The gas alarm level is unchanged.';
  return `<p class="muted">Limits set around the room at ${fmt1(d.room)} °C (${fmtTime(d.at)}): too cold below ${fmt1(stage.db[0])} °C,
      too hot above ${fmt1(stage.db[1])} °C, each after ${fmt0(stage.persist_s)} s; overheating above ${fmt1(stage.extreme)} °C at once. ${gas}</p>
    <div class="demo-try">
      <span class="chip">${icons.thermo}Hotter: breathe on the DHT11</span>
      <span class="chip">${icons.drop}Colder: an ice pack in a bag beside it</span>
      <span class="chip">${icons.smoke}Gas: a puff from an unlit lighter at the MQ-2</span>
    </div>
    <button class="btn btn--sm btn--ghost" data-live-action="stage" data-stage="demo" ${L.available ? '' : 'disabled'}>${icons.undo}Re-centre on the room now</button>`;
}

function alertsList(L) {
  const list = [...L.alerts].sort((a, b) => (!!a.resolved_at - !!b.resolved_at) || b.opened_at - a.opened_at).slice(0, 8);
  const open = openAlerts(L).length;
  return `<header class="tile__head"><h3>Alerts</h3><span class="chip ${open ? 'chip--orange' : 'chip--green'}">${open} open</span></header>
    ${list.length ? `<ul class="alert-minis">${list.map(a => `
      <li class="alert-mini ${a.resolved_at ? '' : 'is-open'}">
        <span class="sev-dot sev-dot--${a.severity}" title="${a.severity}"></span>
        <div class="alert-mini__body">
          <div class="alert-mini__title">${esc(a.title)}${a.value != null ? ` · ${a.unit === '°' ? fmt1(a.value) : fmt0(a.value)}${esc(a.unit ?? '')}` : ''}</div>
          <div class="alert-mini__meta">${fmtDayTime(a.opened_at)} ·
            ${a.resolved_at ? `<span class="status status--done">${icons.check}Resolved ${fmtTime(a.resolved_at)}</span>`
              : a.ack_at ? `<span class="status status--ack">${icons.check}Acknowledged by ${esc(a.ack_by)}</span>`
              : `<span class="status status--open">Open</span>`}
          </div>
          ${!a.resolved_at ? `<div class="alert-mini__action">${esc(a.action)}</div>` : ''}
        </div>
        ${!a.resolved_at && !a.ack_at ? `<button class="btn btn--sm btn--primary" data-live-action="ack" data-id="${a.id}">Acknowledge</button>` : ''}
      </li>`).join('')}</ul>`
      : `<div class="live-empty live-empty--sm">${icons.check}<b>No alerts yet.</b><span>Gas, sensor and connection problems appear here.</span></div>`}`;
}

function deviceCard(L) {
  const st = L.status;
  const dev = st?.device ?? {};
  const link = dev.link ?? {};
  const linkWord = { connected: 'Connected', waiting: 'Waiting', searching: 'Searching', error: 'Error',
    disconnected: 'Disconnected', starting: 'Starting', stopped: 'Stopped' }[link.state] ?? '—';
  const uptime = dev.uptime_ms != null ? fmtUptime(dev.uptime_ms) : '—';
  const rows = [
    ['Serial port', `${esc(link.port ?? link.configured_port ?? '—')} · ${linkWord}`],
    ['Firmware', dev.firmware ? (isLegacy(L) ? 'Original test sketch' : esc(dev.firmware)) : '—'],
    ['Sampling', dev.interval_ms ? `Every ${fmt1(dev.interval_ms / 1000)} s` : '—'],
    ['Lines received', link.lines_ok != null ? `${link.lines_ok.toLocaleString()}${link.lines_bad ? ` · ${link.lines_bad} corrupted, discarded` : ' · none corrupted'}` : '—'],
    ['Controller uptime', uptime],
    ['Camera', st?.camera?.configured ? (st.camera.connected ? `Streaming · ${st.camera.viewers} viewer${st.camera.viewers === 1 ? '' : 's'}` : esc(st.camera.error ?? 'Idle')) : 'Not set up'],
    ['Water-level sensor', st?.tank?.enabled ? `Fitted · ${fmt1(st.tank.capacity_l)} L tank` : 'Not fitted'],
  ];
  return `<header class="tile__head"><h3>${icons.chip}Barn controller</h3>${pill(dev.online ? 'ok' : 'act', dev.online ? 'Online' : 'Offline')}</header>
    <dl class="dl dl--flush">${rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join('')}</dl>
    <form class="thr" data-live-form="threshold">
      <label for="thr-input">Gas alarm level</label>
      <div class="thr__row">
        <input id="thr-input" type="number" min="50" max="1023" step="1" value="${dev.threshold ?? 400}" ${canCommand(L) && !st?.stage?.gas ? '' : 'disabled'}>
        <button class="btn btn--sm btn--ghost" type="submit" ${canCommand(L) && !st?.stage?.gas ? '' : 'disabled'}>Save</button>
      </div>
      <span class="muted small">${st?.stage?.gas
        ? `Set by the ${esc(st.stage.name.toLowerCase())} stage${st.gas_base ? `; back to ${fmt0(st.gas_base)} at Not curing` : ''}. Change it in the stage's limits.`
        : 'Verified on the hardware at 400. Stored on the controller, so it survives power cuts.'}</span>
    </form>
    <a class="tile__link" href="/api/export.csv?hours=24" download>Download the last 24 hours as CSV${icons.arrow}</a>`;
}

function fmtUptime(ms) {
  const s = Math.floor(ms / 1000);
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min ${s % 60} s`;
}

const SLOTS = { eyebrow, headline: L => summary(L).title, lead: L => summary(L).lead, callout, readouts,
  'cam-status': camStatus, 'cam-leaf': camLeaf, 'leaf-now': leafNow, 'leaf-teach': leafTeach,
  stage: stagePicker, alerts: alertsList, device: deviceCard,
  ranges: L => RANGES.map(([m, label]) => `<button data-live-action="range" data-minutes="${m}" class="${L.range === m ? 'is-active' : ''}">${label}</button>`).join('') };

// ---------- page ----------

export function render(state) {
  const L = state.live.state;
  const cam = L.status?.camera;
  return `
  <section class="container page-head live-head">
    <div class="eyebrow" ${reveal(0)} data-slot="eyebrow">${eyebrow(L)}</div>
    <h1 class="display display--md" ${reveal(1)} data-slot="headline">${summary(L).title}</h1>
    <p class="lead" ${reveal(2)} data-slot="lead">${summary(L).lead}</p>
    <div ${reveal(3)} data-slot="callout">${callout(L)}</div>
  </section>

  <section class="container section--tight">
    <div class="live-grid">
      <article class="cam" ${reveal(4)}>
        <div class="cam__frame">
          ${cam?.configured ? '<img class="cam__img" src="/api/camera/stream" alt="Live view inside the barn" data-cam>' : ''}
          <div class="cam__overlay" data-slot="cam-status">${camStatus(L)}</div>
          <div class="cam__leaf" data-slot="cam-leaf">${camLeaf(L)}</div>
        </div>
      </article>
      <div class="live-readouts" ${reveal(5)} data-slot="readouts">${readouts(L)}</div>
    </div>
  </section>

  <section class="container section">
    ${sectionHead('Leaf colour.', 'The camera tells green, yellow and dried leaf apart. Teach it with your own leaves.')}
    <div class="leaf-grid">
      <article class="tile tile--white" ${reveal(1)} data-slot="leaf-now">${leafNow(L)}</article>
      <article class="tile" ${reveal(2)} data-slot="leaf-teach">${leafTeach(L)}</article>
    </div>
  </section>

  <section class="container section">
    ${sectionHead('Minute by minute.', 'Every reading is stored with its quality flag.',
      `<div class="seg" data-slot="ranges">${SLOTS.ranges(L)}</div>`)}
    <div class="grid-2" ${reveal(1)}>
      <article class="tile tile--white">
        <header class="tile__head"><h3>Dry and wet bulb</h3>
          <span class="legend"><span><i class="swatch" style="background:${COLORS.green}"></i>Dry bulb</span><span><i class="swatch" style="background:${COLORS.orange}"></i>Wet bulb</span></span></header>
        <div class="chart" id="live-temp"></div>
      </article>
      <article class="tile tile--white">
        <header class="tile__head"><h3>Relative humidity</h3><span class="muted">DHT11 · 20–90 % range</span></header>
        <div class="chart" id="live-hum"></div>
      </article>
    </div>
    <article class="tile tile--white live-gas" ${reveal(2)}>
      <header class="tile__head"><h3>Gas and smoke</h3><span class="legend"><span><i class="swatch" style="background:${COLORS.ink}"></i>MQ-2 peak</span><span><i class="swatch swatch--alarm"></i>Alarm sounding</span></span></header>
      <div class="chart" id="live-gas"></div>
    </article>
  </section>

  <section class="container section">
    ${sectionHead('Monitoring against.', 'Each stage has its own limits. Pick one and the barn is checked against it.')}
    <div ${reveal(1)} data-slot="stage">${stagePicker(L)}</div>
  </section>

  <section class="container section">
    ${sectionHead('Alerts and the controller.', 'Acknowledging a gas alarm also silences the barn buzzer.')}
    <div class="live-bottom">
      <article class="tile" ${reveal(1)} data-slot="alerts">${alertsList(L)}</article>
      <article class="tile tile--white" ${reveal(2)} data-slot="device">${deviceCard(L)}</article>
    </div>
  </section>`;
}

export function mount(root, state, { enter }) {
  const live = state.live;
  const L = live.state;
  const charts = {};
  const cache = {};
  let chartTimer = null;

  const patch = (names, force = false) => names.forEach(name => {
    if (name === 'stage' && editing && !force) return;
    const el = root.querySelector(`[data-slot="${name}"]`);
    if (!el) return;
    const html = SLOTS[name](L);
    if (cache[name] !== html) { cache[name] = html; el.innerHTML = html; }
  });

  const drawCharts = animate => {
    const configs = chartConfigs(L, animate);
    for (const [id, cfg] of Object.entries(configs)) {
      const el = root.querySelector(`#${id}`);
      if (!el) continue;
      if (charts[id]) charts[id].update(cfg); else charts[id] = lineChart(el, cfg);
    }
  };
  const scheduleCharts = () => {
    if (chartTimer) return;
    chartTimer = setTimeout(() => { chartTimer = null; drawCharts(false); }, 1500);
  };

  // A full rebuild is only needed when the page's structure changes: the first
  // snapshot arrives, or a camera appears that the skeleton had no <img> for.
  const rebuild = () => {
    Object.values(charts).forEach(c => c.destroy());
    Object.keys(charts).forEach(k => delete charts[k]);
    Object.keys(cache).forEach(k => delete cache[k]);
    root.innerHTML = render(state);
    drawCharts(false);
    bindCamera(root);
  };

  drawCharts(enter);
  bindCamera(root);

  const unsubscribe = live.subscribe(kind => {
    const cameraAppeared = L.status?.camera?.configured && !root.querySelector('[data-cam]');
    if (kind === 'all' || cameraAppeared) { rebuild(); return; }
    if (kind === 'leaf') { patch(['leaf-now', 'leaf-teach', 'cam-leaf']); return; }
    patch(['eyebrow', 'headline', 'lead', 'callout', 'readouts', 'cam-status', 'cam-leaf', 'leaf-now', 'leaf-teach',
      'device', 'stage', 'alerts', 'ranges']);
    if (kind === 'history') drawCharts(false);
    else if (kind === 'reading') scheduleCharts();
  });

  const onClick = async e => {
    const el = e.target.closest('[data-live-action]');
    if (!el) return;
    const action = el.dataset.liveAction;
    el.disabled = true;
    let res = { ok: true };
    if (action === 'ack') res = await live.acknowledge(Number(el.dataset.id));
    else if (action === 'mute') res = await live.command('mute', L.status?.rules?.mute_seconds ?? 300);
    else if (action === 'unmute') res = await live.command('unmute');
    else if (action === 'beep') res = await live.command('beep');
    else if (action === 'stage-edit' || action === 'stage-cancel') {
      editing = action === 'stage-edit' ? el.dataset.stage : null;
      patch(['stage'], true);
      root.querySelector('[data-live-form="stage-params"] input')?.focus();
      return;
    }
    else if (action === 'stage-preset') {
      const name = el.dataset.preset === 'barn' ? 'barn (blueprint)' : 'demo';
      if (!confirm(`Replace every stage's limits with the ${name} values?`)) { el.disabled = false; return; }
      editing = null;
      res = await live.setPreset(el.dataset.preset);
    }
    else if (action === 'stage') {
      editing = null;
      res = await live.setStage(el.dataset.stage || null);
      if (res.ok && el.dataset.stage === 'demo' && L.range !== 15) await live.loadHistory(15).catch(() => {});
    }
    else if (action === 'range') { await live.loadHistory(Number(el.dataset.minutes)).catch(() => {}); patch(['ranges']); }
    else if (action === 'leaf-capture') res = await live.leaf('capture', { label: el.dataset.label });
    else if (action === 'leaf-train') res = await live.leaf('train');
    else if (action === 'leaf-undo') res = await live.leaf('undo');
    else if (action === 'leaf-clear') {
      if (!confirm('Delete all leaf photos? Trained models are kept.')) { el.disabled = false; return; }
      res = await live.leaf('clear');
    }
    else if (action === 'cam-retry') { const img = root.querySelector('[data-cam]'); if (img) img.src = `/api/camera/stream?t=${Date.now()}`; }
    el.disabled = false;
    if (!res.ok) toast(res.error, 'error');
    else if (action === 'ack' && res.data?.muted?.ok) toast(`Alert acknowledged and buzzer silenced for ${fmt0((L.status?.rules?.mute_seconds ?? 300) / 60)} minutes.`);
    else if (action === 'ack') toast('Alert acknowledged.');
    else if (action === 'beep') toast('Buzzer test sent.');
    else if (action === 'leaf-capture') toast(`Saved ${res.data.result.images} photos of ${el.dataset.label === 'none' ? 'the empty view' : `${L.leaf.labels[el.dataset.label].toLowerCase()} leaf`}.`);
    else if (action === 'leaf-train') {
      const m = res.data.result;
      toast(m.test ? `Model v${m.version} trained: ${pct(m.test.accuracy)} right on captures it had not seen.`
        : `Model v${m.version} trained. Capture each colour twice to test it.`);
    }
    else if (action === 'leaf-undo') toast(`Deleted the last ${L.leaf.labels[res.data.result.label].toLowerCase()} capture (${res.data.result.images} photos).`);
    else if (action === 'leaf-clear') toast('All leaf photos deleted.');
    else if (action === 'stage') toast(res.data?.note || (el.dataset.stage ? `Now monitoring against ${el.textContent.trim().toLowerCase()} limits.` : 'Stage cleared.'));
    else if (action === 'stage-preset') toast(`${el.dataset.preset === 'barn' ? 'Barn' : 'Demo'} limits in use (version ${res.data.version}).${res.data.note ? ` ${res.data.note}` : ''}`);
  };

  const onSubmit = async e => {
    const limits = e.target.closest('[data-live-form="stage-params"]');
    if (limits) {
      e.preventDefault();
      const params = Object.fromEntries([...new FormData(limits)].map(([k, v]) => [k, v.trim() === '' ? null : Number(v)]));
      const res = await live.setStageParams(limits.dataset.stage, params);
      if (!res.ok) { toast(res.error, 'error'); return; }
      editing = null;
      patch(['stage'], true);
      toast(`Limits saved as version ${res.data.version}.${res.data.note ? ` ${res.data.note}` : ''}`);
      return;
    }
    const form = e.target.closest('[data-live-form="threshold"]');
    if (!form) return;
    e.preventDefault();
    const value = Number(form.querySelector('input').value);
    if (!Number.isInteger(value) || value < 50 || value > 1023) { toast('The alarm level must be a whole number from 50 to 1023.', 'error'); return; }
    const res = await live.command('threshold', value);
    toast(res.ok ? `Gas alarm level set to ${value}.` : res.error, res.ok ? 'ok' : 'error');
  };

  root.addEventListener('click', onClick);
  root.addEventListener('submit', onSubmit);
  return () => {
    editing = null;
    unsubscribe();
    clearTimeout(chartTimer);
    Object.values(charts).forEach(c => c.destroy());
    root.removeEventListener('click', onClick);
    root.removeEventListener('submit', onSubmit);
    // Stop pulling the MJPEG stream when leaving the page.
    root.querySelectorAll('[data-cam]').forEach(img => { img.src = ''; });
  };
}

function bindCamera(root) {
  const img = root.querySelector('[data-cam]');
  if (!img) return;
  img.addEventListener('error', () => {
    img.classList.add('is-broken');
    setTimeout(() => { img.classList.remove('is-broken'); img.src = `/api/camera/stream?t=${Date.now()}`; }, 5000);
  });
  img.addEventListener('load', () => img.classList.add('is-playing'));
}

// ---------- charts ----------

function chartConfigs(L, animate) {
  const now = Date.now();
  const windowStart = now - L.range * 60 * 1000;
  const pts = L.history.filter(p => p.t >= windowStart);
  // A new install has only minutes of data: start at the first reading (at least
  // a 5-minute span) instead of squeezing it against the right edge of the window.
  const x0 = pts.length ? Math.max(windowStart, Math.min(pts[0].t, now - 5 * 60 * 1000)) : windowStart;
  const stage = L.status?.stage;
  const wb = pts.map(p => (p.temp != null && p.hum != null ? Math.round(wetBulb(p.temp, p.hum) * 10) / 10 : null));
  const xs = pts.map(p => p.t);
  const empty = !pts.length;

  const tempValues = [...pts.map(p => p.temp), ...wb, ...(stage ? [...stage.db, ...(stage.wb ?? []), stage.extreme] : [])];
  const [tlo, thi] = empty && !stage ? [15, 40] : extent(tempValues, 1);
  const temp = {
    label: 'Dry and wet bulb temperature', height: 260, animate, x: [x0, now], y: [Math.floor(tlo), Math.ceil(thi)],
    yFormat: v => `${v}°`,
    bands: stage ? [
      { x0, x1: now, y0: stage.db[0], y1: stage.db[1], fill: COLORS.green, opacity: 0.075 },
      ...(stage.wb ? [{ x0, x1: now, y0: stage.wb[0], y1: stage.wb[1], fill: COLORS.orange, opacity: 0.085 }] : []),
    ] : [],
    hlines: stage ? [{ y: stage.extreme, color: COLORS.orange, label: `Overheating above ${fmt1(stage.extreme)}°`, align: 'start' }] : [],
    lines: [
      { points: pts.map((p, i) => [p.t, wb[i]]), color: COLORS.orange, width: 2, endDot: true },
      { points: pts.map(p => [p.t, p.temp ?? null]), color: COLORS.green, width: 2.25, endDot: true },
    ],
    hover: {
      xs, colors: [COLORS.green, COLORS.orange], values: i => [pts[i].temp ?? null, wb[i]],
      html: i => `<div class="tt__time">${fmtDayTime(pts[i].t)}</div>
        <div class="tt__row"><i style="background:${COLORS.green}"></i>Dry bulb<b>${pts[i].temp != null ? `${fmt1(pts[i].temp)}°` : '—'}</b></div>
        <div class="tt__row"><i style="background:${COLORS.orange}"></i>Wet bulb<b>${wb[i] != null ? `${fmt1(wb[i])}°` : '—'}</b></div>`,
    },
  };

  const [hlo, hhi] = empty ? [0, 100] : extent(pts.map(p => p.hum), 5);
  const hum = {
    label: 'Relative humidity', height: 260, animate, x: [x0, now], y: [Math.max(0, Math.floor(hlo)), Math.min(100, Math.ceil(hhi))],
    yFormat: v => `${v}%`,
    lines: [{ points: pts.map(p => [p.t, p.hum ?? null]), color: COLORS.ink, width: 2, area: 0.05, endDot: true }],
    hover: {
      xs, colors: [COLORS.ink], values: i => [pts[i].hum ?? null],
      html: i => `<div class="tt__time">${fmtDayTime(pts[i].t)}</div>
        <div class="tt__row"><i style="background:${COLORS.ink}"></i>Humidity<b>${pts[i].hum != null ? `${fmt0(pts[i].hum)}%` : '—'}</b></div>`,
    },
  };

  const thr = L.status?.device?.threshold ?? 400;
  const gasTop = Math.min(1100, Math.max(600, ...pts.map(p => (p.gas_max ?? 0) * 1.15)));
  const alarmBands = [];
  pts.forEach((p, i) => {
    if (!p.alarm) return;
    const end = pts[i + 1]?.t ?? now;
    const last = alarmBands[alarmBands.length - 1];
    if (last && last.x1 >= p.t - 1) last.x1 = end;
    else alarmBands.push({ x0: p.t, x1: end, y0: 0, y1: gasTop, fill: COLORS.orange, opacity: 0.1 });
  });
  const gas = {
    label: 'Gas and smoke level', height: 240, animate, x: [x0, now], y: [0, Math.ceil(gasTop / 100) * 100],
    bands: alarmBands,
    hlines: [{ y: thr, color: COLORS.orange, label: `Alarm at ${thr}`, align: 'start' }],
    lines: [{ points: pts.map(p => [p.t, p.gas_max ?? null]), color: COLORS.ink, width: 1.75, area: 0.05, endDot: true }],
    hover: {
      xs, colors: [COLORS.ink], values: i => [pts[i].gas_max ?? null],
      html: i => `<div class="tt__time">${fmtDayTime(pts[i].t)}</div>
        <div class="tt__row"><i style="background:${COLORS.ink}"></i>Peak<b>${pts[i].gas_max ?? '—'}</b></div>
        <div class="tt__row"><i></i>Average<b>${pts[i].gas != null ? fmt0(pts[i].gas) : '—'}</b></div>
        ${pts[i].alarm ? '<div class="tt__flag">Alarm sounded</div>' : ''}`,
    },
  };
  return { 'live-temp': temp, 'live-hum': hum, 'live-gas': gas };
}

// ---------- feedback ----------

let toastTimer = null;
function toast(message, kind = 'ok') {
  let el = document.querySelector('.toast');
  if (!el) {
    el = document.createElement('div');
    el.className = 'toast';
    el.setAttribute('role', 'status');
    document.body.appendChild(el);
  }
  el.className = `toast toast--${kind} is-shown`;
  el.textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('is-shown'), 4000);
}
