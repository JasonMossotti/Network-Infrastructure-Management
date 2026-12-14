"""Turn the results into static pages. Every number on a page comes from `results`; none is typed in."""
from __future__ import annotations

import json
from datetime import timedelta
from html import escape

from .alerts import load_catalog
from .model import KIND_LABEL

KINDS = {
    "optic_degrade": "Fading optic", "connector_dirty": "Dirty fiber connector", "link_outage": "External link outage",
    "fiber_cut": "Fiber cut", "psu_fail": "Failed power supply", "fan_fail": "Failed fan",
    "device_crash": "Router or switch down", "memory_leak": "Memory leak", "bgp_fault": "BGP session fault",
    "site_isolated": "Whole site cut off", "cooling_fault": "Cooling failure", "server_dead": "Server down",
    "server_disk": "Failing disk", "server_memory": "Failing memory", "gpu_fault": "GPU fault"}
CLASS_LABEL = {"found": "Found a fault", "repeat": "Same fault again", "planned": "Planned work", "noise": "Nothing wrong"}
REPO = "https://github.com/JasonMossotti/Network-Infrastructure-Management"
TABS = [("", "Overview"), ("alerts", "Alerts"), ("events", "Events"), ("repairs", "Repairs"), ("field", "Field"),
        ("reliability", "Reliability"), ("team", "Team"), ("review", "Review"),
        ("changes", "Changes"), ("sites", "Capacity"), ("live", "Live")]

# The work of several operations managers, and where each part lives. Phases are the build order in the README.
FUNCTIONS = [
    ("Maintenance operations", "Alerts worth waking someone for; faults noticed early", "Alert workbench", "Built"),
    ("Hardware reliability", "Parts that fail too often; evidence for the vendor; repairs that did not hold", "Fleet reliability", "Built"),
    ("Incident and repair", "One fault, one owner, next step; returns to the vendor", "Event desk, Repair pipeline", "Built"),
    ("Field operations", "Technician visits by region and time zone; done on time; done right the first time; demand forecast", "Field operations", "Built"),
    ("Team leadership", "Cover on every shift; skills evidence; training and onboarding", "Team development, Handoff and review", "Built"),
    ("Change safety", "Overlapping work; the last redundant path; changes that match a known defect", "Change gate", "Built"),
    ("Capacity and site planning", "Power, space and spares by site; sites ready to open or close", "Capacity and site readiness", "Built"),
    ("Path to production", "Read-only connections to real sources; results checked on real routers", "Live data", "Built"),
]


def minutes(m):
    if m is None:
        return "never"
    if m < 120:
        return f"{m} min"
    return f"{m / 60:.0f} hours" if m < 2880 else f"{m / 1440:.1f} days"


def pct(x):
    return f"{x * 100:.0f}%"


def page(tab, title, body, scripts=""):
    up = "../" if tab else ""
    nav = "".join(f'<a href="{up}{t + "/" if t else ("" if up else "./")}"{" aria-current=page" if t == tab else ""}>{n}</a>'
                  for t, n in TABS)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · Network Infrastructure Management</title>
