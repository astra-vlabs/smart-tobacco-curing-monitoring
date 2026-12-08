// Deterministic simulation of one cure in one barn. It runs the same pipeline the
// edge controller will: raw sample → range/step check → 3-sample median → control
// → alerting, plus a 30-minute prediction cadence. Scripted episodes give the demo
// a story (an overheat during yellowing, a network gap, a wet-bulb drift "now").

import { STAGES, LIMITS } from '../domain/profile.js';
import { relativeHumidity } from '../domain/psychro.js';
import { median3, qualityFlag, stageAt, createController, createAlertEngine, assess } from '../domain/engine.js';
import { SESSION, MODEL } from './fixtures.js';

export const STEP_MIN = LIMITS.sampleMinutes;
const STEP_MS = STEP_MIN * 60e3;
export const HOUR = 3600e3;

const EPISODES = {
  dbSpike: { from: 41.4, rise: 0.25, hold: 0.4, fall: 0.5, size: 2.6 },
  wbDrift: { from: 57.5, rise: 0.5, hold: 0.9, fall: 0.8, size: 1.6 },
  networkGap: [30.0, 30.6],
  airflowGlitch: Math.round((22.3 * 60) / STEP_MIN),
};

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const lerp = (a, b, f) => a + (b - a) * f;
const round = (v, d = 1) => Math.round(v * 10 ** d) / 10 ** d;

function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function pulse(h, e) {
  let t = h - e.from;
  if (t < 0) return 0;
  if (t < e.rise) return (e.size * t) / e.rise;
  t -= e.rise;
  if (t < e.hold) return e.size;
  t -= e.hold;
  return t < e.fall ? e.size * (1 - t / e.fall) : 0;
}

