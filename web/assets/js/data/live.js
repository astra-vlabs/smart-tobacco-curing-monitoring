// Live data from the gateway (server/api.py): one snapshot over REST, then
// Server-Sent Events for readings, status and alert changes. EventSource
// reconnects by itself; the UI shows the stream state while it does.

const HISTORY_RANGES = { 15: 180, 60: 360, 360: 360, 1440: 480 };   // minutes -> points

export function createLive() {
  const state = {
    available: null,        // null = checking, false = no gateway (static hosting)
    streaming: false,
    status: null,
    reading: null,
    alerts: [],
    leaf: null,             // leaf colour: photos per label, model, latest label (server/leaf.py)
    history: [],
    range: 60,
  };
  const listeners = new Set();
  let es = null;
  let retryTimer = null;

  const emit = kind => listeners.forEach(fn => fn(kind, state));

  async function getJSON(path) {
    const r = await fetch(path, { cache: 'no-store' });
    if (!r.ok) throw new Error(`${path}: ${r.status}`);
    return r.json();
  }

  async function start() {
    try {
      const live = await getJSON('/api/live');
      state.available = true;
      state.status = live.status;
      state.reading = live.reading;
      state.alerts = live.alerts;
      state.leaf = live.leaf ?? null;
      await loadHistory(state.range);
      connect();
    } catch {
      state.available = false;
      clearTimeout(retryTimer);
      retryTimer = setTimeout(start, 10000);   // the server may still be starting
    }
    emit('all');
  }

  function connect() {
    es?.close();
    es = new EventSource('/api/events');
    es.onopen = () => { state.streaming = true; emit('stream'); };
    es.onerror = () => { state.streaming = false; emit('stream'); };
    es.addEventListener('status', e => { state.status = JSON.parse(e.data); emit('status'); });
    es.addEventListener('reading', e => {
      const r = JSON.parse(e.data);
      state.reading = r;
      appendHistory(r);
      emit('reading');
    });
    es.addEventListener('leaf', e => {
      if (state.leaf) state.leaf = { ...state.leaf, latest: JSON.parse(e.data) };
      emit('leaf');
    });
    es.addEventListener('leafstatus', e => { state.leaf = JSON.parse(e.data); emit('leaf'); });
    es.addEventListener('alert', e => {
      const a = JSON.parse(e.data);
      const i = state.alerts.findIndex(x => x.id === a.id);
      if (i >= 0) state.alerts[i] = a; else state.alerts.unshift(a);
      emit('alerts');
    });
  }

  function appendHistory(r) {
    const last = state.history[state.history.length - 1];
    const bucketMs = (state.range * 60 * 1000) / (HISTORY_RANGES[state.range] || 360);
    const point = { t: r.at, alarm: r.alarm ? 1 : 0 };
    if (r.temp != null && r.quality.temp !== 'rejected') point.temp = r.temp;
    if (r.hum != null && r.quality.hum !== 'rejected') point.hum = r.hum;
    if (r.gas != null && r.quality.gas !== 'rejected') { point.gas = r.gas; point.gas_max = r.gas; }
    if (last && r.at - last.t < bucketMs) {
      // Same bucket as the last point: keep the peak gas so alarms stay visible.
      Object.assign(last, point, { t: last.t, gas_max: Math.max(last.gas_max ?? 0, point.gas_max ?? 0),
        alarm: Math.max(last.alarm ?? 0, point.alarm) });
    } else {
      state.history.push(point);
    }
    const from = Date.now() - state.range * 60 * 1000;
    while (state.history.length && state.history[0].t < from) state.history.shift();
  }

  async function loadHistory(minutes) {
    state.range = minutes;
    const data = await getJSON(`/api/readings?minutes=${minutes}&points=${HISTORY_RANGES[minutes] || 360}`);
    state.history = data.points;
    emit('history');
  }

  async function post(path, body = {}) {
    try {
      const r = await fetch(path, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const data = await r.json().catch(() => ({}));
      return r.ok ? { ok: true, data } : { ok: false, error: data.error || `Request failed (${r.status})` };
    } catch {
      return { ok: false, error: 'The SmartCure server is not answering.' };
    }
  }

  // Stage changes answer with the new status: show it now rather than at the next event.
  async function withStatus(request) {
    const res = await request;
    if (res.ok && res.data.status) { state.status = res.data.status; emit('status'); }
    return res;
  }

  return {
    state,
    start,
    loadHistory,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    acknowledge: (id, by = 'Dashboard') => post(`/api/alerts/${id}/ack`, { by }),
    command: (command, value) => post('/api/device/command', { command, value, by: 'Dashboard' }),
    setStage: stage => withStatus(post('/api/stage', { stage, by: 'Dashboard' })),
    setStageParams: (stage, params) => withStatus(post('/api/stage/params', { stage, params, by: 'Dashboard' })),
    setPreset: preset => withStatus(post('/api/stage/preset', { preset, by: 'Dashboard' })),
    // capture | train | undo | clear; each answers with the new leaf status.
    leaf: async (action, body = {}) => {
      const res = await post(`/api/leaf/${action}`, { ...body, by: 'Dashboard' });
      if (res.ok && res.data.leaf) { state.leaf = res.data.leaf; emit('leaf'); }
      return res;
    },
  };
}