<link rel="stylesheet" href="{up}style.css">
</head>
<body>
<nav><div><b>Network Infrastructure Management</b>{nav}<a href="{REPO}">Code</a></div></nav>
<main>
{body}
</main>
<footer>Portfolio demonstration. All data, sites and equipment are synthetic and fictional. Not affiliated with, or based on internal information from, any real company.</footer>
<script src="{up}site.js"></script>{scripts}
</body>
</html>
"""


def tiles(items):
    return '<div class="tiles">' + "".join(f'<div class="tile"><b>{v}</b>{label}</div>' for v, label in items) + "</div>"


def overview(cfg, res):
    cur, new, rel, net = res["current"], res["proposed"], res["reliability"], res["network"]
    as_of = cfg["start"] + timedelta(minutes=cfg["minutes"])
    quiet = max((a for a in cur["per_alert"] if a["priority"] == "page" and not a["faults"]), key=lambda a: a["fired"])
    flagged = [g for g in rel["groups"] if g["flagged"]]
    pipeline, quality = res["repairs"]["pipeline"], res["field"]["quality"]
    decide = [
        f'<b>Adopt the proposed alerts.</b> They page {new["pages_per_week"]} times a week, where the current ones page '
        f'{cur["pages_per_week"]} times, and they find {new["faults_found"]} of {new["faults"]} faults where the current ones '
        f'find {cur["faults_found"]}. <a href="alerts/">See the trade-offs</a>.',
        f'<b>Retire “{escape(quiet["name"])}”.</b> It paged {quiet["fired"]} times in {cfg["period"]["weeks"]} weeks and never '
        f'pointed to a fault.',
        "<b>Raise two part problems with the vendors.</b> " if len(flagged) == 2 else "<b>Raise part problems with the vendors.</b> ",
    ]
    decide[2] += "; ".join(f'{escape(g["part"].capitalize())} {escape(g["group"])} failed {g["failures"]} times, where its peers '
                           f'predict {g["expected"]}' for g in flagged) + '. <a href="reliability/">See the evidence</a>.'
    for q in quality:
        if q["late_flag"]:
            decide.append(f'<b>Raise late arrivals with the field contractor.</b> {q["worked_by"]}s arrived late for {q["late"]} of {q["visits"]} visits. '
                          f'<a href="field/">See the comparison</a>.')
    team, goal = res["team"], res["team"]["training"]["steps"][0]
    decide.append(f'<b>Train {goal["name"]} in {team["skills"][goal["skill"]].lower()}.</b> {sum(bool(c["gaps"]) for c in team["ahead"])} of the next '
                  f'{len(team["ahead"])} shifts lack a skill, and this closes {goal["closes"]} of {team["training"]["gaps"]} gaps. <a href="team/">See the plan</a>.')
    stop = [c for c in res["changes"]["changes"] if c["verdict"] == "Stop"]
    if stop:
        decide.append(f'<b>Stop {len(stop)} planned change{"s" if len(stop) > 1 else ""}.</b> As written, they could cut off a site or bring in a known defect: '
                      f'{", ".join(c["change_id"] for c in stop)}. <a href="changes/">See the reasons</a>.')
    full = [r for r in res["capacity"]["forecast"] if r["flagged"]]
    if full:
        decide.append(f'<b>Order capacity for {full[0]["site_id"]}.</b> Its {full[0]["resource"]} reaches the planning limit in about {full[0]["weeks_left"]:.0f} weeks. '
                      f'<a href="sites/">See all sites</a>.')
    late = [p for p in pipeline if p["late"]]
    if late:
        decide.append(f'<b>Move {len(late)} late repair{"s" if len(late) > 1 else ""}.</b> ' + "; ".join(
            f'{p["repair_id"]} at {p["site_id"]}: {p["step"][0].lower() + p["step"][1:]} (with {p["owner"].lower()})' for p in late) + '. <a href="repairs/">See all repairs</a>.')
    by_site = {s: n for s, n in res["site_alerts"].items()}
    active_sites = {a["site_id"] for a in res["active"]}
    grid = ""
    for kind, label in KIND_LABEL.items():
        cells = "".join(
            f'<div class="site{" alarm" if s["site_id"] in active_sites else ""}" data-tip="{s["site_id"]}, {s["region"]}: '
            f'{by_site.get(s["site_id"], 0)} alerts in the last 4 weeks{", one or more still open" if s["site_id"] in active_sites else ""}. '
            f'Hands-on work: {s["hands"].lower()}.">{s["site_id"]}<b>{by_site.get(s["site_id"], 0)}</b></div>'
            for s in net["sites"] if s["kind"] == kind)
        grid += f"<h3>{label}</h3><div class=sites>{cells}</div>"
    rows = "".join(f'<tr><td>{a}</td><td>{b}</td><td>{c}</td><td><span class="tag{" on" if d == "Built" else ""}">{d}</span></td></tr>'
                   for a, b, c, d in FUNCTIONS)
    body = f"""<h1>Running a network through other people’s hands</h1>
