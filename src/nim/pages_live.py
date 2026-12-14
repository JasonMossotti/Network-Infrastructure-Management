"""The live data page: where real data would come from, and what the routing lab proved."""
from __future__ import annotations

from datetime import date
from html import escape

from .model import KIND_LABEL
from .pages import REPO, page, tiles
from .pages_ops import table

SOURCES = [
    ("Sites, equipment and cables", "NetBox", "Tested against a stand-in server that answers in NetBox’s format. Not yet run against a real NetBox."),
    ("Telemetry", "Prometheus, which can collect from SNMP and gNMI", "Run against a real Prometheus server in the lab."),
    ("Planned work", "Carrier calendar notices in the industry’s standard format", "Run in the lab with a notice the lab wrote."),
    ("Routers", "FRR, an open-source router", "Run against real FRR routers in the lab."),
    ("Repairs, visits, team and spares", "The team’s own ticket and staffing systems", "No reader yet. These pages use simulated records only.")]


def live_page(cfg, res):
    lab, kind = res["lab"], {s["site_id"]: KIND_LABEL[s["kind"]] for s in res["network"]["sites"]}
    tests = [t for r in lab["sites"].values() for t in r["tests"]]
    same = sum(t["same"] for t in tests)
    d = lab["drill"]
    when = f'{date.fromisoformat(lab["date"]):%d %b %Y}'
    gate = table(["Site", "Kind", "#Routers and switches", "#Links", "#Outages tried", "#Left working equipment cut off", "#Same answer as the gate"], [
        (s, kind[s], r["devices"], r["links"], len(r["tests"]), sum(bool(t["lost"]) for t in r["tests"]), sum(t["same"] for t in r["tests"])) for s, r in lab["sites"].items()])
    fired = {f["key"]: f for f in d["fired"]}
    drill = table(["What was broken, at minute 1", "Equipment", "Should it page?", "What happened"], [
        (escape(b["what"]), b["key"], "Yes" if b["alert"] else "No",
         f'Paged at minute {fired[b["key"]]["minute"]:.0f}' if b["key"] in fired else "No page") for b in d["broken"]])
    passed = same == len(tests) and {f["key"] for f in d["fired"]} == {b["key"] for b in d["broken"] if b["alert"]}
    body = f"""<h1>Would this work on a real network?</h1>
<p class="lead">The rest of this site runs on simulated data. This page shows the parts that have also run on real router software, and the parts that have not.</p>
{tiles([(f"{same} of {len(tests)}", "router outages where the change gate gave the right answer"), (f'{len(d["fired"])} of {sum(bool(b["alert"]) for b in d["broken"])}', "lab faults that paged, with no false pages" if passed else "lab faults that paged"),
        (f'{d["watched"]} of {d["alerts"]}', "alerts the lab has data for"), ("Read only", "the connections cannot change a device")])}
<section><h2>The change gate against real routers</h2>
<p>The lab builds three sites from the demo’s network map. Each device is an FRR router running BGP, the protocol large networks use to find paths. The lab then takes equipment out of service and checks which devices still answer from outside. The gate must name the same devices.</p>
{gate}
<p class="small muted">The outages include single failures, the planned changes on the Change gate page, and random mixes. The backbone between sites is not in the lab.</p></section>
<section><h2>The alerts on live data</h2>
<p>Two more sites ran for {d["minutes"]} real minutes. The routers fed Prometheus, the read-only connection fed the same tables the simulator fills, and the proposed alerts ran unchanged.</p>
{drill}
<p class="small muted">Without the carrier’s notice, the announced work would have paged too. The lab has no optics, sensors or servers, so the other {d["alerts"] - d["watched"]} alerts have no data there. The tool lists such alerts, so silence is never taken as good news.</p></section>
<section><h2>Where real data would come from</h2>
{table(["Data", "Source", "How far it has been tested"], [tuple(map(escape, s)) for s in SOURCES])}
<ul><li>Every connection only reads. A test checks that nothing else is ever sent.</li>
<li>Missing data is reported as missing. It is never counted as healthy.</li>
<li>Access tokens come from the environment, never from a file in the project, and are not sent over an unencrypted link to another machine.</li></ul></section>
<section><h2>Check it yourself</h2>
<p>These results are from {when}, using {escape(lab["routers"])} and {escape(lab["telemetry"])}. The lab runs again every week and whenever the code it tests changes. <a href="{REPO}/actions/runs/{lab["run"]}">See this run</a>, or <a href="{REPO}/blob/main/lab/run.py">read the lab’s code</a>.</p></section>"""
    return page("live", "Live data", body)
