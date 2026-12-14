"""The planning pages: change gate, and capacity with site readiness."""
from __future__ import annotations

from datetime import date, timedelta
from html import escape

from .capacity import LIMITS, PLAN_WEEKS, SPARES_DAYS
from .changes import ISSUE, load_rules
from .pages import page, pct, tiles
from .pages_ops import stamp, table

MARK = {"Stop": '<span class="flag">■ Stop</span>', "Fix first": '<span class="warn">▲ Fix first</span>', "Approve": '<span class="good">✓ Approve</span>'}


def changes_page(cfg, res):
    g, rules, rob = res["changes"], load_rules(), res["robustness"]["changes"]
    sites, rows = {s["site_id"]: s for s in res["network"]["sites"]}, g["changes"]
    count = {v: sum(c["verdict"] == v for c in rows) for v in MARK}

    def local(c, t):
        return stamp(cfg, t, sites[c["site_id"]]["utc_offset"])

    def better(c):
        if not c["needs_window"]:
            return ""
        if c["safe"] is None:
            return "None until the open fault is fixed" if any("open fault" in i["reason"] for i in c["issues"]) else "None in the next three weeks"
        return "As planned, once the other change moves" if c["safe"] == c["t0"] else local(c, c["safe"])

    def what(c):
        return f'{escape(c["kind"])}<br><span class="small muted">{", ".join(c["targets"])}{"; traffic moved away first" if c["drained"] else ""}</span>'
    problems = [c for c in rows if c["verdict"] != "Approve"]
    bad = table(["Change", "Site", "Work", "Planned (site time)", "Verdict", "Why", "Earliest safe start"], [
        (c["change_id"], c["site_id"], what(c), local(c, c["t0"]), MARK[c["verdict"]], '<div class="why">' + "<br>".join(escape(i["reason"]) for i in c["issues"]) + "</div>", better(c)) for c in problems])
    good = table(["Change", "Site", "Work", "Planned (site time)", "Verdict"], [
        (c["change_id"], c["site_id"], what(c), local(c, c["t0"]), MARK["Approve"]) for c in rows if c["verdict"] == "Approve"])
    defects = table(["Defect", "Models", "Version", "What happens"], [(d["id"], ", ".join(d["models"]), d["version"], escape(d["summary"])) for d in rules["defect"]])
    first, last = rules["quiet_hours"]
    checks = [
        ("Last path", "Takes the listed equipment out of the network map. Stops the change if a site, or the backbone, would be cut off."),
        ("Combined effect", "Repeats that test with every overlapping change out too, and with every link that has an open fault."),
        ("Known defects and weak parts", "Compares software versions with the defect list, and parts with the groups marked on the Reliability page."),
        ("Timing", f'Quiet hours ({first}:00 to 0{last}:00 site time), {rules["notice_days"]} days of notice to host networks, the year-end freeze, and {rules["settle_hours"]} hours between changes at a site.'),
        ("People", "Someone on that shift can do this kind of work alone, from the same roster as the Team page."),
        ("Way back", "The request has a tested way to undo the change."),
        ("Room", "If traffic is moved away first, the rest of the region can carry it.")]
    body = f"""<h1>Is this change safe to make?</h1>
<p class="lead">{len(rows)} changes are planned for the next three weeks. {count["Stop"]} must not go ahead as written, and {count["Fix first"]} need a fix first.</p>
{tiles([(count["Stop"], "stop: could cut off a site, or has a known defect"), (count["Fix first"], "fix first: breaks a planning rule"), (count["Approve"], "approve: passes every check"),
        (sum(c["safe"] not in (None, c["t0"]) for c in rows), "have a safer start time to offer")])}
<section><h2>Changes with a problem</h2>{bad}
<p class="small muted">A safe start is offered when a different time would solve the timing problem. Other problems, such as a known defect, must still be fixed.</p></section>
<section><h2>Changes to approve</h2>{good}</section>
<section><h2>What the gate checks</h2>{table(["Check", "How it works"], checks)}</section>
<section><h2>Known defects</h2>{defects}</section>
<section><h2>Does it find the planted problems?</h2>
<p>{g["score"]["planted"]} problems were planted in these requests, and the gate found {g["score"]["found"]}. On {res["robustness"]["quarters"]} other simulated quarters it found {rob["found"]} of {rob["planted"]}.</p>
<p class="muted">The gate can only judge what is written down. A wrong network map or a request that leaves out a device would pass, so a person still approves each change.</p></section>"""
    return page("changes", "Change gate", body)


