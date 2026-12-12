// The SQL lab: runs the visitor's query on the full 13 weeks, inside the browser. Nothing is sent anywhere.
(function () {
  const $ = (id) => document.getElementById(id);
  const { catalogs, end, start, kinds } = JSON.parse($("lab-data").textContent);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const when = (m) => new Date(start + m * 60000).toISOString().slice(0, 16).replace("T", " ");
  let db = null, truth = null;

  const run = (sql) => {
    const res = db.exec(sql);
    return res.length ? res[0].values : [];
  };

  async function load() {
    if (db) return;
    $("lab-status").textContent = "Loading the data (about 6 MB, first run only)…";
    const [SQL, buf] = await Promise.all([
      initSqlJs({ locateFile: (f) => "../vendor/" + f }),
      fetch("../nim.sqlite").then((r) => { if (!r.ok) throw new Error("Could not load the data file."); return r.arrayBuffer(); }),
    ]);
    db = new SQL.Database(new Uint8Array(buf));
    truth = NimEngine.loadTruth(run);
  }

  function pick() {
    const [cat, id] = $("lab-alert").value.split("/");
    const a = catalogs[cat].find((x) => x.id === id);
    $("lab-sql").value = a.sql;
    $("lab-fire").value = a.fire_after;
    $("lab-clear").value = a.clear_after;
    $("lab-quiet").checked = a.quiet_in_work;
  }

  async function go() {
    const out = $("lab-out");
    $("lab-run").disabled = true;
    try {
      await load();
      const sql = $("lab-sql").value;
      if (/truth_/i.test(sql)) throw new Error("The truth_ tables are the answer key. An alert has to find faults without them.");
      const res = db.exec(sql);
      if (res.length && res[0].columns.join() !== "key,site_id,t0,t1")
        throw new Error("The query must return four columns, in this order: key, site_id, t0, t1.");
      const minutes = (id) => Math.max(0, Math.floor(Number($(id).value) || 0));
      const alert = { fire_after: minutes("lab-fire"), clear_after: minutes("lab-clear"), quiet_in_work: $("lab-quiet").checked };
      const hits = NimEngine.classify(NimEngine.evaluate(res.length ? res[0].values : [], alert, end, truth.work),
        truth.faults, truth.effects, truth.work);
      show(hits);
      $("lab-status").textContent = "";
    } catch (e) {
      $("lab-status").textContent = "";
      out.innerHTML = `<p class="error">${esc(e.message || e)}</p>`;
    }
    $("lab-run").disabled = false;
  }

  function show(hits) {
    const n = { found: 0, repeat: 0, planned: 0, noise: 0 };
    const first = {};
    for (const h of hits) { n[h.class]++; if (h.fault && !(h.fault in first)) first[h.fault] = h.fired; }
    const weeks = end / 10080, needless = n.planned + n.noise;
    const rows = Object.entries(kinds).map(([k, label]) => {
      const all = Object.entries(truth.faults).filter(([, f]) => f.kind === k);
      const got = all.filter(([id]) => id in first);
      const waits = got.map(([id, f]) => first[id] - f.t0).sort((a, b) => a - b);
      const mid = waits.length ? (waits[(waits.length - 1) >> 1] + waits[waits.length >> 1]) / 2 : null;
      return got.length ? `<tr><td>${label}</td><td class="n">${got.length} of ${all.length}</td><td class="n">${Math.round(mid).toLocaleString("en-US")} min</td></tr>` : "";
    }).join("");
    $("lab-out").innerHTML = `
      <div class="tiles">
        <div class="tile"><b>${(hits.length / weeks).toFixed(1)}</b>alerts a week (${hits.length} in total)</div>
        <div class="tile"><b>${Object.keys(first).length}</b>different faults found</div>
        <div class="tile"><b>${needless}</b>needless alerts: ${n.noise} with nothing wrong, ${n.planned} from planned work</div>
      </div>
      ${rows ? `<h3>Faults found, by kind</h3><div class="scroll"><table><tr><th>Kind of fault</th><th class="n">Found</th><th class="n">Median time to alert</th></tr>${rows}</table></div>` : ""}
      ${hits.length ? `<h3>First alerts</h3><div class="scroll"><table><tr><th>Fired (UTC)</th><th>Site</th><th>Equipment</th><th>Result</th></tr>${hits.slice(0, 12).map((h) =>
        `<tr><td>${when(h.fired)}</td><td>${esc(h.site_id)}</td><td>${esc(h.key)}</td><td><i class="key ${h.class}"></i>${
          { found: "Found a fault", repeat: "Same fault again", planned: "Planned work", noise: "Nothing wrong" }[h.class]}${
          h.fault ? ": " + kinds[truth.faults[h.fault].kind].toLowerCase() : ""}</td></tr>`).join("")}</table></div>` : "<p>No alert fired.</p>"}`;
  }

  $("lab-alert").addEventListener("change", pick);
  $("lab-run").addEventListener("click", go);
  pick();
})();
