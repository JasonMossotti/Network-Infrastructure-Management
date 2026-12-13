"""The team pages: skills, cover, training and onboarding; shift handoff and weekly review."""
from __future__ import annotations

from datetime import date
from html import escape

from .events import load_runbooks
from .pages import page, tiles
from .pages_ops import stamp, table

LEVEL = {"learning": "Learning", "supported": "With help", "alone": "Alone", "teach": "Can teach"}


def day(iso):
    d = date.fromisoformat(iso)
    return f"{d:%a} {d.day} {d:%b}"


def shift_name(c):
    return f'{day(c["date"])}, {"night" if c["night"] else "day"}'


def people(names):
    return ", ".join(names)


def team_page(cfg, res):
    t, rob, books = res["team"], res["robustness"]["team"], load_runbooks()
    skills, gaps = t["skills"], [c for c in t["ahead"] if c["gaps"]]
    missing = sum(len(c["gaps"]) for c in t["ahead"])
    uncovered, first = sum(t["uncovered"].values()), t["training"]["steps"][0]
    cells = "".join(
        f'<div class="site{" alarm" if c["gaps"] else ""}" data-tip="{shift_name(c)}, crew {c["crew"]}: {people(c["on"])}. '
        f'{"No one for: " + people(skills[s].lower() for s in c["gaps"]) if c["gaps"] else "Every skill is covered"}.">'
        f'{day(c["date"])[4:]} {"night" if c["night"] else "day"}<b>{"Gap" if c["gaps"] else "OK"}</b></div>' for c in t["ahead"])
    cover = table(["Shift", "Crew", "On shift", "No one for", "Possible cover"], [
        (shift_name(c), c["crew"], people(c["on"]), people(skills[s] for s in c["gaps"]),
         "; ".join(f"{skills[s]}: {who}" if who else f'<span class="flag">▲ {skills[s]}: name an on-call contact</span>' for s, who in c["cover"].items())) for c in gaps])
    plan = table(["Order", "Engineer", "Skill", "Level now", "Who can teach it", "#Gaps closed", "#Gaps left"], [
        (n, x["name"], skills[x["skill"]], LEVEL[x["level"]], people(x["teachers"]), x["closes"], x["left"]) for n, x in enumerate(t["training"]["steps"], 1)])
    matrix = table(["Engineer", "Crew", *skills.values()], [
        (n, m["crew"], *(f'<span class="tag{" on" if m[s] in ("alone", "teach") else ""}">{LEVEL[m[s]]}</span>'
                         + (' <span class="small muted">practice due</span>' if s in t["practice"][n] else "") for s in skills)) for n, m in t["matrix"].items()])
    flagged = [r for r in t["runbooks"] if r["flagged"]]
    runbooks = table(["Runbook", "#Times used", "#Fell short", ""], [
        (escape(books[r["kind"]]["name"]), r["used"], r["fell_short"], '<span class="flag">▲ revise</span>' if r["flagged"] else "") for r in t["runbooks"]])
    hires = "".join(f'<h3>{h["name"]}, crew {h["crew"]}, day {h["day"]} of 90</h3>' + table(["Step", "Due", "Status"], [
        (escape(s["step"]), day(s["due"]), f'Done {day(s["done"])}' if s["done"] else '<span class="flag">▲ Late</span>' if s["late"] else "To do") for s in h["steps"]])
        for h in t["onboarding"])
    crews = table(["Crew", "#Shifts", "#Nights", "#Events per shift", "#Pages at night", "#Events with no skilled engineer"], [
        (c["crew"], c["shifts"], c["nights"], c["per_shift"], c["night_pages"], c["no_skill"]) for c in t["crews"]])
    body = f"""<h1>Does every shift have the skills it needs?</h1>
<p class="lead">In the next four weeks, {len(gaps)} of {len(t["ahead"])} shifts have no one who can work alone in at least one skill. Training {first["name"]} in {skills[first["skill"]].lower()} would close {first["closes"]} of the {missing} gaps.</p>
{tiles([(f'{len(gaps)} of {len(t["ahead"])}', "shifts ahead with a skill gap"), (f'{uncovered} of {t["events"]}', f'events in {cfg["period"]["weeks"]} weeks met a shift without the skill'),
        (len(t["training"]["steps"]), f'training goals would leave {t["training"]["steps"][-1]["left"]} gaps'), (len(flagged), "runbook to revise" if len(flagged) == 1 else "runbooks to revise")])}
<section><h2>The next four weeks</h2><p class="muted">Two 12-hour shifts a day, by date in team time. A red border marks a shift with a gap.</p><div class="sites">{cells}</div></section>
<section><h2>What to train first</h2>
<p>Each line is the one goal that closes the most remaining gaps. Where two goals are equal, it picks the engineer who is closer to ready.</p>{plan}</section>
<section><h2>Cover until then</h2>
<p>Possible cover is off duty, has the skill, is not on leave, rests a full shift before and after, and works no more than five shifts in any seven days. Where no one fits, the shift needs an on-call contact.</p>
<details><summary>All {len(gaps)} shifts with a gap</summary>{cover}</details></section>
<section><h2>Skills</h2>
<p class="muted">Levels are agreed between each engineer and the manager. They plan cover and training. They are not a ranking, so the list is alphabetical and shows no counts of anyone’s work. “Practice due” means that the skill has not been used for 45 days, so a drill is worth booking.</p>{matrix}</section>
<section><h2>Runbooks that need work</h2>
<p>Engineers record whether the runbook was enough. A runbook is marked when it falls short far more often than the others do.</p>{runbooks}
<p class="small muted">One weak runbook was planted. On {res["robustness"]["quarters"]} other simulated quarters the check found it {rob["runbook_found"]} times and marked {rob["runbook_false"]} others.</p></section>
<section><h2>New engineers</h2>{hires}</section>
<section><h2>Load by crew</h2>{crews}</section>"""
    return page("team", "Team development", body)


