// UI state around the simulation: chart range, filters and time-limited manual overrides.

import { LIMITS } from './domain/profile.js';
import { HOUR } from './data/simulator.js';
import { SESSION } from './data/fixtures.js';

export const ACTUATORS = [
  { id: 'fan', name: 'Circulation fan', relay: 'CH1', icon: 'fan' },
  { id: 'damper', name: 'Roof vent damper', relay: 'CH2', icon: 'vent' },
  { id: 'blower', name: 'Burner blower', relay: 'CH3', icon: 'flame' },
];

export const REASONS = ['Leaf feels too wet', 'Barn running hot', 'Checking equipment', 'Operator judgement'];

export const valueLabel = (id, v) =>
  id === 'damper' ? `${v}% open` : id === 'fan' ? (v ? 'Running' : 'Stopped') : v ? 'Firing' : 'Resting';

export function createStore(sim) {
  const at = h => sim.timeAt(h);
  return {
    sim,
    chartRange: 24,
    alertFilter: 'all',
    overrides: {},
    reasons: Object.fromEntries(ACTUATORS.map(a => [a.id, REASONS[3]])),
    overrideLog: [
      { t: at(48.4), actuator: 'damper', value: 30, kind: 'override', reason: 'Starting colour fixing', by: SESSION.operator },
      { t: at(42.9), actuator: 'blower', value: null, kind: 'release', reason: 'Returned to automatic', by: SESSION.operator },
      { t: at(41.8), actuator: 'blower', value: false, kind: 'override', reason: 'Barn running hot', by: SESSION.operator },
      { t: at(12.2), actuator: 'fan', value: null, kind: 'release', reason: 'Expired after 30 min', by: 'System' },
      { t: at(11.7), actuator: 'fan', value: false, kind: 'override', reason: 'Checking equipment', by: SESSION.manager },
    ],
  };
}

export function effectiveControls(state) {
  const auto = state.sim.latest().ctrl;
  return Object.fromEntries(ACTUATORS.map(a => {
    const o = state.overrides[a.id];
    return [a.id, { value: o ? o.value : auto[a.id], auto: auto[a.id], override: o ?? null }];
  }));
}

export function setOverride(state, id, value) {
  const now = state.sim.now();
  const reason = state.reasons[id];
  state.overrides[id] = { value, until: now + LIMITS.overrideMinutes * 60e3, reason, by: 'You' };
  state.overrideLog.unshift({ t: now, actuator: id, value, kind: 'override', reason, by: 'You' });
}

export function releaseOverride(state, id, reason = 'Returned to automatic', by = 'You') {
  if (!state.overrides[id]) return;
  delete state.overrides[id];
  state.overrideLog.unshift({ t: state.sim.now(), actuator: id, value: null, kind: 'release', reason, by });
}

export function expireOverrides(state) {
  const now = state.sim.now();
  let changed = false;
  for (const [id, o] of Object.entries(state.overrides)) {
    if (now >= o.until) { releaseOverride(state, id, 'Expired after 30 min', 'System'); changed = true; }
  }
  return changed;
}

export { HOUR };