<p class="lead">This is the manager’s view of a fictional edge network: {net["counts"]["sites"]} sites, {net["counts"]["devices"]} network devices and
{net["counts"]["servers"]:,} servers. Most sites sit in buildings the operator does not own, so most repairs are done by someone else.</p>
<p class="muted">Position at {as_of:%B} {as_of.day}, {as_of.year}, 00:00 UTC, after {cfg["period"]["weeks"]} simulated weeks.</p>
{tiles([(len(res["events"]["open"]), "open events"), (len(pipeline), "repairs not yet confirmed"),
        (f'{cur["pages_per_week"]:.0f} → {new["pages_per_week"]:.0f}', "pages a week, current alerts and proposed"),
        (f'{res["repairs"]["disputed"]} of {res["repairs"]["check_score"]["reports"]}', "fixed reports that telemetry disputed")])}
<section><h2>Decisions for the manager</h2><ol class="decide">{"".join(f"<li>{d}</li>" for d in decide)}</ol></section>
<section><h2>Alerts by site, last 4 weeks</h2>
<p class="muted">Each box is a site, with its alert count under the proposed alerts. A heavy red border means an alert is still open.</p>{grid}</section>
<section><h2>Which manager needs what</h2>
<p>The same records serve several operations jobs. This table shows what is built and what comes next.</p>
<div class="scroll"><table><tr><th>Responsibility</th><th>What the manager needs to know</th><th>Page</th><th>Status</th></tr>{rows}</table></div></section>"""
    return page("", "Overview", body)


def _alert_table(summary):
    top = max(a["fired"] for a in summary["per_alert"])
    out = ""
    for a in sorted(summary["per_alert"], key=lambda a: -a["fired"]):
        bar = "".join(f'<span class="{c}" style="width:{a[c] / top * 100:.2f}%" data-tip="{escape(a["name"])}: {a[c]} {CLASS_LABEL[c].lower()}"></span>'
                      for c in CLASS_LABEL if a[c])
        out += (f'<tr><td>{escape(a["name"])}</td><td>{"Page" if a["priority"] == "page" else "Queue"}</td><td style="width:34%"><div class="bar">{bar}</div></td>'
                + "".join(f'<td class="n">{a[c]}</td>' for c in CLASS_LABEL) + "</tr>")
    heads = "".join(f'<th class="n">{v}</th>' for v in CLASS_LABEL.values())
    return f'<div class="scroll"><table><tr><th>Alert</th><th>Goes to</th><th>Times fired</th>{heads}</tr>{out}</table></div>'


def alerts_page(cfg, res):
    cur, new, rob = res["current"], res["proposed"], res["robustness"]
    cats = {n: load_catalog(n) for n in ("proposed", "current")}
    kinds = "".join(
        f'<tr><td>{label}</td><td class="n">{cur["kinds"][k]["faults"]}</td><td class="n">{cur["kinds"][k]["found"]}</td>'
        f'<td class="n">{minutes(cur["kinds"][k]["median_minutes"])}</td><td class="n">{new["kinds"][k]["found"]}</td>'
        f'<td class="n">{minutes(new["kinds"][k]["median_minutes"])}</td></tr>' for k, label in KINDS.items())
    changes = "".join(f'<details><summary><b>{escape(a["name"])}</b> <span class="tag">{a["priority"]}</span></summary><p>{escape(a["why"])}</p>'
                      f'<p class="small muted">Fires after {a["fire_after"]} minutes. Clears after {a["clear_after"]} minutes without the problem.'
                      f'{" Quiet during announced work." if a["quiet_in_work"] else ""}</p><pre>{escape(a["sql"])}</pre></details>' for a in cats["proposed"])
    options = "".join(f'<optgroup label="{g.capitalize()} alerts">' + "".join(f'<option value="{g}/{a["id"]}">{escape(a["name"])}</option>' for a in c)
                      + "</optgroup>" for g, c in cats.items())
    data = json.dumps(dict(catalogs=cats, end=cfg["minutes"], start=int(cfg["start"].timestamp() * 1000), kinds=KINDS)).replace("</", "<\\/")
    legend = "".join(f'<span><i class="{c}"></i>{v}</span>' for c, v in CLASS_LABEL.items())
    body = f"""<h1>Which alerts are worth waking someone for?</h1>