def handoff_page(cfg, res):
    t, w, books = res["team"], res["weekly"], load_runbooks()
    sites = {s["site_id"]: s for s in res["network"]["sites"]}
    end, nxt = cfg["minutes"], t["ahead"][0]
    starts = end + 60
    due = sorted((p for p in res["repairs"]["pipeline"] if p["window_start"] is not None and p["window_start"] < starts + 720), key=lambda p: p["window_start"])
    ours = [e for e in res["events"]["open"] if e["owner"] == "Our team" or e["late"] or not e["repair_id"]]
    visits = table(["Arrival window (UTC)", "Site time", "Site", "Repair", "Part", "With"], [
        (f'{stamp(cfg, p["window_start"])} to {stamp(cfg, p["window_start"] + 120)[-5:]}', stamp(cfg, p["window_start"], sites[p["site_id"]]["utc_offset"]),
         p["site_id"], p["repair_id"], p["part"].capitalize(), p["worked_by"]) for p in due]) if due else "<p>No visits are due.</p>"
    actions = table(["Event", "Site", "Likely cause", "Next step", "With"], [
        (e["event_id"], e["site_id"], escape(books[e["kind"]]["name"]), ('<span class="flag">▲ Late:</span> ' if e["late"] else "") + escape(e["step"]), e["owner"]) for e in ours])
    warn = "".join(f'<li class="flag">▲ No one on this shift can work alone in {t["skills"][s].lower()}. '
                   + (f"{who} could cover." if who else "No one is free within the rest and hours limits, so name an on-call contact.") + "</li>" for s, who in nxt["cover"].items())
    numbers = table(["Measure", "#This week", "#Range, 12 weeks before", "13 weeks", ""], [
        (r["name"], r["now"], f'{r["low"]} to {r["high"]}', '<div class="weeks">' + "".join(
            f'<span data-tip="{r["name"]}, {"this week" if i == 12 else f"{12 - i} weeks ago"}: {n}" style="height:{max(3, n / max(max(r["weeks"]), 1) * 100):.0f}%"></span>' for i, n in enumerate(r["weeks"])) + "</div>",
         f'<span class="flag">▲ {r["unusual"]} than usual</span>' if r["unusual"] else "") for r in w["rows"]])
    raise_ = [f'<b>{who}:</b> {n} visit{"s" if n > 1 else ""} arrived after the booked window.' for who, n in w["late"].items()]
    by_party = {}
    for d in w["disputed"]:
        by_party.setdefault(d["worked_by"], []).append(f'{d["repair_id"]} at {d["site_id"]}')
    raise_ += [f'<b>{who}:</b> telemetry disputed the fixed report for {people(x)}.' for who, x in by_party.items()]
    raise_ += [f'<b>{who}:</b> {n} event{"s" if n > 1 else ""} on their side this week. Ask for the cause of each.' for who, n in w["outside"].items()]
    vendors = [f'<b>{v["vendor"]}:</b> we have not sent back {len(v["overdue"])} part{"s" if len(v["overdue"]) > 1 else ""} within 30 days ({people(v["overdue"])}).' for v in res["repairs"]["returns"] if v["overdue"]]
    vendors += [f'<b>{g["part"].capitalize()} {g["group"]}:</b> {g["failures"]} failures, where its peers predict {g["expected"]}. Ask for an analysis.' for g in res["reliability"]["groups"] if g["flagged"]]
    unusual = [r for r in w["rows"] if r["unusual"]]
    gaps, first = sum(bool(c["gaps"]) for c in t["ahead"]), t["training"]["steps"][0]
    up = [f'{r["name"]}: {r["now"]} this week, {r["unusual"]} than in any of the 12 weeks before.' for r in unusual] or ["Every measure is inside its usual range."]
    up.append(f'{gaps} of the next {len(t["ahead"])} shifts have a skill gap. The first fix is to train {first["name"]} in {t["skills"][first["skill"]].lower()}.')
    up += [f'The “{books[r["kind"]]["name"]}” runbook fell short {r["fell_short"]} of {r["used"]} times and needs a rewrite.' for r in t["runbooks"] if r["flagged"]]

    def items(x):
        return "<ul class=decide>" + "".join(f"<li>{i}</li>" for i in x) + "</ul>"
    body = f"""<h1>What does the next shift need, and what does this week tell us?</h1>
<p class="lead">The handoff is for the crew that starts in an hour. The weekly review is for the manager’s meetings with partners, vendors and leadership.</p>
<section><h2>Shift handoff</h2>
<p><b>{shift_name(nxt)}, crew {nxt["crew"]}:</b> {people(nxt["on"])}. Taking over from crew {t["now"]["crew"]}: {people(t["now"]["on"])}.</p>
{f"<ul class=decide>{warn}</ul>" if warn else ""}
<h3>Needs action from us</h3>{actions}
<h3>Visits due on this shift</h3>{visits}
<p class="muted small">{len(res["events"]["open"]) - len(ours)} other events are open and waiting for a booked visit. See the <a href="../events/">event desk</a>.</p></section>
<section><h2>This week in numbers</h2>
<p class="muted">A measure is marked only when it falls outside everything seen in the 12 weeks before.</p>{numbers}</section>
<section><h2>Raise with partners</h2>{items(raise_) if raise_ else "<p>Nothing to raise.</p>"}</section>
<section><h2>Raise with vendors</h2>{items(vendors) if vendors else "<p>Nothing to raise.</p>"}</section>
<section><h2>For leadership</h2>{items(up)}</section>"""
    return page("review", "Handoff and review", body)
