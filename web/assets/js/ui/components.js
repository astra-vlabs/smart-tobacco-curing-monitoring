import { icons } from './icons.js';
import { ADVICE } from '../domain/engine.js';
import { LIMITS } from '../domain/profile.js';
import { fmt1, fmt2, fmt0, fmtTime } from './format.js';

export const COLORS = { green: '#26593C', orange: '#CC5933', ink: '#121513', track: '#ECEDEA' };

// Traffic-light semantics with two brand colours: green = in range,
// orange ring = watch, solid orange = act. Always paired with a word.
export const LEVEL_WORD = { ok: 'In range', watch: 'Watch', act: 'Act now' };

export const pill = (level, label = LEVEL_WORD[level]) =>
  `<span class="pill pill--${level}"><i class="dot dot--${level}"></i>${label}</span>`;

export const dot = level => `<i class="dot dot--${level}" title="${LEVEL_WORD[level]}"></i>`;

export const reveal = i => `data-reveal style="--i:${i}"`;

export function sectionHead(title, muted = '', aside = '', i = 0) {
  return `<header class="section-head" ${reveal(i)}>
    <h2 class="headline">${title}${muted ? ` <span>${muted}</span>` : ''}</h2>
    ${aside ? `<div class="section-head__aside">${aside}</div>` : ''}
  </header>`;
}

export function ring(p, { size = 148, stroke = 10, color = COLORS.green, label = '', sub = '' } = {}) {
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const v = Math.max(0, Math.min(1, p));
  return `<div class="ring" style="width:${size}px;height:${size}px">
    <svg viewBox="0 0 ${size} ${size}" aria-hidden="true">
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${COLORS.track}" stroke-width="${stroke}"/>
      <circle class="ring__value" cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${color}" stroke-width="${stroke}"
        stroke-linecap="round" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - v)}" style="--c:${c}"
        transform="rotate(-90 ${size / 2} ${size / 2})"/>
    </svg>
    <div class="ring__label"><b class="num" data-count="${Math.round(v * 100)}">${Math.round(v * 100)}</b><span class="ring__pct">%</span>${sub ? `<small>${sub}</small>` : ''}</div>
    ${label}
  </div>`;
}

export const bar = (v, color = COLORS.green) =>
  `<span class="bar"><i style="width:${Math.max(0, Math.min(1, v)) * 100}%;background:${color}"></i></span>`;

const METRIC = {
  db: { label: 'Dry bulb', unit: '°', f: fmt1 },
  wb: { label: 'Wet bulb', unit: '°', f: fmt1 },
  airflow: { label: 'Airflow', unit: ' m/s', f: fmt2 },
  smoke: { label: 'Smoke index', unit: '', f: fmt0 },
};

/** Barn-language headline and action for the metric that needs attention most. */
export function leadMessage(lead, stage) {
  const m = METRIC[lead.key];
  const v = `${m.f(lead.value)}${m.unit}`;
  const lim = `${m.f(lead.limit)}${m.unit}`;
  const bound = lead.dir === 'high' ? 'maximum' : 'minimum';
  const advice = ADVICE[`${lead.key}_${lead.dir}`];
  if (lead.out) {
    const where = lead.key === 'db' || lead.key === 'wb' ? `the ${stage.name.toLowerCase()} ${bound}` : `the ${bound}`;
    const mins = lead.minutes ? ` for ${lead.minutes} min` : '';
    return { title: `${m.label} ${v} is ${lead.dir === 'high' ? 'above' : 'below'} ${where} of ${lim}${mins}.`, action: advice.act };
  }
  return { title: `${m.label} ${v} is close to the ${bound} of ${lim}.`, action: advice.near ?? advice.act };
}

export const SEVERITY_WORD = { high: 'High', medium: 'Medium', low: 'Low' };
export const sev = s => `<span class="sev sev--${s}">${SEVERITY_WORD[s]}</span>`;

export function alertReading(a) {
  if (a.value == null) return '';
  const f = a.unit === '°' ? fmt1 : a.unit === ' m/s' ? fmt2 : fmt0;
  const bound = a.dir === 'high' ? 'max' : 'min';
  return `<b>${f(a.value)}${a.unit}</b> <span>vs ${f(a.limit)}${a.unit} ${bound}</span>${a.peak != null && a.peak !== a.value ? ` <span class="muted">· peak ${f(a.peak)}${a.unit}</span>` : ''}`;
}

export function alertStatus(a) {
  if (a.resolvedAt) return `<span class="status status--done">${icons.check}Resolved ${fmtTime(a.resolvedAt)}</span>`;
  if (a.ackAt) return `<span class="status status--ack">${icons.check}Acknowledged by ${a.ackBy}</span>`;
  if (a.severity === 'low') return `<span class="status">Open · in daily summary</span>`;
  return `<span class="status status--open" data-escalate="${a.openedAt + LIMITS.escalateMinutes * 60e3}" data-severity="${a.severity}"></span>`;
}

export function alertCompact(a) {
  return `<li class="alert-mini ${!a.resolvedAt ? 'is-open' : ''}">
    <span class="alert-mini__sev sev-dot sev-dot--${a.severity}"></span>
    <div class="alert-mini__body">
      <div class="alert-mini__title">${a.title}</div>
      <div class="alert-mini__meta"><span data-ago="${a.openedAt}"></span> · ${alertStatus(a)}</div>
    </div>
    ${!a.resolvedAt && !a.ackAt && a.severity !== 'low' ? `<button class="btn btn--sm btn--primary" data-action="ack" data-id="${a.id}">Acknowledge</button>` : ''}
  </li>`;
}