<p class="lead">The current alerts page the team {cur["pages_per_week"]} times a week, and {pct(cur["needless_share"])} of those pages are needless.
The proposed set pages {new["pages_per_week"]} times a week and finds more faults.</p>
{tiles([(f'{cur["pages_per_week"]} → {new["pages_per_week"]}', "pages a week"),
        (f'{pct(cur["needless_share"])} → {pct(new["needless_share"])}', "of pages with nothing to fix"),
        (f'{cur["faults_found"]} → {new["faults_found"]}', f'faults found, of {new["faults"]}'),
        (f'{cur["queued_per_week"]} → {new["queued_per_week"]}', "items a week sent to the daytime queue")])}
<section><h2>What each alert did in {cfg["period"]["weeks"]} weeks</h2>
<div class="controls"><button data-panel="p-cur" aria-pressed="true">Current alerts</button><button data-panel="p-new" aria-pressed="false">Proposed alerts</button></div>
<div class="legend">{legend}</div>
<div id="p-cur">{_alert_table(cur)}</div><div id="p-new" hidden>{_alert_table(new)}</div></section>
<section><h2>The price of fewer pages</h2>
<p>Waiting before paging makes most urgent faults a few minutes later to notice. Memory leaks are noticed later too. The table shows the median time from
the start of a fault to its first alert.</p>
<div class="scroll"><table><tr><th>Fault</th><th class="n">Happened</th><th class="n">Found now</th><th class="n">Time to alert now</th><th class="n">Found, proposed</th><th class="n">Time to alert, proposed</th></tr>{kinds}</table></div></section>
<section><h2>Does it hold on data the alerts never saw?</h2>
<p>The limits were chosen on one simulated quarter. On {rob["quarters"]} other quarters, each with new faults and new harmless events, the proposed alerts paged
{rob["proposed"]["pages_per_week"]["median"]} times a week (range {rob["proposed"]["pages_per_week"]["min"]} to {rob["proposed"]["pages_per_week"]["max"]}) and found
{rob["proposed"]["found_share"] * 100:.1f}% of {rob["faults"]:,} faults. The current alerts paged {rob["current"]["pages_per_week"]["median"]} times a week and found {rob["current"]["found_share"] * 100:.1f}%.</p>
<p class="muted">The faults and the harmless events are both simulated, so these figures test the method. A real network would need its own limits, set from its own history.</p></section>
<section id="lab"><h2>Try it: change an alert and score it</h2>
<p>Pick an alert, edit the SQL or the timing, and run it on all {cfg["period"]["weeks"]} weeks. It runs in your browser.</p>
<div class="controls"><label>Start from <select id="lab-alert">{options}</select></label></div>
<label for="lab-sql" class="small muted">SQL: each row is a problem, from minute t0 to minute t1</label>
<textarea id="lab-sql" spellcheck="false"></textarea>
<div class="controls"><label>Fire after <input id="lab-fire" type="number" min="0"> min</label><label>Clear after <input id="lab-clear" type="number" min="0"> min</label>
<label><input id="lab-quiet" type="checkbox"> Quiet during announced work</label><button class="go" id="lab-run">Run</button><span id="lab-status" class="muted" role="status"></span></div>
<div id="lab-out" aria-live="polite"></div>
<details><summary>Tables you can query</summary><pre>{escape(res["schema"])}</pre></details></section>
<section><h2>The proposed alerts and the reason for each change</h2>{changes}</section>"""
    scripts = (f'<script type="application/json" id="lab-data">{data}</script><script src="../vendor/sql-wasm.js"></script>'
               '<script src="../engine.js"></script><script src="../lab.js"></script>')
    return page("alerts", "Alert workbench", body, scripts)


def reliability_page(cfg, res):
    rel, rob = res["reliability"], res["robustness"]["reliability"]
    flagged = [g for g in rel["groups"] if g["flagged"]]
    shown = [g for g in rel["groups"] if g["failures"]]
    top = max(max(g["failures"], g["expected"]) for g in shown)
    rows = ""
    for g in shown:
        tip = f'{g["group"]}: {g["failures"]} failures, {g["expected"]} expected'
        rows += (f'<tr><td>{escape(g["part"].capitalize())}</td><td>{escape(g["group"])}{" <span class=flag>▲ investigate</span>" if g["flagged"] else ""}</td>'
                 f'<td style="width:30%"><div class="pair" data-tip="{escape(tip)}"><span class="found" style="top:0;width:{g["failures"] / top * 100:.1f}%"></span>'
                 f'<span style="top:10px;background:var(--muted);width:{g["expected"] / top * 100:.1f}%"></span></div></td>'
                 f'<td class="n">{g["failures"]}</td><td class="n">{g["expected"]}</td><td class="n">{g["installed"]:,}</td><td class="n">{g["mtbf_years"]}</td></tr>')
    parties = "".join(f'<tr><td>{p["worked_by"]}</td><td class="n">{p["repairs"]}</td><td class="n">{p["repeats"]}</td><td class="n">{pct(p["held"])}</td></tr>'
                      for p in rel["repeats"]["by_party"])
    pairs = "".join(f'<tr><td>{p["first"]} → {p["second"]}</td><td>{p["site_id"]}</td><td>{p["entity"]}</td><td>{p["part"].capitalize()}</td>'
                    f'<td class="n">{p["days"]}</td><td>{p["worked_by"]}</td></tr>' for p in rel["repeats"]["pairs"])
    names = " and ".join(f'{g["part"]} {escape(g["group"])}' for g in flagged)
    body = f"""<h1>Which parts fail too often, and which repairs do not hold?</h1>