export function createSimulation({ elapsedHours = 58.25, seed = 11, speed = 1 } = {}) {
  const rand = rng(seed);
  const gauss = () => Math.sqrt(-2 * Math.log(rand() || 1e-9)) * Math.cos(2 * Math.PI * rand());

  let acc = 0;
  const stages = STAGES.map(s => {
    const st = { ...s, start: acc, end: acc + s.plannedHours };
    acc += s.plannedHours;
    return st;
  });
  const totalHours = acc;

  const loadedAt = Date.now();
  const startedAt = Math.floor((loadedAt - elapsedHours * HOUR) / STEP_MS) * STEP_MS;
  const session = { ...SESSION, startedAt, plannedEndAt: startedAt + totalHours * HOUR };

  const readings = [];
  const predictions = [];
  const controller = createController();
  const alertEngine = createAlertEngine();
  const noise = { db: 0, wb: 0, air: 0, smoke: 0 };
  const rawDb = [], rawWb = [];
  let lastValid = null;
  let outOfRangeHours = 0;

  let anchorReal = loadedAt, anchorSim = loadedAt, rate = speed;
  const now = () => Math.min(anchorSim + (Date.now() - anchorReal) * rate, session.plannedEndAt);
  const timeAt = h => startedAt + h * HOUR;

  function target(h) {
    const stage = stageAt(stages, h);
    const f = clamp((h - stage.start) / (stage.end - stage.start), 0, 1);
    return { stage, db: lerp(...stage.curve.db, f), wb: lerp(...stage.curve.wb, f) };
  }

  function makeReading(k) {
    const t = startedAt + k * STEP_MS;
    const h = (k * STEP_MIN) / 60;
    const tg = target(h);

    noise.db = 0.9 * noise.db + gauss() * 0.09;
    noise.wb = 0.9 * noise.wb + gauss() * 0.07;
    noise.air = 0.8 * noise.air + gauss() * 0.02;
    noise.smoke = 0.85 * noise.smoke + gauss() * 12;

    // Wood firing comes in cycles of roughly two hours.
    const fire = 0.32 * Math.sin((2 * Math.PI * h) / 2.2);
    const spike = pulse(h, EPISODES.dbSpike);
    const db0 = tg.db + noise.db + fire + spike;
    const wb0 = Math.min(db0 - 0.3, tg.wb + noise.wb + 0.25 * fire + pulse(h, EPISODES.wbDrift) + 0.25 * spike);

    rawDb.push(db0); rawWb.push(wb0);
    if (rawDb.length > 3) { rawDb.shift(); rawWb.shift(); }
    const db = rawDb.length === 3 ? median3(...rawDb) : db0;
    const wb = rawWb.length === 3 ? median3(...rawWb) : wb0;

    let airflow = 1.24 + (tg.stage.index >= 2 ? 0.12 : 0) + noise.air;
    if (k === EPISODES.airflowGlitch) airflow = 3.1;

    const raw = { db, wb, airflow, smoke: 0 };
    const draft = { t, h, db, wb, flag: 'valid' };
    const ctrlProbe = controller.step(draft, tg);
    raw.smoke = 360 + tg.stage.index * 45 + (ctrlProbe.blower ? 60 : 0) + noise.smoke;

    const { flag, sensor } = qualityFlag(raw, lastValid);
    if (flag === 'valid') lastValid = raw;

    const r = {
      k, t, h,
      db: round(db), wb: round(wb), rh: round(relativeHumidity(db, wb), 0),
      airflow: round(raw.airflow, 2), smoke: Math.round(raw.smoke),
      flag, flagSensor: sensor,
      buffered: h >= EPISODES.networkGap[0] && h < EPISODES.networkGap[1],
      stage: tg.stage.index,
      target: { db: round(tg.db), wb: round(tg.wb) },
      ctrl: ctrlProbe,
    };

    alertEngine.ingest(r, tg.stage);
    if (flag === 'valid' && (r.db < tg.stage.db[0] || r.db > tg.stage.db[1] || r.wb < tg.stage.wb[0] || r.wb > tg.stage.wb[1])) {
      outOfRangeHours += STEP_MIN / 60;
    }
    if (k % 6 === 0) predictions.push(predict(r, tg));
    return r;
  }

  function predict(r, tg) {
    const h = r.h;
    const bias = 9 * Math.exp(-h / 28) * Math.sin(h / 6.5) + gauss() * 0.5;
    const remaining = Math.max(0, totalHours - h + bias);
    const dev = Math.abs(r.db - tg.db) * 0.12 + Math.abs(r.wb - tg.wb) * 0.16;
    const anomaly = clamp(0.05 + dev + Math.abs(gauss()) * 0.03, 0, 1);
    const confidence = clamp(0.7 + (0.22 * h) / totalHours - anomaly * 0.3 + gauss() * 0.01, 0.5, 0.96);

    const A = clamp(0.72 - 0.05 * outOfRangeHours - anomaly * 0.15, 0.2, 0.9);
    const C = clamp(0.05 + 0.02 * outOfRangeHours, 0.02, 0.4);
    const quality = { A, B: Math.max(0, 1 - A - C), C };

    const f = clamp((h - tg.stage.start) / (tg.stage.end - tg.stage.start), 0, 1);
    const stageProbs = [0.01, 0.01, 0.01, 0.01];
    const i = tg.stage.index;
    const next = i < 3 ? 0.04 + 0.3 * Math.max(0, f - 0.7) / 0.3 : 0;
    const prev = i > 0 ? 0.03 + 0.2 * Math.max(0, 0.2 - f) / 0.2 : 0;
    if (i < 3) stageProbs[i + 1] = next;
    if (i > 0) stageProbs[i - 1] = prev;
    stageProbs[i] = 1 - stageProbs.reduce((s, p, j) => (j === i ? s : s + p), 0);

    return {
      t: r.t, h, remaining, endAt: r.t + remaining * HOUR, progress: h / (h + remaining),
      anomaly, confidence, quality, stageProbs, stage: i, model: MODEL.version,
    };
  }

  function advance() {
    const t = now();
    let added = false;
    while (startedAt + readings.length * STEP_MS <= t) {
      readings.push(makeReading(readings.length));
      added = true;
    }
    return added;
  }

  advance();
  // Alerts that closed before this page opened were handled by the operator on duty.
  for (const a of alertEngine.list) {
    if (a.resolvedAt && a.severity !== 'low') { a.ackAt = a.openedAt + 7 * 60e3; a.ackBy = SESSION.operator; }
  }

  return {
    session, stages, totalHours, readings, predictions, alerts: alertEngine.list,
    now, timeAt, target, advance,
    get speed() { return rate; },
    setSpeed(x) { anchorSim = now(); anchorReal = Date.now(); rate = x; },
    latest: () => readings[readings.length - 1],
    prediction: () => predictions[predictions.length - 1],
    stageAt: h => stageAt(stages, h),
    assess: () => assess(readings, stageAt(stages, readings[readings.length - 1].h)),
    get complete() { return readings[readings.length - 1].h >= totalHours; },
    nextReadingAt: () => startedAt + readings.length * STEP_MS,
    acknowledge: (id, by) => alertEngine.acknowledge(id, by, now()),
    power(t = now()) {
      const d = new Date(t);
      const hod = d.getHours() + d.getMinutes() / 60;
      const solarW = Math.max(0, Math.sin((Math.PI * (hod - 6)) / 12)) * 78;
      const soc = clamp(72 + 18 * Math.sin((2 * Math.PI * (hod - 9)) / 24), 0, 100);
      return { soc, solarW, charging: solarW > 8, volts: 11.9 + soc * 0.009, runtimeH: (216 * soc) / 100 / 7.2 };
    },
  };
}
