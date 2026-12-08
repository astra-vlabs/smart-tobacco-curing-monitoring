import { icons } from '../ui/icons.js';
import { fmtTime, fmtDayTime, fmtHours } from '../ui/format.js';
import { reveal, sev, alertReading, alertStatus } from '../ui/components.js';
import { CHANNELS } from '../domain/engine.js';

const FILTERS = [
  ['all', 'All'], ['open', 'Open'], ['high', 'High'], ['medium', 'Medium'], ['low', 'Low'],
];

const MATRIX = [
  { s: 'high', examples: 'Smoke above limit · dry bulb more than 3° over stage maximum · anomaly above 0.60 · controller offline', escalation: 'Re-sent every 15 min until acknowledged' },
  { s: 'medium', examples: 'Dry or wet bulb outside stage limits for 10 min · ramp too fast · airflow too low', escalation: 'Escalates to the manager after 15 min' },
  { s: 'low', examples: 'Network lost (data buffered) · battery low · sensor marked suspect', escalation: 'Included in the daily summary' },
];

export function render({ sim, alertFilter }) {
  const all = sim.alerts;
  const list = all.filter(a =>
    alertFilter === 'all' ? true : alertFilter === 'open' ? !a.resolvedAt : a.severity === alertFilter);
  const open = all.filter(a => !a.resolvedAt);
  const waiting = open.filter(a => !a.ackAt && a.severity !== 'low');

  return `
  <section class="container page-head">
    <div class="eyebrow" ${reveal(0)}><span>${sim.session.barn} · session ${sim.session.id}</span></div>
    <h1 class="display display--md" ${reveal(1)}>${waiting.length ? `${waiting.length} alert${waiting.length > 1 ? 's' : ''} need${waiting.length > 1 ? '' : 's'} you.` : 'Nothing needs you.'}</h1>
    <p class="lead" ${reveal(2)}>Every alert says what happened, the reading against its limit, and what to do. One open alert per type: repeats update it instead of piling up.</p>
    <div class="stats" ${reveal(3)}>
      <div><b>${open.length}</b><span>Open</span></div>
      <div><b>${waiting.length}</b><span>Awaiting acknowledgement</span></div>
      <div><b>${all.filter(a => a.resolvedAt).length}</b><span>Resolved this cure</span></div>
    </div>
  </section>

  <section class="container section alerts-layout">
    <div>
      <div class="seg seg--filters" ${reveal(4)}>${FILTERS.map(([v, l]) => `<button data-action="filter" data-value="${v}" class="${alertFilter === v ? 'is-active' : ''}">${l}</button>`).join('')}</div>
      <div class="alert-list">
        ${list.length ? list.map((a, i) => alertCard(a, i)).join('') : `<div class="empty" ${reveal(5)}>${icons.check}<b>No alerts here.</b><span>Try another filter.</span></div>`}
      </div>
    </div>
    <aside class="tile matrix" ${reveal(5)}>
      <header class="tile__head"><h3>Severity matrix</h3></header>
      ${MATRIX.map(m => `<div class="matrix__row">
        ${sev(m.s)}
        <p>${m.examples}</p>
        <div class="matrix__channels">${CHANNELS[m.s].map(c => `<span class="chip chip--sm">${c}</span>`).join('')}</div>
        <p class="muted small">${m.escalation}</p>
      </div>`).join('')}
    </aside>
  </section>`;
}

function alertCard(a, i) {
  const live = !a.resolvedAt;
  const lasted = a.resolvedAt ? ` · lasted ${fmtHours((a.resolvedAt - a.openedAt) / 3600e3)}` : '';
  return `<article class="alert-card alert-card--${a.severity} ${live ? 'is-open' : ''}" ${reveal(5 + Math.min(i, 6))}>
    <div class="alert-card__top">
      ${sev(a.severity)}
      <span class="muted small">${a.id} · ${fmtDayTime(a.openedAt)}${lasted}</span>
    </div>
    <h3>${a.title}</h3>
    ${a.value != null ? `<div class="alert-card__reading">${alertReading(a)}</div>` : ''}
    <p class="alert-card__action">${icons.arrow}<span>${a.action}</span></p>
    <div class="alert-card__foot">
      <div class="alert-card__channels">${a.channels.map(c => `<span class="chip chip--sm">${c}</span>`).join('')}</div>
      <div class="alert-card__status">
        ${alertStatus(a)}
        ${a.ackAt && !a.resolvedAt ? `<span class="muted small">at ${fmtTime(a.ackAt)}</span>` : ''}
        ${live && !a.ackAt && a.severity !== 'low' ? `<button class="btn btn--primary" data-action="ack" data-id="${a.id}">${icons.check}Acknowledge</button>` : ''}
      </div>
    </div>
  </article>`;
}
