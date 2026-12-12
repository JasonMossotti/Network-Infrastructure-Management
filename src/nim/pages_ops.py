"""The operations pages: event desk, repair pipeline, field operations."""
from __future__ import annotations

import re
from datetime import timedelta
from html import escape

from .events import load_runbooks
from .pages import minutes, page, pct, tiles


def stamp(cfg, m, offset=0):
    t = cfg["start"] + timedelta(minutes=m + offset * 60)
    return f"{t.day} {t:%b}, {t:%H:%M}"


SITE_OR_UNIT = re.compile(r"[A-Z]{2}-[A-Z]\d\d(-\w+)?")


def table(heads, body):
    """heads: a leading '#' marks a number column."""
    num = [h.startswith("#") for h in heads]
    top = "".join(f'<th{" class=n" if n else ""}>{h.lstrip("#")}</th>' for h, n in zip(heads, num))
    lines = "".join("<tr>" + "".join(f'<td{" class=n" if n else " class=id" if SITE_OR_UNIT.fullmatch(str(c)) else ""}>{c}</td>' for c, n in zip(r, num)) + "</tr>" for r in body)
    return f'<div class="scroll"><table><tr>{top}</tr>{lines}</table></div>'


def events_page(cfg, res):
    s, rob, books = res["events"]["score"], res["robustness"]["events"], load_runbooks()
    quarters = res["robustness"]["quarters"]
    opened = table(["Event", "Site", "Equipment", "Likely cause", "#Alerts", "#Open for", "Next step", "With"], [
        (e["event_id"], e["site_id"], e["key"], escape(books[e["kind"]]["name"]), e["alerts"], minutes(e["age"]),
         ('<span class="flag">▲ Late:</span> ' if e["late"] else "") + escape(e["step"]) + (f' <span class="muted">({e["repair_id"]})</span>' if e["repair_id"] else ""),
         escape(e["owner"])) for e in res["events"]["open"]])
    story = res["events"]["story"]
    steps = "".join(f'<li><span class="muted small">{stamp(cfg, x["at"])} UTC</span><b>{escape(x["what"])}</b>{escape(x["detail"])}</li>' for x in story["steps"])
    kinds = table(["Likely cause", "#Events", "#Cause was right", "#Nothing wrong"], [
        (escape(books[k]["name"]), v["events"], v["right"], v["nothing_wrong"]) for k, v in sorted(s["by_kind"].items(), key=lambda x: -x[1]["events"])])
    runbooks = "".join(f'<details><summary><b>{escape(b["name"])}</b></summary><ol>{"".join(f"<li>{escape(x)}</li>" for x in b["steps"])}</ol>'
                       f'<p><b>Close when:</b> {escape(b["verify"])}</p></details>' for b in books.values())
    body = f"""<h1>One fault, one event, one owner</h1>
<p class="lead">One fault can raise many alerts. The event desk turned {s["alerts"]} alerts into {s["events"]} events in {cfg["period"]["weeks"]} weeks, each with a likely cause, an owner and a runbook.</p>
{tiles([(len(res["events"]["open"]), "events open now"), (sum(e["late"] for e in res["events"]["open"]), "open events with a late next step"),
        (f'{s["faults_in_one_event"]} of {s["faults_alerted"]}', "faults kept in a single event"), (s["mixed"], "events that mixed two faults")])}
<section><h2>Open events</h2><p class="muted">Late steps first, then the oldest. An event with a repair shows the repair’s next step. Otherwise it shows the first step of its runbook.</p>{opened}</section>
<section><h2>One fault from first alert to vendor credit</h2>
<p>{escape(books[story["kind"]]["name"])} at {story["site_id"]}. The first report of a fix was wrong, and the telemetry check caught it.</p><ol class="timeline">{steps}</ol></section>
<section><h2>Was the likely cause right?</h2>
<p>For events with a real fault behind them, the likely cause was right {s["right_cause"]} of {s["real"]} times. On {quarters} other simulated quarters it was right for {rob["right_cause"]:.1%} of events,
{rob["one_event"]:.1%} of faults stayed in one event, and {rob["mixed"]} of {rob["events"]:,} events mixed two faults.</p>
<p class="muted">Simulated faults follow clean patterns, so these scores are higher than a real network would give. They show that the rules do what they say.</p>{kinds}</section>
<section><h2>Runbooks</h2><p>Each kind of event has steps for the engineer on shift and the evidence needed to close it.</p>{runbooks}</section>"""
    return page("events", "Event desk", body)


