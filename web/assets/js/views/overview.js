import { icons } from '../ui/icons.js';
import { fmt1, fmt2, fmt0, pct, fmtTime, fmtHours, fmtRelDay, fmtDayTime } from '../ui/format.js';
import { pill, dot, reveal, sectionHead, ring, leadMessage, alertCompact, COLORS, LEVEL_WORD } from '../ui/components.js';
import { barnScene } from '../ui/barn.js';
import { lineChart, extent } from '../ui/chart.js';
import { ACTUATORS, effectiveControls, valueLabel, HOUR } from '../store.js';
import { LIMITS } from '../domain/profile.js';

export function render(state) {
  const { sim } = state;
  const r = sim.latest();
  const stage = sim.stageAt(r.h);
  const a = sim.assess();
  const p = sim.prediction();
  const controls = effectiveControls(state);
  const s = sim.session;

  return `
  <section class="hero container">
    <div class="hero__copy">
      <div class="eyebrow" ${reveal(0)}>${pill(a.overall)}<span>${s.barn} · ${s.farm}</span></div>
      <h1 class="display" ${reveal(1)}>${sim.complete ? 'Cure complete' : stage.name}</h1>
      <p class="lead" ${reveal(2)}>Stage ${stage.index + 1} of 4 · hour ${fmt0(r.h - stage.start)} of ${stage.plannedHours}. ${stage.intent}</p>
      <div ${reveal(3)}>${callout(sim, a, stage)}</div>
      <div class="readouts" ${reveal(4)}>
        ${readout('Dry bulb', a.db.level, r.db, '°', `Target ${stage.db[0]}–${stage.db[1]}°`)}
        ${readout('Wet bulb', a.wb.level, r.wb, '°', `Target ${stage.wb[0]}–${stage.wb[1]}°`)}
        ${readout('Humidity', null, r.rh, '%', `Depression ${fmt1(r.db - r.wb)}°`, 0)}
      </div>
    </div>
    <div class="hero__visual" ${reveal(2)}>
      ${barnScene({ progress: r.h / sim.totalHours, controls, assess: a, reading: r, overall: a.overall })}
      <div class="barn-legend">
        ${ACTUATORS.map(x => `<span class="${isActive(x.id, controls[x.id].value) ? 'is-on' : ''}">${icons[x.icon]}${valueLabel(x.id, controls[x.id].value)}${controls[x.id].override ? ' · manual' : ''}</span>`).join('')}
      </div>
    </div>
  </section>

  <section class="container section">
    ${sectionHead(`Hour ${fmt0(r.h)}.`, `${fmt0(sim.totalHours - r.h)} hours left on a ${sim.totalHours}-hour cure.`,
      `<div class="kv"><span>Predicted finish</span><b>${fmtRelDay(p.endAt, sim.now())}, ${fmtTime(p.endAt)}</b></div>`)}
    ${journey(sim, r.h)}
  </section>

  <section class="container section">
    ${sectionHead('Holding the line.', 'Dry and wet bulb against each stage’s target band.')}
    <div class="card chart-card" ${reveal(1)}>
      <div class="chart-card__bar">
        <div class="legend">
          <span><i class="swatch" style="background:${COLORS.green}"></i>Dry bulb</span>
          <span><i class="swatch" style="background:${COLORS.orange}"></i>Wet bulb</span>
          <span><i class="swatch swatch--band"></i>Target band</span>
          <span><i class="swatch swatch--dash"></i>Plan</span>
        </div>
        <div class="seg">${[12, 24, 72, 0].map(v => `<button data-action="range" data-value="${v}" class="${state.chartRange === v ? 'is-active' : ''}">${v ? `${v} h` : 'All'}</button>`).join('')}</div>
      </div>
      <div class="chart" id="main-chart"></div>
    </div>
  </section>

  <section class="container section">
    ${sectionHead('What happens next.', 'Predictions refresh every 30 minutes.')}
    <div class="bento">
      ${predictionTile(sim, p)}
      ${conditionsTile(sim, a, r)}
      ${actuatorTile(controls, r)}
      ${alertsTile(sim)}
    </div>
  </section>`;
}

export function mount(root, state, { enter }) {
  const el = root.querySelector('#main-chart');
  const chart = lineChart(el, chartConfig(state, enter));
  return () => chart.destroy();
}

const isActive = (id, v) => (id === 'damper' ? v > 0 : !!v);

function readout(label, level, value, unit, sub, digits = 1) {
  return `<div class="readout">
    <div class="readout__label">${level ? dot(level) : ''}${label}</div>
    <div class="readout__value"><span class="num" data-count="${value}" data-digits="${digits}">${digits ? fmt1(value) : fmt0(value)}</span><span class="readout__unit">${unit}</span></div>
    <div class="readout__sub">${sub}</div>
  </div>`;
}

