// Minimal SVG time-series chart: flat bands, lines, reference lines and a
// crosshair tooltip. Re-renders on container resize.

import { fmtTime, fmtShortDay } from './format.js';

const HOUR = 3600e3;
let uid = 0;

export function niceTicks(lo, hi, count = 5) {
  const raw = (hi - lo) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const n = raw / mag;
  const step = (n < 1.5 ? 1 : n < 3 ? 2 : n < 7 ? 5 : 10) * mag;
  const ticks = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) ticks.push(Math.round(v * 1e6) / 1e6);
  return ticks;
}

export function timeTicks(x0, x1, maxCount) {
  const step = [1, 2, 3, 4, 6, 12, 24, 48].find(s => (x1 - x0) / (s * HOUR) <= maxCount) ?? 72;
  const d = new Date(x0);
  d.setMinutes(0, 0, 0);
  if (d.getTime() < x0) d.setHours(d.getHours() + 1);
  while (step <= 24 ? d.getHours() % step : d.getHours()) d.setHours(d.getHours() + 1);
  const ticks = [];
  for (; d.getTime() <= x1; d.setHours(d.getHours() + step)) ticks.push(d.getTime());
  return ticks;
}

export const timeLabel = t => (new Date(t).getHours() === 0 ? fmtShortDay(t) : fmtTime(t));

export function extent(values, pad = 1) {
  const v = values.filter(x => x != null && Number.isFinite(x));
  return [Math.min(...v) - pad, Math.max(...v) + pad];
}

function path(points, sx, sy) {
  let d = '', pen = false;
  for (const [x, y] of points) {
    if (y == null) { pen = false; continue; }
    d += `${pen ? 'L' : 'M'}${sx(x).toFixed(1)} ${sy(y).toFixed(1)}`;
    pen = true;
  }
  return d;
}