def repairs_page(cfg, res):
    r, sites = res["repairs"], {s["site_id"]: s for s in res["network"]["sites"]}
    c, rob = r["check_score"], res["robustness"]["repairs"]

    def when(p):
        if p["window_start"] is None:
            return ""
        return f' <span class="muted">({stamp(cfg, p["window_start"], sites[p["site_id"]]["utc_offset"])} site time)</span>'
    open_ = table(["Repair", "Site", "Equipment", "Part", "#Open for", "Stage", "Next step", "With"], [
        (p["repair_id"], p["site_id"], p["entity"], p["part"].capitalize(), minutes(p["age"]),
         ('<span class="flag">▲ Late:</span> ' if p["late"] else "") + escape(p["stage"]) + when(p), escape(p["step"]), escape(p["owner"]))
        for p in sorted(r["pipeline"], key=lambda p: (not p["late"], -p["age"]))])
    stages = table(["Work done by", "#Repairs", "#To accept", "#Then to first visit", "#Then to a confirmed fix"], [
        (x["worked_by"], x["repairs"], minutes(x["accept"]), minutes(x["arrive"]), minutes(x["finish"])) for x in r["stages"]])
    back = table(["Vendor", "#Returns", "#Credited", "#With the vendor", "#Not sent yet", "#Late to send", "#Median days to credit"], [
        (x["vendor"], x["returns"], x["credited"], x["with_vendor"], x["not_sent"], len(x["overdue"]), x["median_days"]) for x in r["returns"]])
    late_returns = [t for x in r["returns"] for t in x["overdue"]]
    body = f"""<h1>Where is every repair, and did the fix hold?</h1>
<p class="lead">A repair closes only after telemetry shows 24 healthy hours. In {cfg["period"]["weeks"]} weeks, {c["reports"]} visits were reported as fixed, and telemetry disagreed with {r["disputed"]} of them.</p>
{tiles([(len(r["pipeline"]), "repairs not yet confirmed"), (sum(p["late"] for p in r["pipeline"]), "with a late next step"),
        (f'{r["disputed"]} of {c["reports"]}', "fixed reports that telemetry disputed"), (len(late_returns), "parts not sent back within 30 days")])}
<section><h2>Repairs in progress</h2>{open_}</section>
<section><h2>How the check works</h2>
<p>After each “fixed” report, the check waits 30 minutes and then watches the same equipment for 24 hours. If the fault is still there for 15 minutes or more, the repair goes back with the evidence.</p>
<p>The answer key shows {c["wrong_reports"]} wrong reports. The check caught {c["caught"]} and disputed {c["wrongly_disputed"]} good ones. On {res["robustness"]["quarters"]} other simulated quarters it caught {rob["caught"]:,} of {rob["wrong_reports"]:,}
and disputed {rob["wrongly_disputed"]} good ones out of {rob["reports"] - rob["wrong_reports"]:,}.</p>
<p class="muted">A disputed report means that the records do not agree. It does not mean that someone was dishonest. Simulated faults stay visible until they are fixed, so a real network would be harder to check.</p></section>
<section><h2>Where the time goes</h2><p class="muted">Median time in each stage, for confirmed repairs.</p>{stages}</section>
<section><h2>Parts going back to vendors</h2>{back}
<p class="small muted">A part is late when it has not been sent within 30 days of the request. Late now: {", ".join(late_returns) or "none"}.</p></section>"""
    return page("repairs", "Repair pipeline", body)