function callout(sim, a, stage) {
  if (sim.complete) {
    return `<div class="callout callout--ok"><span class="callout__icon">${icons.check}</span><div><div class="callout__title">Stems snap. The cure is finished.</div><div class="callout__text">Close the session to produce the report.</div></div></div>`;
  }
  if (!a.lead) {
    return `<div class="callout callout--ok"><span class="callout__icon">${icons.check}</span>
      <div><div class="callout__title">Every reading is inside the ${stage.name.toLowerCase()} band.</div>
      <div class="callout__text">Nothing to do. Next reading in <span data-countdown="${sim.nextReadingAt()}"></span>.</div></div></div>`;
  }
  const m = leadMessage(a.lead, stage);
  const open = sim.alerts.find(x => !x.resolvedAt && !x.ackAt && x.severity !== 'low');
  return `<div class="callout callout--${a.lead.level}">
    <span class="callout__icon">${icons.alert}</span>
    <div class="callout__body"><div class="callout__title">${m.title}</div><div class="callout__text">${m.action}</div></div>
    ${open ? `<button class="btn ${a.lead.level === 'act' ? 'btn--light' : 'btn--accent'}" data-action="ack" data-id="${open.id}">Acknowledge</button>` : ''}
  </div>`;
}

function journey(sim, h) {
  const cols = sim.stages.map(s => `${s.plannedHours}fr`).join(' ');
  let nextShown = false;
  const parts = sim.stages.map(s => {
    const f = Math.max(0, Math.min(1, (h - s.start) / (s.end - s.start)));
    const status = f >= 1 ? 'done' : f > 0 ? 'now' : 'next';
    let word = status === 'done' ? 'Done' : status === 'now' ? `Now · ${Math.round(f * 100)}%` : nextShown ? 'Later' : 'Next';
    if (status === 'next') nextShown = true;
    return {
      bar: `<div class="journey__seg is-${status}"><i style="width:${f * 100}%"></i>${status === 'now' ? `<b class="journey__knob" style="left:${f * 100}%"></b>` : ''}</div>`,
      label: `<div class="journey__label is-${status}">
        <span class="journey__state">${status === 'done' ? icons.check : ''}${word}</span>
        <b>${s.name}</b>
        <span>${s.db[0]}–${s.db[1]}° · ${s.plannedHours} h</span>
      </div>`,
    };
  });
  return `<div class="journey" style="--cols:${cols}" ${reveal(1)}>
    <div class="journey__track">${parts.map(p => p.bar).join('')}</div>
    <div class="journey__labels">${parts.map(p => p.label).join('')}</div>
  </div>`;
}

function predictionTile(sim, p) {
  const q = Object.entries(p.quality).sort((a, b) => b[1] - a[1])[0];
  const anomalyLevel = p.anomaly > LIMITS.anomalyHigh ? 'act' : p.anomaly > 0.4 ? 'watch' : 'ok';
  return `<article class="tile tile--predict" ${reveal(1)}>
    <header class="tile__head"><h3>Cure progress</h3><span class="chip">Confidence ${pct(p.confidence)}</span></header>
    <div class="predict">
      ${ring(p.progress, { size: 156, stroke: 11, sub: 'complete' })}
      <div class="predict__eta">
        <span class="kicker">Finishes</span>
        <b class="predict__day">${fmtRelDay(p.endAt, sim.now())}</b>
        <b class="predict__time">${fmtTime(p.endAt)}</b>
        <span class="muted">in ${fmtHours(p.remaining)}</span>
      </div>
    </div>
    <div class="predict__facts">
      <div><span class="kicker">Quality outlook</span><b class="grade">${q[0]}</b><span class="muted">${pct(q[1])} likely</span></div>
      <div><span class="kicker">Anomaly score</span><b>${fmt2(p.anomaly)}</b><span class="muted">${dot(anomalyLevel)} ${anomalyLevel === 'ok' ? 'Normal pattern' : LEVEL_WORD[anomalyLevel]}</span></div>
    </div>
    <a class="tile__link" href="#/predictions">Model ${p.model} · <span data-ago="${p.t}"></span>${icons.arrow}</a>
  </article>`;
}

function conditionsTile(sim, a, r) {
  const pw = sim.power();
  const tiles = [
    { icon: 'drop', label: 'Wet-bulb depression', value: fmt1(r.db - r.wb), unit: '°', level: 'ok', note: 'How fast moisture leaves the leaf' },
    { icon: 'wind', label: 'Airflow', value: fmt2(r.airflow), unit: 'm/s', level: a.airflow.level, note: `Minimum ${LIMITS.minAirflow} m/s with fan on` },
    { icon: 'smoke', label: 'Smoke index', value: fmt0(r.smoke), unit: '', level: a.smoke.level, note: `Limit ${a.smoke.hi} this stage` },
    { icon: pw.charging ? 'sun' : 'battery', label: 'Battery', value: fmt0(pw.soc), unit: '%', level: pw.soc < 30 ? 'watch' : 'ok', note: pw.charging ? `Solar charging · ${fmt0(pw.solarW)} W` : `${fmt0(pw.runtimeH)} h without sun` },
  ];
  return `<article class="tile tile--conditions" ${reveal(2)}>
    <header class="tile__head"><h3>Barn conditions</h3><span class="muted">Reading <span data-ago="${r.t}"></span></span></header>
    <div class="metrics">
      ${tiles.map(t => `<div class="metric">
        <div class="metric__top"><span class="metric__icon">${icons[t.icon]}</span>${dot(t.level)}</div>
        <div class="metric__label">${t.label}</div>
        <div class="metric__value">${t.value}<small>${t.unit}</small></div>
        <div class="metric__note">${t.note}</div>
      </div>`).join('')}
    </div>
  </article>`;
}