export function lineChart(el, cfg) {
  const id = `c${++uid}`;
  let width = 0;
  let hovering = false;
  let pending = false;

  function draw() {
    width = el.clientWidth;
    if (!width) return;
    const h = cfg.height ?? 320;
    const pad = { t: 30, r: 14, b: 30, l: 38, ...cfg.pad };
    const [x0, x1] = cfg.x, [y0, y1] = cfg.y;
    const iw = width - pad.l - pad.r, ih = h - pad.t - pad.b;
    const sx = x => pad.l + ((x - x0) / (x1 - x0)) * iw;
    const sy = y => pad.t + (1 - (y - y0) / (y1 - y0)) * ih;
    const yTicks = cfg.yTicks ?? niceTicks(y0, y1, cfg.yCount ?? 5);
    const xTicks = timeTicks(x0, x1, Math.max(2, Math.floor(iw / 96)));
    const yFmt = cfg.yFormat ?? (v => v);

    const grid = yTicks.map(v => `
      <line class="ch-grid" x1="${pad.l}" x2="${width - pad.r}" y1="${sy(v)}" y2="${sy(v)}"/>
      <text class="ch-tick" x="${pad.l - 10}" y="${sy(v) + 4}" text-anchor="end">${yFmt(v)}</text>`).join('');
    const xLabels = xTicks.map(t => `<text class="ch-tick" x="${sx(t)}" y="${h - 8}" text-anchor="middle">${timeLabel(t)}</text>`).join('');

    const bands = (cfg.bands ?? []).map(b => `<rect x="${sx(b.x0)}" y="${sy(b.y1)}" width="${Math.max(0, sx(b.x1) - sx(b.x0))}" height="${Math.max(0, sy(b.y0) - sy(b.y1))}" fill="${b.fill}" opacity="${b.opacity ?? 0.08}"/>`).join('');

    const vlines = (cfg.vlines ?? []).map(v => `
      <line class="ch-vline ${v.cls ?? ''}" x1="${sx(v.x)}" x2="${sx(v.x)}" y1="${pad.t - 6}" y2="${pad.t + ih}"/>
      ${v.label ? `<text class="ch-vlabel ${v.cls ?? ''}" x="${sx(v.x) + 6}" y="${pad.t - 12}">${v.label}</text>` : ''}`).join('');

    const hlines = (cfg.hlines ?? []).map(l => `
      <line x1="${pad.l}" x2="${width - pad.r}" y1="${sy(l.y)}" y2="${sy(l.y)}" stroke="${l.color}" stroke-width="1.25" stroke-dasharray="4 4"/>
      ${l.label ? `<text class="ch-hlabel" x="${l.align === 'start' ? pad.l + 6 : width - pad.r}" y="${sy(l.y) - 7}" text-anchor="${l.align ?? 'end'}" fill="${l.color}">${l.label}</text>` : ''}`).join('');

    const areas = (cfg.lines ?? []).filter(l => l.area).map(l => {
      const pts = l.points.filter(p => p[1] != null);
      if (!pts.length) return '';
      return `<path d="${path(pts, sx, sy)}L${sx(pts[pts.length - 1][0])} ${sy(y0)}L${sx(pts[0][0])} ${sy(y0)}Z" fill="${l.color}" opacity="${l.area}"/>`;
    }).join('');

    const lines = (cfg.lines ?? []).map(l => {
      const last = [...l.points].reverse().find(p => p[1] != null);
      const draws = cfg.animate && !l.dash;
      return `<path d="${path(l.points, sx, sy)}" fill="none" stroke="${l.color}" stroke-width="${l.width ?? 2}"
          stroke-linecap="round" stroke-linejoin="round" ${l.dash ? `stroke-dasharray="${l.dash}"` : ''}
          opacity="${l.opacity ?? 1}" ${draws ? 'pathLength="1" class="ch-draw"' : ''}/>
        ${l.endDot && last ? `<circle class="ch-halo" cx="${sx(last[0])}" cy="${sy(last[1])}" r="9" fill="${l.color}"/>
          <circle cx="${sx(last[0])}" cy="${sy(last[1])}" r="4" fill="${l.color}" stroke="#fff" stroke-width="2"/>` : ''}`;
    }).join('');

    el.innerHTML = `
      <svg class="ch" width="${width}" height="${h}" viewBox="0 0 ${width} ${h}" role="img" aria-label="${cfg.label ?? 'Chart'}">
        <defs><clipPath id="${id}"><rect x="${pad.l}" y="${pad.t - 20}" width="${iw}" height="${ih + 20}"/></clipPath></defs>
        <g clip-path="url(#${id})">${bands}</g>
        ${grid}${xLabels}
        <g clip-path="url(#${id})">${vlines}${hlines}${areas}${lines}</g>
        <g class="ch-cross" opacity="0">
          <line x1="0" x2="0" y1="${pad.t}" y2="${pad.t + ih}"/>
          ${(cfg.hover?.colors ?? []).map(c => `<circle r="4.5" fill="${c}" stroke="#fff" stroke-width="2"/>`).join('')}
        </g>
        <rect class="ch-hit" x="${pad.l}" y="${pad.t}" width="${iw}" height="${ih}" fill="transparent"/>
      </svg>
      <div class="tt" hidden></div>`;

    if (cfg.hover) bindHover({ sx, sy, pad, ih });
  }

  function bindHover({ sx, sy }) {
    const { xs, values, html } = cfg.hover;
    const svg = el.querySelector('svg');
    const cross = svg.querySelector('.ch-cross');
    const line = cross.querySelector('line');
    const dots = [...cross.querySelectorAll('circle')];
    const tt = el.querySelector('.tt');
    const hit = svg.querySelector('.ch-hit');
    const [x0, x1] = cfg.x;

    const move = e => {
      if (!xs.length) return;
      hovering = true;
      const rect = svg.getBoundingClientRect();
      const px = e.clientX - rect.left;
      const x = x0 + ((px - sx(x0)) / (sx(x1) - sx(x0))) * (x1 - x0);
      let lo = 0, hi = xs.length - 1;
      while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (xs[mid] < x) lo = mid; else hi = mid; }
      const i = Math.abs(xs[lo] - x) < Math.abs(xs[hi] - x) ? lo : hi;
      const cx = sx(xs[i]);
      line.setAttribute('x1', cx); line.setAttribute('x2', cx);
      values(i).forEach((v, j) => {
        if (!dots[j]) return;
        dots[j].setAttribute('opacity', v == null ? 0 : 1);
        dots[j].setAttribute('cx', cx);
        if (v != null) dots[j].setAttribute('cy', sy(v));
      });
      cross.setAttribute('opacity', 1);
      tt.innerHTML = html(i);
      tt.hidden = false;
      const left = cx > width * 0.62 ? cx - tt.offsetWidth - 16 : cx + 16;
      tt.style.transform = `translate(${left}px, 0)`;
    };
    const leave = () => {
      cross.setAttribute('opacity', 0);
      tt.hidden = true;
      hovering = false;
      if (pending) { pending = false; draw(); }   // catch up on live data held back while hovering
    };
    hit.addEventListener('pointermove', move);
    hit.addEventListener('pointerdown', move);
    hit.addEventListener('pointerleave', leave);
  }

  draw();
  cfg.animate = false;
  const ro = new ResizeObserver(() => { if (Math.abs(el.clientWidth - width) > 1) draw(); });
  ro.observe(el);
  return {
    destroy: () => ro.disconnect(),
    // Live charts: redraw with new data, but not under the user's pointer.
    update(next) {
      cfg = { ...next, animate: false };
      if (hovering) pending = true; else draw();
    },
  };
}