def sites_page(cfg, res):
    k, rob = res["capacity"], res["robustness"]["capacity"]
    today = date.fromisoformat(k["today"])
    flagged = [r for r in k["forecast"] if r["flagged"]]
    name = {"traffic": "Traffic", "power": "Power"}

    def bar(r):
        limit = LIMITS[r["resource"]][2]
        return (f'<div class="gauge" data-tip="{r["site_id"]} {r["resource"]}: {pct(r["use"])} used, limit {pct(limit)}">'
                f'<span style="width:{min(100, r["use"] * 100):.0f}%"></span><i style="left:{limit * 100:.0f}%"></i></div>')
    soon = table(["Site", "What runs out", "Use now, and the limit", "#Use", "#Growth a week", "#Weeks left", "Reaches the limit"], [
        (r["site_id"], name[r["resource"]], bar(r), pct(r["use"]), f'{r["weekly"] * 100:.1f} points', f'{r["weeks_left"]:.0f}',
         f'{today + timedelta(weeks=r["weeks_left"]):%b %Y}') for r in flagged])
    region = table(["Region", "#Traffic at peak (Gbps)", "Busiest site", "#Must move (Gbps)", "#Room elsewhere (Gbps)", ""], [
        (r["region"], f'{r["peak"]:,}', r["busiest"], r["must_move"], f'{r["free"]:,}', '<span class="good">✓ Enough</span>' if r["ok"] else '<span class="flag">▲ Not enough</span>') for r in k["regions"]])
    short = [s for s in k["spares"] if s["order"]]
    spares = table(["Region", "Part", "#Failures expected", "#Stock needed", "#In stock", "#Order"], [
        (s["region"], s["part"].capitalize(), s["expected"], s["need"], s["stock"], s["order"]) for s in short])
    state = {"done": "Done", "to do": "To do", "late": '<span class="flag">▲ Late</span>', "disputed": '<span class="flag">▲ Records disagree</span>'}
    plans = ""
    for p in k["plans"]:
        plans += (f'<h3>{p["site_id"]}, {p["change"].lower()} on {date.fromisoformat(p["target"]):%d %b %Y} '
                  f'<span class="{"flag" if p["verdict"] == "At risk" else "good"}">{"▲" if p["verdict"] == "At risk" else "✓"} {p["verdict"]}</span></h3>'
                  + table(["Step", "With", "Due", "Status"], [(escape(s["step"]), s["owner"], f'{date.fromisoformat(s["due"]):%d %b}', state[s["state"]] + (f'<br><span class="small">{escape(s["note"])}</span>' if s["note"] else "")) for s in p["steps"]]))
    places = len({r["site_id"] for r in flagged})
    risk = [p for p in k["plans"] if p["verdict"] == "At risk"]
    body = f"""<h1>What runs out first, and which sites are ready?</h1>
<p class="lead">{places} sites will reach a traffic or power limit within {PLAN_WEEKS} weeks, which is about how long it takes to add more. {flagged[0]["site_id"]} is first, in about {flagged[0]["weeks_left"]:.0f} weeks.</p>
{tiles([(places, f"sites reach a limit within {PLAN_WEEKS} weeks"), (sum(r["ok"] for r in k["regions"]), f'of {len(k["regions"])} regions can lose their busiest site'),
        (len(short), "spare parts below the stock needed"), (f'{len(risk)} of {len(k["plans"])}', "site openings and closings at risk")])}
<section><h2>Sites that need more capacity</h2>
<p class="muted">The line is each site’s last 13 weekly peaks carried forward. The mark on the bar is the planning limit: {pct(LIMITS["traffic"][2])} of link capacity, or {pct(LIMITS["power"][2])} of contracted power.</p>{soon}
<p class="small muted">On {res["robustness"]["quarters"]} other simulated quarters, the forecast found {rob["found"]} of {rob["real"]} limits that were really within {PLAN_WEEKS} weeks and raised {rob["false"]} false ones. Simulated growth is steady. Real traffic has seasons and sudden events, so treat the date as a prompt to plan.</p></section>
<section><h2>If a region loses its busiest site</h2>{region}<p class="small muted">Counts partner-hosted and metro sites, which share the traffic of nearby users.</p></section>
<section><h2>Spare parts to order</h2>
<p>The stock needed covers {SPARES_DAYS} days of failures, 19 times in 20, at the rate each region has seen.</p>{spares if short else "<p>Every store has enough.</p>"}</section>
<section><h2>Sites opening and closing</h2>
<p>A step counts only when the record and the measurement agree, where there is a measurement.</p>{plans}</section>"""
    return page("sites", "Capacity and site readiness", body)