function actuatorTile(controls, r) {
  return `<article class="tile" ${reveal(3)}>
    <header class="tile__head"><h3>Equipment</h3><span class="chip chip--green">${Object.values(controls).some(c => c.override) ? 'Manual override' : 'Automatic'}</span></header>
    <ul class="act-list">
      ${ACTUATORS.map(x => {
        const c = controls[x.id];
        return `<li>
          <span class="act-list__icon ${isActive(x.id, c.value) ? 'is-on' : ''} ${x.id === 'fan' && c.value ? 'is-spinning' : ''}">${icons[x.icon]}</span>
          <div><b>${x.name}</b><span class="muted">${x.relay} · ${c.override ? `manual, <span data-countdown="${c.override.until}"></span> left` : 'auto'}</span></div>
          <span class="act-list__state">${valueLabel(x.id, c.value)}</span>
        </li>`;
      }).join('')}
    </ul>
    <a class="tile__link" href="#/controls">Set-point ${fmt1(r.ctrl.setpoint)}° ± ${LIMITS.hysteresis}° · Open controls${icons.arrow}</a>
  </article>`;
}

function alertsTile(sim) {
  const list = sim.alerts.slice(0, 4);
  const open = sim.alerts.filter(x => !x.resolvedAt).length;
  return `<article class="tile tile--alerts" ${reveal(4)}>
    <header class="tile__head"><h3>Alerts</h3><span class="chip ${open ? 'chip--orange' : ''}">${open} open</span></header>
    <ul class="alert-minis">${list.map(alertCompact).join('')}</ul>
    <a class="tile__link" href="#/alerts">All alerts this cure${icons.arrow}</a>
  </article>`;
}

function chartConfig(state, animate) {
  const { sim } = state;
  const last = sim.latest();
  const span = (state.chartRange || last.h) * HOUR;
  const x0 = Math.max(sim.session.startedAt, last.t - span);
  const x1 = Math.min(sim.session.plannedEndAt, last.t + Math.max(1.5 * HOUR, (last.t - x0) * 0.12));
  const rs = sim.readings.filter(r => r.t >= x0);

  const bands = [], vlines = [];
  for (const s of sim.stages) {
    const s0 = sim.timeAt(s.start), s1 = sim.timeAt(s.end);
    if (s1 < x0 || s0 > x1) continue;
    const b0 = Math.max(s0, x0), b1 = Math.min(s1, x1);
    bands.push({ x0: b0, x1: b1, y0: s.db[0], y1: s.db[1], fill: COLORS.green, opacity: 0.075 });
    bands.push({ x0: b0, x1: b1, y0: s.wb[0], y1: s.wb[1], fill: COLORS.orange, opacity: 0.085 });
    if (s0 >= x0) vlines.push({ x: s0, label: s.name });
  }
  vlines.push({ x: last.t, label: 'Now', cls: 'is-now' });

  const plan = [];
  for (let t = x0; t <= x1; t += 0.5 * HOUR) plan.push([t, sim.target((t - sim.session.startedAt) / HOUR).db]);

  const visibleBands = bands.filter(b => b.x1 > x0);
  const [lo, hi] = extent([...rs.flatMap(r => [r.db, r.wb]), ...visibleBands.flatMap(b => [b.y0, b.y1])], 1);

  return {
    label: 'Dry and wet bulb temperatures against target bands',
    height: 360,
    x: [x0, x1], y: [Math.floor(lo), Math.ceil(hi)],
    yFormat: v => `${v}°`,
    animate,
    bands, vlines,
    lines: [
      { points: plan, color: COLORS.ink, width: 1.25, dash: '3 5', opacity: 0.35 },
      { points: rs.map(r => [r.t, r.wb]), color: COLORS.orange, width: 2.25, endDot: true },
      { points: rs.map(r => [r.t, r.db]), color: COLORS.green, width: 2.25, endDot: true },
    ],
    hover: {
      xs: rs.map(r => r.t),
      colors: [COLORS.green, COLORS.orange],
      values: i => [rs[i].db, rs[i].wb],
      html: i => {
        const r = rs[i];
        return `<div class="tt__time">${fmtDayTime(r.t)} · ${sim.stages[r.stage].name}</div>
          <div class="tt__row"><i style="background:${COLORS.green}"></i>Dry bulb<b>${fmt1(r.db)}°</b></div>
          <div class="tt__row"><i style="background:${COLORS.orange}"></i>Wet bulb<b>${fmt1(r.wb)}°</b></div>
          <div class="tt__row"><i></i>Humidity<b>${r.rh}%</b></div>
          ${r.flag !== 'valid' ? `<div class="tt__flag">Reading marked ${r.flag}</div>` : ''}
          ${r.buffered ? '<div class="tt__flag">Buffered on SD, uploaded later</div>' : ''}`;
      },
    },
  };
}