def field_page(cfg, res):
    f, sites = res["field"], {s["site_id"]: s for s in res["network"]["sites"]}
    rob = res["robustness"]["field"]
    quality = table(["Work done by", "#Visits", "#Arrived late", "#On time", "#Repairs", "#Fixed on the first visit", "#Reports disputed"], [
        (q["worked_by"] + (' <span class="flag">▲ raise</span>' if q["late_flag"] else ""), q["visits"], q["late"], pct(q["on_time"]), q["repairs"],
         pct(q["first_time"]), f'{q["disputed"]} of {q["reports"]}') for q in f["quality"]])
    due = [p for p in res["repairs"]["pipeline"] if p["window_start"] is not None]
    regions = ""
    for region in dict.fromkeys(s["region"] for s in sites.values()):
        mine = sorted((p for p in due if sites[p["site_id"]]["region"] == region), key=lambda p: p["window_start"])
        regions += f"<h3>{region}</h3>" + (table(["Arrival window (site time)", "Site", "Repair", "Part", "Work is with"], [
            (f'{stamp(cfg, p["window_start"], sites[p["site_id"]]["utc_offset"])} to {stamp(cfg, p["window_start"] + 120, sites[p["site_id"]]["utc_offset"]).split(", ")[1]}',
             p["site_id"], p["repair_id"], p["part"].capitalize(), p["worked_by"]) for p in mine]) if mine else '<p class="muted">No visits booked.</p>')
    top = max(max(d["recent"]) for d in f["demand"])
    plan = table(["Region", "Visits a week, last 8 weeks", "#Expected, next 4 weeks", "#Likely range"], [
        (d["region"], '<div class="weeks">' + "".join(f'<span data-tip="{d["region"]}, {8 - i} weeks ago: {n} visits" style="height:{max(2, n / top * 100):.0f}%"></span>'
                                                       for i, n in enumerate(d["recent"])) + f'</div><span class="small muted">{", ".join(map(str, d["recent"]))}</span>',
         f'{d["expected"]:.0f}', f'{d["low"]} to {d["high"]}') for d in f["demand"]])
    flagged = [q for q in f["quality"] if q["late_flag"]]
    lead = (f'{flagged[0]["worked_by"]}s arrived on time for {pct(flagged[0]["on_time"])} of visits. The gap to the other groups is unlikely to be chance.'
            if flagged else "No group arrives late more often than chance would explain.")
    body = f"""<h1>Are visits on time, and is the work right the first time?</h1>
<p class="lead">{lead}</p>
{tiles([(sum(q["visits"] for q in f["quality"]), f'visits in {cfg["period"]["weeks"]} weeks'), (len(due), "visits booked"),
        (pct(1 - sum(q["late"] for q in f["quality"]) / sum(q["visits"] for q in f["quality"])), "of visits arrived on time"),
        (f'{sum(d["expected"] for d in f["demand"]):.0f}', "visits expected in the next 4 weeks")])}
<section><h2>Quality by who does the work</h2>{quality}
<p class="small muted">On time means arrival inside the two-hour window. Fixed on the first visit means that telemetry confirmed the first visit’s work. These are groups of companies and never individuals.</p></section>
<section><h2>Visits booked, by region</h2>{regions}</section>
<section><h2>Visits to plan for</h2>
<p>The forecast carries the last 8 weeks forward. The range should hold the real number about 8 times in 10.</p>{plan}
<p class="muted">Tested on the last four weeks of {res["robustness"]["quarters"]} other simulated quarters, the range held the real number {rob["inside"]} of {rob["forecasts"]} times ({pct(rob["inside"] / rob["forecasts"])}).
Faults in the simulation have no season or trend, which makes them easier to forecast than real ones.</p></section>"""
    return page("field", "Field operations", body)
