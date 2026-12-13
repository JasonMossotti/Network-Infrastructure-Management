"""The team: who is on shift, which skills each shift lacks, and what cover and training would close the gaps.

Results about people are limited to what planning needs: skill level, and whether a skill needs practice.
Nothing here counts or compares the work of individuals.
"""
from __future__ import annotations

import random
import tomllib
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from .model import ROOT
from .repairs import binomial_tail

SHIFT, DAY = 720, 1440
COVERS = ("alone", "teach")
AHEAD_DAYS = 28
PRACTICE_DAYS = 45
MAX_SHIFTS_IN_7_DAYS = 5
WEAK_RUNBOOK, WEAK_RATE, USUAL_RATE = "external-link", 0.45, 0.08       # planted


def load_team(cfg):
    with open(ROOT / "config" / "team.toml", "rb") as f:
        team = tomllib.load(f)
    team["people"] = {e["name"]: e for e in team["engineer"]}
    first = datetime.combine(team["rotation_start"], datetime.min.time(), timezone.utc) + timedelta(hours=7 - team["team_time"])
    team["first_shift"] = int((first - cfg["start"]).total_seconds() // 60)      # start of shift 0, in period minutes
    return team


class Roster:
    """Shifts are numbered from the start of the rotation. Even numbers are day shifts, odd are nights."""

    def __init__(self, team):
        self.team, self.away = team, defaultdict(set)
        for x in team["leave"]:
            d = x["first"]
            while d <= x["last"]:
                self.away[x["name"]].add(d)
                d += timedelta(days=1)

    def shift_at(self, t):
        return (t - self.team["first_shift"]) // SHIFT

    def start(self, i):
        return self.team["first_shift"] + i * SHIFT

    def date(self, i):
        return self.team["rotation_start"] + timedelta(days=i // 2)

    def crew(self, i):
        day, night = i // 2, i % 2
        block, pos = divmod(day, 14)
        first_pair = self.team["pattern"][pos] == 1
        # A and B share the days on; C and D work the other days. Each pair swaps days and nights every two weeks.
        pair = "AB" if first_pair else "CD"
        return pair[(night + block) % 2]

    def on(self, i):
        c, d = self.crew(i), self.date(i)
        return [n for n, e in self.team["people"].items() if e["crew"] == c and d not in self.away[n]]


def holders(team, names, skill):
    return [n for n in names if team["people"][n]["skills"][skill] in COVERS]


def coverage(team, roster, first, last):
    """For each shift: who is on, and the skills held by nobody (gap) or by one person (thin)."""
    out = []
    for i in range(first, last):
        on = roster.on(i)
        count = {s: len(holders(team, on, s)) for s in team["skills"]}
        out.append(dict(shift=i, crew=roster.crew(i), on=on, gaps=[s for s, n in count.items() if n == 0],
                        thin=[s for s, n in count.items() if n == 1]))
    return out


def plan_cover(team, roster, shifts):
    """For each gap, someone with the skill who could take an extra shift within the rest and hours limits.
    Extra shifts already suggested count towards the limits. Of those who fit, take whoever closes the most gaps
    on that shift, then whoever has the fewest shifts around it, so extra work is spread."""
    extra = defaultdict(set)
    for c in shifts:
        i, c["cover"] = c["shift"], {}
        for skill in c["gaps"]:
            options = []
            for n in holders(team, team["people"], skill):
                if i in extra[n]:
                    options.append((-9, 0, n))
                    continue
                near = {j for j in range(i - 13, i + 14) if n in roster.on(j)} | {j for j in extra[n] if abs(j - i) < 14}
                if roster.date(i) in roster.away[n] or near & {i - 1, i, i + 1}:
                    continue
                if max(sum(a <= j < a + 14 for j in near | {i}) for a in range(i - 13, i + 1)) <= MAX_SHIFTS_IN_7_DAYS:
                    options.append((-sum(n in holders(team, [n], g) for g in c["gaps"]), len(near) + 2 * len(extra[n]), n))
            who = min(options)[2] if options else None
            if who:
                extra[who].add(i)
            c["cover"][skill] = who
    return extra


def training_plan(team, roster, first, last, most=5):
    """Pick the person and skill that close the most gaps, then repeat. Prefers people who are closest to ready."""
    levels = {n: dict(e["skills"]) for n, e in team["people"].items()}
    gaps = [(i, s) for i in range(first, last) for s in team["skills"] if not holders(team, roster.on(i), s)]
    plan, total = [], len(gaps)
    while gaps and len(plan) < most:
        options = []
        for n, own in levels.items():
            for s, level in own.items():
                if level not in COVERS:
                    options.append((-sum(g == s and n in roster.on(i) for i, g in gaps), level != "supported", n, s))
        closes, _, n, s = min(options)
        if not closes:
            break
        gaps = [(i, g) for i, g in gaps if not (g == s and n in roster.on(i))]
        plan.append(dict(name=n, skill=s, level=levels[n][s], closes=-closes, left=len(gaps),
                         teachers=sorted(p for p, e in team["people"].items() if e["skills"][s] == "teach")))
        levels[n][s] = "alone"
    return dict(gaps=total, steps=plan)


def simulate_log(team, roster, events, seed):
    """Who took each event, and whether the runbook was enough. Synthetic records, like the shift log of a real team."""
    rng, log = random.Random(f"{seed}:team"), []
    for e in events:
        i, skill = roster.shift_at(e["opened"]), team["needs"][e["kind"]]
        able = holders(team, roster.on(i), skill)
        rate = WEAK_RATE if e["kind"] == WEAK_RUNBOOK else USUAL_RATE
        log.append(dict(event_id=e["event_id"], kind=e["kind"], opened=e["opened"], shift=i, crew=roster.crew(i), skill=skill, paged=e["paged"],
                        taken_by=rng.choice(able) if able else None, runbook_enough=rng.random() >= rate))
    return log


def runbook_review(log):
    """Runbooks that fall short more often than the others do."""
    total, short = Counter(x["kind"] for x in log), Counter(x["kind"] for x in log if not x["runbook_enough"])
    out = []
    for k, n in total.items():
        others = sum(total.values()) - n
        rate = (sum(short.values()) - short[k]) / others
        out.append(dict(kind=k, used=n, fell_short=short[k], flagged=short[k] >= 4 and binomial_tail(short[k], n, rate) < 0.01 / len(total)))
    return sorted(out, key=lambda r: (not r["flagged"], -r["fell_short"] / r["used"], r["kind"]))


def practice_due(team, log, end):
    """Skills an engineer can cover but has not used for a while. A drill keeps them ready."""
    last = {}
    for x in log:
        if x["taken_by"]:
            last[(x["taken_by"], x["skill"])] = x["opened"]
    return {n: [s for s in team["skills"] if e["skills"][s] in COVERS and end - last.get((n, s), -10 ** 9) > PRACTICE_DAYS * DAY]
            for n, e in team["people"].items()}


def onboarding(team, today):
    out = []
    for h in team["new_hire"]:
        steps = []
        for k, p in enumerate(team["onboarding"]["plan"]):
            due = h["started"] + timedelta(days=p["day"])
            done = h["done"][k] if k < len(h["done"]) else None
            steps.append(dict(step=p["step"], due=due.isoformat(), done=done.isoformat() if done else None, late=done is None and due < today))
        out.append(dict(name=h["name"], crew=h["crew"], day=(today - h["started"]).days, steps=steps))
    return out


def review(cfg, events, seed):
    """Everything the team page needs."""
    team, end = load_team(cfg), cfg["minutes"]
    roster = Roster(team)
    log = simulate_log(team, roster, events, seed)
    now = roster.shift_at(end)
    first, last = now + 1, now + 1 + AHEAD_DAYS * 2
    ahead = coverage(team, roster, first, last)
    past = coverage(team, roster, max(0, roster.shift_at(0)), now)
    plan_cover(team, roster, ahead)
    crews = []
    for crew in "ABCD":
        mine = [x for x in log if x["crew"] == crew]
        shifts = sum(c["crew"] == crew for c in past)
        crews.append(dict(crew=crew, shifts=shifts, nights=sum(c["crew"] == crew and c["shift"] % 2 for c in past), events=len(mine),
                          per_shift=round(len(mine) / shifts, 1), no_skill=sum(x["taken_by"] is None for x in mine),
                          night_pages=sum(x["paged"] and x["shift"] % 2 for x in mine)))
    for c in ahead:
        c["date"], c["night"] = roster.date(c["shift"]).isoformat(), bool(c["shift"] % 2)
    return dict(
        now=dict(shift=now, crew=roster.crew(now), on=roster.on(now)), ahead=ahead, crews=crews,
        uncovered=dict(Counter(x["skill"] for x in log if x["taken_by"] is None)), events=len(log),
        training=training_plan(team, roster, first, last), runbooks=runbook_review(log), practice=practice_due(team, log, end),
        onboarding=onboarding(team, (cfg["start"] + timedelta(minutes=end, hours=team["team_time"])).date()),
        matrix={n: e["skills"] | {"crew": e["crew"]} for n, e in sorted(team["people"].items())}, skills=team["skills"],
        team_time=team["team_time"], uncovered_by_week=by_week([x["opened"] for x in log if x["taken_by"] is None], end))


def by_week(times, end, weeks=13):
    """Counts for each of the last `weeks` weeks, oldest first."""
    out = [0] * weeks
    for t in times:
        k = (end - 1 - t) // (7 * DAY)
        if 0 <= k < weeks:
            out[weeks - 1 - k] += 1
    return out


def weekly(db, cfg, events, checks, uncovered):
    """This week against the range of the twelve weeks before it."""
    end = cfg["minutes"]
    visits = list(db.execute("SELECT visit_id, arrived, window_end, left, worked_by, repair_id, site_id FROM visits WHERE arrived IS NOT NULL"))
    series = [("Pages", [a["fired"] for e in events for a in e["members"] if a["priority"] == "page"]),
              ("Events opened", [e["opened"] for e in events]),
              ("Repairs opened", [t for t, in db.execute("SELECT opened FROM repairs")]),
              ("Visits that arrived late", [v[1] for v in visits if v[1] > v[2]]),
              ("Fixed reports disputed", [v[3] for v in visits if checks.get(v[0]) == "disputed"])]
    rows = [dict(name=n, weeks=by_week(t, end)) for n, t in series] + [dict(name="Events with no skilled engineer on shift", weeks=uncovered)]
    for r in rows:
        *before, now = r["weeks"]
        r.update(now=now, low=min(before), high=max(before), unusual="higher" if now > max(before) else "lower" if now < min(before) else None)
    since = end - 7 * DAY
    late = Counter(v[4] for v in visits if v[1] >= since and v[1] > v[2])
    disputed = [dict(repair_id=v[5], site_id=v[6], worked_by=v[4]) for v in visits if v[3] is not None and v[3] >= since and checks.get(v[0]) == "disputed"]
    outside = Counter(e["owner"] for e in events if e["opened"] >= since and e["kind"] in ("site-down", "fiber-cut", "external-link", "bgp"))
    return dict(rows=rows, late=dict(sorted(late.items())), disputed=disputed, outside=dict(sorted(outside.items())))
