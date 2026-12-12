// The alert engine from src/nim/alerts.py and the scoring from src/nim/score.py, for the browser.
// tests/test_parity.py runs both on every shipped alert and requires identical results.
(function (root) {
  function merge(list) {
    const out = [];
    for (const [a, b] of list.slice().sort((x, y) => x[0] - y[0] || x[1] - y[1])) {
      const last = out[out.length - 1];
      if (last && a <= last[1]) last[1] = Math.max(last[1], b);
      else out.push([a, b]);
    }
    return out;
  }

  function subtract(spans, windows) {
    for (const [w0, w1] of windows) {
      const kept = [];
      for (const [a, b] of spans) {
        if (w1 <= a || w0 >= b) { kept.push([a, b]); continue; }
        if (a < w0) kept.push([a, w0]);
        if (w1 < b) kept.push([w1, b]);
      }
      spans = kept;
    }
    return spans;
  }

  // rows: [key, site_id, t0, t1][]; work: {site_id: [t0, t1][]}
  function evaluate(rows, alert, end, work) {
    const present = new Map(), site = new Map();
    for (const [key, siteId, t0, t1] of rows) {
      if (!present.has(key)) present.set(key, []);
      present.get(key).push([t0, t1]);
      site.set(key, siteId);
    }
    const out = [];
    for (const key of [...present.keys()].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))) {
      let spans = merge(present.get(key));
      if (alert.quiet_in_work) spans = subtract(spans, work[site.get(key)] || []);
      let current = null;
      for (const [a, b] of spans) {
        if (current && a - current.seen < alert.clear_after) { current.seen = b; continue; }
        if (b - a < alert.fire_after || a + alert.fire_after >= end) continue;
        current = { key, site_id: site.get(key), fired: a + alert.fire_after, seen: b };
        out.push(current);
      }
    }
    for (const i of out) {
      const cleared = i.seen + alert.clear_after;
      i.cleared = cleared < end ? cleared : null;
      delete i.seen;
    }
    return out.sort((x, y) => x.fired - y.fired || (x.key < y.key ? -1 : 1));
  }

  // faults: {id: {kind, t0, t1}}; effects: {key: [fault ids]}
  function classify(instances, faults, effects, work) {
    const seen = new Set();
    for (const i of instances) {
      const hit = (effects[i.key] || []).find((f) => faults[f].t0 <= i.fired && i.fired <= faults[f].t1) || null;
      i.fault = hit;
      if (hit) { i.class = seen.has(hit) ? "repeat" : "found"; seen.add(hit); }
      else if ((work[i.site_id] || []).some(([a, b]) => a <= i.fired && i.fired <= b)) i.class = "planned";
      else i.class = "noise";
    }
    return instances;
  }

  // run: (sql) => rows. Reads the reference tables once.
  function loadTruth(run) {
    const work = {}, faults = {}, effects = {};
    for (const [s, a, b] of run("SELECT site_id, t0, t1 FROM planned_work ORDER BY t0")) (work[s] = work[s] || []).push([a, b]);
    for (const [f, kind, t0, t1] of run("SELECT fault_id, kind, t0, t1 FROM truth_faults")) faults[f] = { kind, t0, t1 };
    for (const [f, key] of run("SELECT fault_id, key FROM truth_effects")) (effects[key] = effects[key] || []).push(f);
    return { work, faults, effects };
  }

  const api = { evaluate, classify, loadTruth };
  if (typeof module !== "undefined") module.exports = api;
  else root.NimEngine = api;
})(typeof window === "undefined" ? globalThis : window);
