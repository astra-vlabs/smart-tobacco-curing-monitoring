import { icons } from '../ui/icons.js';
import { fmt1, fmt2, fmtTime, fmtDayTime } from '../ui/format.js';
import { reveal, sectionHead, COLORS } from '../ui/components.js';
import { ACTUATORS, REASONS, effectiveControls, valueLabel } from '../store.js';
import { LIMITS } from '../domain/profile.js';

export function render(state) {
  const { sim } = state;
  const r = sim.latest();
  const controls = effectiveControls(state);
  const manual = Object.values(controls).filter(c => c.override).length;

  return `
  <section class="container page-head">
    <div class="eyebrow" ${reveal(0)}><span class="chip chip--green">${icons.shield}Decided on the barn controller</span></div>
    <h1 class="display display--md" ${reveal(1)}>Hands on, when it matters.</h1>
    <p class="lead" ${reveal(2)}>Automatic mode follows the stage rules and never waits for the cloud. A manual override lasts ${LIMITS.overrideMinutes} minutes, is logged with who and why, then hands back to automatic.</p>
    <div class="mode" ${reveal(3)}>
      <span class="mode__state ${manual ? 'is-manual' : ''}">${manual ? `${manual} manual override${manual > 1 ? 's' : ''} running` : 'Everything on automatic'}</span>
      ${manual ? `<button class="btn btn--ghost" data-action="release-all">${icons.undo}Return all to automatic</button>` : ''}
    </div>
  </section>

  <section class="container section--tight">
    <div class="controls-grid">
      ${ACTUATORS.map((a, i) => card(state, a, controls[a.id], r, i)).join('')}
    </div>
  </section>

  <section class="container section">
    ${sectionHead('Why the blower is quiet.', `A ±${LIMITS.hysteresis}° band around the set-point stops the relay chattering.`)}
    ${hysteresis(r, controls.blower.auto)}
  </section>

  <section class="container section">
    ${sectionHead('Override log.', 'Every manual change, with who and why.')}
    <div class="card table-card" ${reveal(1)}>
      <table class="table">
        <thead><tr><th>When</th><th>Equipment</th><th>Change</th><th>Reason</th><th>By</th></tr></thead>
        <tbody>
          ${state.overrideLog.map(e => {
            const a = ACTUATORS.find(x => x.id === e.actuator);
            return `<tr>
              <td>${fmtDayTime(e.t)}</td>
              <td><span class="cell-icon">${icons[a.icon]}</span>${a.name}</td>
              <td>${e.kind === 'override' ? `<span class="chip chip--orange chip--sm">Manual</span> ${valueLabel(a.id, e.value)}` : '<span class="chip chip--green chip--sm">Auto</span> Back to automatic'}</td>
              <td>${e.reason}</td>
              <td>${e.by}</td>
            </tr>`;
          }).join('')}
        </tbody>
      </table>
    </div>
  </section>`;
}

function why(id, r, c) {
  const { ctrl } = r;
  if (id === 'fan') return `Runs through every stage to move air through the tiers. Airflow ${fmt2(r.airflow)} m/s (minimum ${LIMITS.minAirflow}).`;
  if (id === 'damper') return `Wet bulb ${fmt1(r.wb)}° against a plan of ${fmt1(ctrl.wbTarget)}°, so the vent sits at ${c.auto}% open.`;
  const sp = ctrl.setpoint, h = LIMITS.hysteresis;
  if (r.db < sp - h) return `Dry bulb ${fmt1(r.db)}° is below ${fmt1(sp - h)}°, so the burner fires.`;
  if (r.db > sp + h) return `Dry bulb ${fmt1(r.db)}° is above ${fmt1(sp + h)}°, so the burner rests.`;
  return `Dry bulb ${fmt1(r.db)}° is inside the ${fmt1(sp - h)}–${fmt1(sp + h)}° band, so the burner holds its last state.`;
}

function card(state, a, c, r, i) {
  const on = a.id === 'damper' ? c.value > 0 : c.value;
  const controlsHtml = a.id === 'damper'
    ? `<div class="stepper">
        <button class="btn btn--round" data-action="damper" data-step="-10" aria-label="Close vent 10%">${icons.minus}</button>
        <div class="stepper__track"><i style="width:${c.value}%"></i></div>
        <button class="btn btn--round" data-action="damper" data-step="10" aria-label="Open vent 10%">${icons.plus}</button>
      </div>`
    : `<div class="seg seg--full">
        <button data-action="set" data-actuator="${a.id}" data-value="1" class="${c.value ? 'is-active' : ''}">${a.id === 'fan' ? 'Run' : 'Fire'}</button>
        <button data-action="set" data-actuator="${a.id}" data-value="0" class="${!c.value ? 'is-active' : ''}">${a.id === 'fan' ? 'Stop' : 'Rest'}</button>
      </div>`;

  return `<article class="control ${c.override ? 'is-manual' : ''}" ${reveal(4 + i)}>
    <header class="control__head">
      <span class="control__icon ${on ? 'is-on' : ''} ${a.id === 'fan' && on ? 'is-spinning' : ''} ${a.id === 'blower' && on ? 'is-flicker' : ''}">${icons[a.icon]}</span>
      <span class="chip chip--sm">Relay ${a.relay}</span>
    </header>
    <div class="control__name">${a.name}</div>
    <div class="control__value">${valueLabel(a.id, c.value)}</div>
    <div class="control__mode">
      ${c.override
        ? `<span class="chip chip--orange">Manual · <span data-countdown="${c.override.until}"></span> left</span>
           <button class="link" data-action="release" data-actuator="${a.id}">${icons.undo}Back to auto</button>`
        : `<span class="chip chip--green">Automatic</span>`}
    </div>
    <p class="control__why">${c.override ? `Automatic would choose ${valueLabel(a.id, c.auto).toLowerCase()}. ${why(a.id, r, c)}` : why(a.id, r, c)}</p>
    ${controlsHtml}
    <label class="control__reason">
      <span>Reason for override</span>
      <select data-reason="${a.id}">${REASONS.map(x => `<option ${state.reasons[a.id] === x ? 'selected' : ''}>${x}</option>`).join('')}</select>
    </label>
  </article>`;
}

function hysteresis(r, blowerOn) {
  const sp = r.ctrl.setpoint, h = LIMITS.hysteresis;
  const lo = sp - 2, hi = sp + 2;
  const x = v => Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
  return `<div class="card hyst" ${reveal(1)}>
    <div class="hyst__scale">
      <div class="hyst__zone hyst__zone--fire" style="left:0;width:${x(sp - h)}%"><span>Burner fires</span></div>
      <div class="hyst__zone hyst__zone--band" style="left:${x(sp - h)}%;width:${x(sp + h) - x(sp - h)}%"><span>Hold</span></div>
      <div class="hyst__zone hyst__zone--rest" style="left:${x(sp + h)}%;right:0"><span>Burner rests</span></div>
      <div class="hyst__sp" style="left:${x(sp)}%"><span>Set-point ${fmt1(sp)}°</span></div>
      <div class="hyst__now" style="left:${x(r.db)}%"><b>${fmt1(r.db)}°</b><span>now</span></div>
    </div>
    <div class="hyst__ticks">${[lo, sp - h, sp, sp + h, hi].map(v => `<span style="left:${x(v)}%">${fmt1(v)}°</span>`).join('')}</div>
    <p class="muted">The burner blower is <b style="color:${blowerOn ? COLORS.orange : COLORS.green}">${blowerOn ? 'firing' : 'resting'}</b>. Set-point follows the stage plan and is updated every reading at ${fmtTime(r.t)}.</p>
  </div>`;
}
