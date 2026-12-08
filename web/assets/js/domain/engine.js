// Edge logic shared by the simulator and the UI: validation, stage lookup,
// hysteresis control, threshold assessment and alerting (blueprint §6.2–6.6, §14).

import { LIMITS } from './profile.js';

export const LEVELS = ['ok', 'watch', 'act'];
export const worst = (...levels) =>
  levels.reduce((w, l) => (LEVELS.indexOf(l) > LEVELS.indexOf(w) ? l : w), 'ok');

export const median3 = (a, b, c) => a + b + c - Math.max(a, b, c) - Math.min(a, b, c);

const PLAUSIBLE = { db: [-5, 95], wb: [-5, 95], airflow: [0, 3.5], smoke: [0, 4095] };
const MAX_STEP = { db: 4, wb: 4, airflow: 1.2, smoke: 900 };

/** Physical range check, then a step check against the last valid reading. */
export function qualityFlag(raw, lastValid) {
  for (const [key, [lo, hi]] of Object.entries(PLAUSIBLE)) {
    if (!(raw[key] >= lo && raw[key] <= hi)) return { flag: 'rejected', sensor: key };
  }
  if (lastValid) {
    for (const [key, step] of Object.entries(MAX_STEP)) {
      if (Math.abs(raw[key] - lastValid[key]) > step) return { flag: 'suspect', sensor: key };
    }
  }
  return { flag: 'valid', sensor: null };
}

export const stageAt = (stages, h) => stages.find(s => h < s.end) ?? stages[stages.length - 1];

/** Relay decisions with a ±0.5 °C dead-band so the blower does not chatter. */
export function createController() {
  let blower = false;
  return {
    step(r, target) {
      if (r.flag !== 'rejected') {
        if (r.db < target.db - LIMITS.hysteresis) blower = true;
        else if (r.db > target.db + LIMITS.hysteresis) blower = false;
      }
      const raw = target.stage.damperBase + (r.wb - target.wb) * 30;
      const damper = Math.min(95, Math.max(5, Math.round(raw / 5) * 5));
      return { fan: true, blower, damper, setpoint: target.db, wbTarget: target.wb };
    },
  };
}

// Barn language, not tech language (§13.2).
export const ADVICE = {
  db_high: { act: 'Reduce firing: ease the burner air and let the heat settle.', near: 'Hold the firing steady. Dry bulb is close to the stage maximum.' },
  db_low: { act: 'Increase firing gently and keep the vent where it is.', near: 'Keep the fire steady. Dry bulb is close to the stage minimum.' },
  db_extreme: { act: 'Cut firing now and open the roof vent. Leaf can scorch.' },
  wb_high: { act: 'Open the roof vent further to let moisture out.', near: 'Be ready to open the roof vent a little more.' },
  wb_low: { act: 'Close the roof vent a little to hold humidity.', near: 'Keep the roof vent nearly closed to hold humidity.' },
  airflow_low: { act: 'Check the circulation fan and clear the air inlet.', near: 'Check that the fan is turning freely.' },
  smoke_high: { act: 'Inspect the furnace and flue pipes for leaks now.', near: 'Watch the furnace. Smoke is rising.' },
  sensor_suspect: { act: 'Check the sensor cable and guard at the next visit.' },
  network_lost: { act: 'No action needed. Readings upload automatically on reconnect.' },
};

const TITLES = {
  db_high: 'Dry bulb above stage limit',
  db_low: 'Dry bulb below stage limit',
  db_extreme: 'Barn overheating',
  wb_high: 'Wet bulb above stage limit',
  wb_low: 'Wet bulb below stage limit',
  airflow_low: 'Air not moving through the tiers',
  smoke_high: 'Smoke in the furnace room',
  sensor_suspect: 'Sensor reading marked suspect',
  network_lost: 'Network lost, data kept on SD card',
};

export const CHANNELS = {
  high: ['Buzzer', 'Red LED', 'SMS', 'Email', 'App'],
  medium: ['Amber LED', 'Email', 'App'],
  low: ['App'],
};