<p class="lead">{len(flagged)} part groups fail far more than their peers: {names}. Everything else is within the range chance would produce.</p>
<section><h2>Failures against what the rest of the fleet predicts</h2>
<p>A large group always has many failures, so raw counts mislead. Each group is compared with the rate of its peers. It is marked only when a count that high would be very unlikely by chance.</p>
<div class="legend"><span><i class="found"></i>Failures</span><span><i style="background:var(--muted)"></i>Expected at the peers’ rate</span></div>
<div class="scroll"><table><tr><th>Part</th><th>Model or lot</th><th></th><th class="n">Failures</th><th class="n">Expected</th><th class="n">Installed</th><th class="n">Years between failures</th></tr>{rows}</table></div>
<p class="small muted">Years between failures is for one unit: installed units × time ÷ failures. A repeat of the same repair counts once. GPUs have no peer group here and are left out.</p></section>
<section><h2>Did the check find the right parts?</h2>
<p>Two weak groups were planted in the data. On {res["robustness"]["quarters"]} other simulated quarters the check found the weak optic lot {rob["optic_found"]} times and the weak
server memory {rob["memory_found"]} times. It marked {rob["false_flags"]} groups that were not planted.</p></section>
<section><h2>Repairs that failed again within 30 days</h2>
<div class="scroll"><table><tr><th>Work done by</th><th class="n">Repairs closed</th><th class="n">Failed again</th><th class="n">Held</th></tr>{parties}</table></div>
<p class="small muted">The simulation gives all three groups the same chance of a repeat, so the gaps between them here are luck. With this few repairs, a gap this size is a reason to look and not a verdict.</p>
<details><summary>The {len(rel["repeats"]["pairs"])} repeat repairs</summary><div class="scroll"><table><tr><th>Repairs</th><th>Site</th><th>Equipment</th><th>Part</th><th class="n">Days later</th><th>First repair by</th></tr>{pairs}</table></div></details></section>"""
    return page("reliability", "Fleet reliability", body)
