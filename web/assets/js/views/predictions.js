import { icons } from '../ui/icons.js';
import { fmt1, fmt2, pct, fmtTime, fmtHours, fmtRelDay, fmtDayTime } from '../ui/format.js';
import { reveal, sectionHead, ring, bar, dot, COLORS, LEVEL_WORD } from '../ui/components.js';
import { lineChart, extent } from '../ui/chart.js';
import { MODEL } from '../data/fixtures.js';
import { LIMITS } from '../domain/profile.js';

export function render({ sim }) {
  const p = sim.prediction();
  const now = sim.now();
  const qualitySorted = Object.entries(p.quality).sort((a, b) => b[1] - a[1]);
  const anomalyLevel = p.anomaly > LIMITS.anomalyHigh ? 'act' : p.anomaly > 0.4 ? 'watch' : 'ok';
  const maxImp = MODEL.importance[0][1];

  return `
  <section class="container page-head">
    <div class="eyebrow" ${reveal(0)}><span class="chip">${icons.spark}Model ${p.model}</span><span>Refreshed <span data-ago="${p.t}"></span></span></div>
    <h1 class="display display--md" ${reveal(1)}>What happens next.</h1>
    <p class="lead" ${reveal(2)}>Four models read this cure every 30 minutes. They estimate the stage, the finish time, the quality and how unusual the pattern looks. Each estimate shows its confidence.</p>
  </section>

  <section class="container">
    <div class="card predict-hero" ${reveal(3)}>
      ${ring(p.progress, { size: 220, stroke: 14, sub: 'of the cure' })}
      <div class="predict-hero__main">
        <span class="kicker">Estimated finish</span>
        <div class="predict-hero__when"><b>${fmtRelDay(p.endAt, now)}</b><b class="accent">${fmtTime(p.endAt)}</b></div>
        <p class="muted">${fmtDayTime(p.endAt)}, about ${fmtHours(p.remaining)} from the last estimate. Progress = elapsed ÷ (elapsed + remaining).</p>
      </div>
      <dl class="predict-hero__facts">
        <div><dt>Confidence</dt><dd>${pct(p.confidence)}</dd>${bar(p.confidence)}</div>
        <div><dt>Stage now</dt><dd>${sim.stages[p.stage].name}</dd>${bar(p.stageProbs[p.stage])}</div>
        <div><dt>Anomaly</dt><dd>${fmt2(p.anomaly)}</dd>${bar(p.anomaly, anomalyLevel === 'ok' ? COLORS.green : COLORS.orange)}</div>
      </dl>
    </div>
  </section>

  <section class="container section">
    ${sectionHead('The estimate settles.', 'Each point is the predicted total cure length when it was made.')}
    <div class="grid-2">
      <article class="tile" ${reveal(1)}>
        <header class="tile__head"><h3>Predicted cure length</h3><span class="muted">Plan ${sim.totalHours} h</span></header>
        <div class="chart" id="eta-chart"></div>
      </article>
      <article class="tile" ${reveal(2)}>
        <header class="tile__head"><h3>Anomaly score</h3><span class="pill pill--${anomalyLevel}">${dot(anomalyLevel)}${anomalyLevel === 'ok' ? 'Normal' : LEVEL_WORD[anomalyLevel]} · ${fmt2(p.anomaly)}</span></header>
        <div class="chart" id="anomaly-chart"></div>
      </article>
    </div>
  </section>

  <section class="container section">
    ${sectionHead('Why it thinks so.', 'Every prediction carries its reasons.')}
    <div class="grid-3">
      <article class="tile" ${reveal(1)}>
        <header class="tile__head"><h3>Quality outlook</h3></header>
        <div class="grade-hero"><b class="grade grade--xl">${qualitySorted[0][0]}</b><span class="muted">Most likely grade · ${pct(qualitySorted[0][1])}</span></div>
        <ul class="bars">${['A', 'B', 'C'].map(k => `<li><span>Grade ${k}</span>${bar(p.quality[k], k === 'A' ? COLORS.green : k === 'B' ? COLORS.ink : COLORS.orange)}<b>${pct(p.quality[k])}</b></li>`).join('')}</ul>
      </article>
      <article class="tile" ${reveal(2)}>
        <header class="tile__head"><h3>Stage classifier</h3></header>
        <ul class="bars bars--stack">${sim.stages.map((s, i) => `<li class="${i === p.stage ? 'is-strong' : ''}"><span>${s.name}</span>${bar(p.stageProbs[i], i === p.stage ? COLORS.green : '#C9CCC9')}<b>${pct(p.stageProbs[i])}</b></li>`).join('')}</ul>
        <p class="muted small">Random forest on elapsed time, dry/wet bulb, their 1 h and 6 h slopes, and degree-hours.</p>
      </article>
      <article class="tile" ${reveal(3)}>
        <header class="tile__head"><h3>What drives it</h3></header>
        <ul class="bars bars--stack">${MODEL.importance.slice(0, 6).map(([k, v]) => `<li><span>${k}</span>${bar(v / maxImp, COLORS.ink)}<b>${pct(v)}</b></li>`).join('')}</ul>
      </article>
    </div>
  </section>

  <section class="container section">
    ${sectionHead('Held to account.', 'Acceptance targets from the blueprint, measured on unseen sessions.')}
    <div class="targets" ${reveal(1)}>
      ${target('Stage accuracy', pct(MODEL.stageAccuracy), '≥ 85%', true)}
      ${target('Time-to-finish error', `${fmt1(MODEL.maeHours)} h`, '≤ 8 h MAE', true)}
      ${target('False anomaly alerts', `${fmt1(MODEL.falseAnomaliesPerCure)}`, '≤ 1 per cure', true)}
      <div class="target target--meta"><span class="kicker">${MODEL.name}</span><b>v${MODEL.version}</b><span class="muted">Trained ${MODEL.trainedOn} on ${MODEL.trainingSessions} sessions, split by session</span></div>
    </div>
  </section>`;
}

