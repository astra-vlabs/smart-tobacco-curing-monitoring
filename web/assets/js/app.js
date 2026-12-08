import { createSimulation } from './data/simulator.js';
import { createLive } from './data/live.js';
import { createStore, effectiveControls, setOverride, releaseOverride, expireOverrides } from './store.js';
import { fmtAgo, fmtCountdown, fmtTime, fmtShortDay } from './ui/format.js';
import * as live from './views/live.js';
import * as overview from './views/overview.js';
import * as predictions from './views/predictions.js';
import * as alerts from './views/alerts.js';
import * as controls from './views/controls.js';
import * as devices from './views/devices.js';

// `live` shows the real barn controller; the other pages are the simulated full-system demo.
const VIEWS = { live, overview, predictions, alerts, controls, devices };
const params = new URLSearchParams(location.search);
const sim = createSimulation({ speed: Number(params.get('speed')) || 1 });
const state = createStore(sim);
state.live = createLive();
const root = document.getElementById('view');
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
let unmount = null;

const routeName = () => {
  const name = location.hash.replace(/^#\/?/, '');
  return VIEWS[name] ? name : 'live';
};

function render({ enter = false } = {}) {
  unmount?.();
  const view = VIEWS[routeName()];
  root.classList.toggle('is-entering', enter && !reduceMotion);
  root.innerHTML = view.render(state);
  unmount = view.mount?.(root, state, { enter: enter && !reduceMotion }) ?? null;
  if (enter && !reduceMotion) countUp(root);
  syncChrome();
  refreshClocks();
}

function countUp(scope) {
  scope.querySelectorAll('[data-count]').forEach(el => {
    const to = Number(el.dataset.count);
    const digits = Number(el.dataset.digits ?? 0);
    const from = digits ? to * 0.82 : 0;
    const t0 = performance.now();
    const step = t => {
      const k = Math.min(1, (t - t0) / 1100);
      const e = 1 - (1 - k) ** 4;
      el.textContent = (from + (to - from) * e).toFixed(digits);
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}

function syncChrome() {
  const name = routeName();
  document.querySelectorAll('[data-route]').forEach(a => a.classList.toggle('is-active', a.dataset.route === name));
  const waiting = sim.alerts.filter(a => !a.resolvedAt && !a.ackAt && a.severity !== 'low').length;
  document.querySelectorAll('[data-badge]').forEach(b => { b.textContent = waiting; b.hidden = !waiting; });
  document.querySelectorAll('[data-speed]').forEach(b => b.classList.toggle('is-active', Number(b.dataset.speed) === sim.speed));
  document.querySelectorAll('[data-sim-only]').forEach(el => { el.hidden = name === 'live'; });

  // The topbar's barn status and the Live badge follow the real controller.
  const L = state.live.state;
  const open = L.alerts.filter(a => !a.resolved_at);
  const liveWaiting = open.filter(a => !a.ack_at && a.severity !== 'low').length;
  document.querySelectorAll('[data-live-badge]').forEach(b => { b.textContent = liveWaiting; b.hidden = !liveWaiting; });
  const level = !L.available || !L.status?.device?.online ? 'watch'
    : open.some(a => a.severity === 'high') ? 'act'
    : open.some(a => a.severity === 'medium') ? 'watch' : 'ok';
  const status = document.querySelector('[data-barn-status]');
  if (status) status.className = `dot dot--${level}`;
}

function refreshClocks() {
  const now = sim.now();
  document.querySelectorAll('[data-ago]').forEach(el => { el.textContent = fmtAgo(Number(el.dataset.ago), now); });
  document.querySelectorAll('[data-countdown]').forEach(el => { el.textContent = fmtCountdown(Number(el.dataset.countdown) - now); });
  document.querySelectorAll('[data-clock]').forEach(el => { el.textContent = `${fmtShortDay(now)} ${fmtTime(now)}`; });
  // Live data runs on the real clock, whatever the simulation speed.
  const real = Date.now();
  document.querySelectorAll('[data-ago-live]').forEach(el => { el.textContent = fmtAgo(Number(el.dataset.agoLive), real); });
  document.querySelectorAll('[data-countdown-live]').forEach(el => { el.textContent = fmtCountdown(Number(el.dataset.countdownLive) - real); });
  document.querySelectorAll('[data-escalate]').forEach(el => {
    const left = Number(el.dataset.escalate) - now;
    el.textContent = left > 0 ? `Open · escalates in ${fmtCountdown(left)}`
      : el.dataset.severity === 'high' ? 'Open · re-sending every 15 min' : 'Open · escalated to manager';
    el.classList.toggle('is-escalated', left <= 0);
  });
}

function tick() {
  const grew = sim.advance();
  const expired = expireOverrides(state);
  if ((grew || expired) && !VIEWS[routeName()].selfUpdating) render(); else refreshClocks();
}

const actions = {
  ack: el => sim.acknowledge(el.dataset.id, 'You'),
  range: el => { state.chartRange = Number(el.dataset.value); },
  filter: el => { state.alertFilter = el.dataset.value; },
  set: el => setOverride(state, el.dataset.actuator, el.dataset.value === '1'),
  damper: el => {
    const current = effectiveControls(state).damper.value;
    setOverride(state, 'damper', Math.max(0, Math.min(100, current + Number(el.dataset.step))));
  },
  release: el => releaseOverride(state, el.dataset.actuator),
  'release-all': () => Object.keys(state.overrides).forEach(id => releaseOverride(state, id)),
  speed: el => sim.setSpeed(Number(el.dataset.speed)),
};

document.addEventListener('click', e => {
  const el = e.target.closest('[data-action]');
  if (!el || !actions[el.dataset.action]) return;
  actions[el.dataset.action](el);
  sim.advance();
  render();
});

document.addEventListener('change', e => {
  const id = e.target.dataset?.reason;
  if (id) state.reasons[id] = e.target.value;
});

window.addEventListener('hashchange', () => { render({ enter: true }); window.scrollTo(0, 0); });
window.addEventListener('scroll', () => document.body.classList.toggle('is-scrolled', scrollY > 8), { passive: true });

state.live.subscribe(kind => {
  if (kind !== 'reading') syncChrome();
  refreshClocks();
});
state.live.start();

render({ enter: true });
setInterval(tick, 500);