/** One open alert per type per session; repeats update the open alert instead. */
export function createAlertEngine() {
  const list = [];
  const open = new Map();
  const since = {};
  const persistMs = LIMITS.persistMinutes * 60e3;
  let seq = 0;

  function raise(type, severity, t, data = {}) {
    let a = open.get(type);
    if (a) {
      a.updatedAt = t;
      if (data.value != null) {
        a.value = data.value;
        a.peak = data.dir === 'low' ? Math.min(a.peak, data.value) : Math.max(a.peak, data.value);
      }
      return a;
    }
    a = {
      id: `AL-${String(++seq).padStart(3, '0')}`, type, severity,
      title: TITLES[type], action: ADVICE[type].act,
      ...data, peak: data.value,
      openedAt: t, updatedAt: t, resolvedAt: null, ackAt: null, ackBy: null,
      channels: CHANNELS[severity],
    };
    list.unshift(a);
    open.set(type, a);
    return a;
  }

  function resolve(type, t) {
    since[type] = null;
    const a = open.get(type);
    if (a) { a.resolvedAt = t; open.delete(type); }
  }

  function persist(type, active, t, severity, data) {
    if (!active) return resolve(type, t);
    since[type] ??= t;
    if (open.has(type) || t - since[type] >= persistMs) raise(type, severity, t, data);
  }

  function ingest(r, stage) {
    const t = r.t;
    if (r.buffered) raise('network_lost', 'low', t); else resolve('network_lost', t);
    if (r.flag !== 'valid') { raise('sensor_suspect', 'low', t, { sensor: r.flagSensor }); return; }
    resolve('sensor_suspect', t);

    const [dlo, dhi] = stage.db, [wlo, whi] = stage.wb;
    const temp = (value, limit, dir) => ({ value, limit, dir, unit: '°' });
    if (r.db > dhi + LIMITS.extremeHeatMargin) raise('db_extreme', 'high', t, temp(r.db, dhi + LIMITS.extremeHeatMargin, 'high'));
    else resolve('db_extreme', t);
    persist('db_high', r.db > dhi, t, 'medium', temp(r.db, dhi, 'high'));
    persist('db_low', r.db < dlo, t, 'medium', temp(r.db, dlo, 'low'));
    persist('wb_high', r.wb > whi, t, 'medium', temp(r.wb, whi, 'high'));
    persist('wb_low', r.wb < wlo, t, 'medium', temp(r.wb, wlo, 'low'));
    persist('airflow_low', r.ctrl.fan && r.airflow < LIMITS.minAirflow, t, 'medium',
      { value: r.airflow, limit: LIMITS.minAirflow, dir: 'low', unit: ' m/s' });
    if (r.smoke > stage.smokeLimit) raise('smoke_high', 'high', t, { value: r.smoke, limit: stage.smokeLimit, dir: 'high', unit: '' });
    else resolve('smoke_high', t);
  }

  function acknowledge(id, by, t) {
    const a = list.find(x => x.id === id);
    if (a && !a.ackAt) { a.ackAt = t; a.ackBy = by; }
    return a;
  }

  return { list, ingest, acknowledge };
}

/** Traffic-light status of every metric for the latest reading. */
export function assess(readings, stage) {
  const r = readings[readings.length - 1];
  const outsideFor = test => {
    let n = 0;
    for (let i = readings.length - 1; i >= 0 && test(readings[i]); i--) n++;
    return Math.max(0, (n - 1) * LIMITS.sampleMinutes);
  };
  const band = (key, lo, hi, margin, immediate = false) => {
    const v = r[key];
    const out = v < lo || v > hi;
    const dir = v > hi || (!out && hi - v < margin) ? 'high'
      : v < lo || (!out && v - lo < margin) ? 'low' : null;
    const minutes = out ? outsideFor(x => x[key] < lo || x[key] > hi) : 0;
    const level = out ? (immediate || minutes >= LIMITS.persistMinutes ? 'act' : 'watch') : dir ? 'watch' : 'ok';
    return { key, value: v, lo, hi, dir, out, near: !out && !!dir, minutes, level, limit: dir === 'low' ? lo : hi };
  };

  const m = {
    db: band('db', ...stage.db, LIMITS.watchMargin),
    wb: band('wb', ...stage.wb, LIMITS.watchMargin),
    smoke: band('smoke', -Infinity, stage.smokeLimit, stage.smokeLimit * 0.2, true),
    airflow: band('airflow', LIMITS.minAirflow, Infinity, 0.15),
  };
  if (m.db.value > stage.db[1] + LIMITS.extremeHeatMargin) m.db.level = 'act';

  const rank = x => LEVELS.indexOf(x.level);
  const lead = [m.smoke, m.db, m.wb, m.airflow].reduce((a, b) => (rank(b) > rank(a) ? b : a));
  return { ...m, overall: lead.level, lead: lead.level === 'ok' ? null : lead, reading: r };
}