const target = (label, value, goal, met) => `<div class="target">
  <span class="kicker">${label}</span><b>${value}</b>
  <span class="target__goal ${met ? 'is-met' : ''}">${met ? icons.check : ''}Target ${goal}</span>
</div>`;

export function mount(root, { sim }, { enter }) {
  const preds = sim.predictions;
  const x0 = sim.session.startedAt, x1 = sim.latest().t;
  const total = preds.map(p => p.h + p.remaining);
  const [lo, hi] = extent([...total, sim.totalHours], 3);

  const eta = lineChart(root.querySelector('#eta-chart'), {
    label: 'Predicted total cure length over time',
    height: 260, x: [x0, x1], y: [Math.floor(lo), Math.ceil(hi)], animate: enter,
    yFormat: v => `${v} h`, pad: { l: 52 },
    hlines: [{ y: sim.totalHours, color: COLORS.ink, label: 'Plan', align: 'start' }],
    lines: [{ points: preds.map((p, i) => [p.t, total[i]]), color: COLORS.green, width: 2.25, endDot: true }],
    hover: {
      xs: preds.map(p => p.t), colors: [COLORS.green], values: i => [total[i]],
      html: i => `<div class="tt__time">${fmtDayTime(preds[i].t)}</div>
        <div class="tt__row"><i style="background:${COLORS.green}"></i>Cure length<b>${fmt1(total[i])} h</b></div>
        <div class="tt__row"><i></i>Confidence<b>${pct(preds[i].confidence)}</b></div>`,
    },
  });

  const anomaly = lineChart(root.querySelector('#anomaly-chart'), {
    label: 'Anomaly score over time',
    height: 260, x: [x0, x1], y: [0, 1], yTicks: [0, 0.2, 0.4, 0.6, 0.8, 1], animate: enter,
    yFormat: v => v.toFixed(1),
    hlines: [{ y: LIMITS.anomalyHigh, color: COLORS.orange, label: 'Alert at 0.60' }],
    lines: [{ points: preds.map(p => [p.t, p.anomaly]), color: COLORS.ink, width: 1.75, area: 0.06, endDot: true }],
    hover: {
      xs: preds.map(p => p.t), colors: [COLORS.ink], values: i => [preds[i].anomaly],
      html: i => `<div class="tt__time">${fmtDayTime(preds[i].t)}</div>
        <div class="tt__row"><i style="background:${COLORS.ink}"></i>Anomaly<b>${fmt2(preds[i].anomaly)}</b></div>`,
    },
  });

  return () => { eta.destroy(); anomaly.destroy(); };
}
