"""Check every "fixed" report against telemetry, and work out who has the next step on each repair.

A disputed report means the records and the telemetry do not agree. It does not mean someone was dishonest:
the wrong unit may have been worked on, or a second fault may be present.
"""
from __future__ import annotations

from collections import defaultdict
from math import comb, sqrt
from statistics import median

from .alerts import merge, subtract, work_windows

SETTLE, WATCH, HELD_DAYS = 30, 24 * 60, 30     # minutes to settle, minutes to watch, days a repair should hold
BRIEF = 15                                     # shorter problems in the watch period are ignored
ACCEPT_TARGET, RETURN_TARGET = 4 * 60, 30 * 1440
DAY = 1440

_DEVICE = "SELECT t0, t1 FROM device_state WHERE device_id = ? AND {}"
_SERVER = "SELECT t0, t1 FROM server_state WHERE server_id = ? AND {}"
STILL_BAD = {
    "optic": "SELECT s.t0, s.t1 FROM link_state s JOIN links l USING (link_id) WHERE s.link_id = ? AND s.oper_up = 1 "
             "AND (s.rx_dbm < l.rx_install_dbm - 2 OR s.crc_per_min > 5)",
    "power supply": _DEVICE.format("psu_failed > 0"), "fan": _DEVICE.format("fan_failed > 0"),
    "router or switch": _DEVICE.format("reachable = 0"), "server board": _SERVER.format("reachable = 0"),
    "disk": _SERVER.format("disk_errors > 10"), "memory module": _SERVER.format("memory_errors > 10"),
    "GPU": _SERVER.format("gpu_errors > 10")}


def rows(db, sql, *args):
    cur = db.execute(sql, args)
    names = [c[0] for c in cur.description]
    return [dict(zip(names, r)) for r in cur]


def check_reports(db, end):
    """One result for each visit reported as fixed: confirmed, disputed, failed again, or checking."""
    work, out = work_windows(db), {}
    for v in rows(db, "SELECT v.*, r.entity, r.part FROM visits v JOIN repairs r USING (repair_id) WHERE outcome = 'fixed' ORDER BY v.left"):
        bad = subtract(merge(db.execute(STILL_BAD[v["part"]], (v["entity"],)).fetchall()), work.get(v["site_id"], ()))
        a, b = v["left"] + SETTLE, v["left"] + SETTLE + WATCH
        if any(min(t1, b) - max(t0, a) >= BRIEF for t0, t1 in bad):
            out[v["visit_id"]] = "disputed"
        elif b > end:
            out[v["visit_id"]] = "checking"
        elif any(t0 >= b and t0 <= v["left"] + HELD_DAYS * DAY and t1 - t0 >= 60 for t0, t1 in bad):
            out[v["visit_id"]] = "failed again"
        else:
            out[v["visit_id"]] = "confirmed"
    return out


def score_checks(db, checks):
    """Compare disputed reports with the planted ones."""
    fixed = dict(db.execute("SELECT visit_id, fixed FROM truth_visits"))
    wrong = [v for v in checks if not fixed[v]]
    return dict(reports=len(checks), wrong_reports=len(wrong), caught=sum(checks[v] == "disputed" for v in wrong),
                wrongly_disputed=sum(s == "disputed" and fixed[v] for v, s in checks.items()))


def pipeline(db, end, checks):
    """Every repair that is not confirmed yet: its stage, who has the next step, and whether that step is late."""
    visits = defaultdict(list)
    for v in rows(db, "SELECT * FROM visits ORDER BY booked"):
        visits[v["repair_id"]].append(v)
    out = []
    for r in rows(db, "SELECT * FROM repairs ORDER BY opened"):
        mine = visits[r["repair_id"]]
        last = mine[-1] if mine else None
        check = checks.get(last["visit_id"]) if last else None
        if check in ("confirmed", "failed again"):
            continue
        us, them = "Our team", r["worked_by"]
        if r["accepted"] is None:
            stage, owner, step, late = "Not accepted", them, "Accept the job", end - r["opened"] > ACCEPT_TARGET
        elif last is None:
            stage, owner, step, late = "Accepted", them, "Book a visit", end - r["accepted"] > ACCEPT_TARGET
        elif last["arrived"] is None:
            late = last["window_end"] < end
            stage, owner, step = ("Visit overdue" if late else "Visit booked"), them, "Attend the visit"
        elif last["left"] is None:
            stage, owner, step, late = "On site", them, "Finish the work and report", False
        elif last["outcome"] == "part needed":
            stage, owner, step, late = "Part needed", us, "Send the part and book a visit", end - last["left"] > ACCEPT_TARGET
        elif check == "disputed":
            stage, owner, step, late = "Reported fixed, still failing", us, "Send the evidence and book a new visit", True
        else:
            stage, owner, step, late = "Reported fixed, being checked", us, "Wait for 24 healthy hours, then close", False
        out.append(dict(repair_id=r["repair_id"], entity=r["entity"], part=r["part"], site_id=r["site_id"], worked_by=them,
                        opened=r["opened"], age=end - r["opened"], stage=stage, owner=owner, step=step, late=late,
                        window_start=last["window_start"] if last and last["arrived"] is None else None))
    return out


def stage_times(db, checks):
    """Median minutes in each stage, for repairs that were confirmed."""
    done = {}
    for v in rows(db, "SELECT * FROM visits WHERE outcome IS NOT NULL ORDER BY booked"):
        if checks.get(v["visit_id"]) in ("confirmed", "failed again"):
            done[v["repair_id"]] = v
    first = dict(db.execute("SELECT repair_id, MIN(arrived) FROM visits GROUP BY 1"))
    groups = defaultdict(list)
    for r in rows(db, "SELECT * FROM repairs"):
        if r["repair_id"] in done:
            groups[r["worked_by"]].append((r["accepted"] - r["opened"], first[r["repair_id"]] - r["accepted"],
                                           done[r["repair_id"]]["left"] - first[r["repair_id"]]))
    return [dict(worked_by=k, repairs=len(g), accept=round(median(x[0] for x in g)), arrive=round(median(x[1] for x in g)),
                 finish=round(median(x[2] for x in g))) for k, g in sorted(groups.items())]


def returns(db, end):
    out = []
    for vendor, in db.execute("SELECT DISTINCT vendor FROM returns ORDER BY 1").fetchall():
        g = rows(db, "SELECT * FROM returns WHERE vendor = ?", vendor)
        waits = [r["credited"] - r["sent"] for r in g if r["credited"] is not None]
        out.append(dict(vendor=vendor, returns=len(g), credited=len(waits),
                        with_vendor=sum(r["sent"] is not None and r["credited"] is None for r in g),
                        not_sent=sum(r["sent"] is None for r in g),
                        overdue=[r["return_id"] for r in g if r["sent"] is None and end - r["asked"] > RETURN_TARGET],
                        median_days=round(median(waits) / DAY) if waits else None))
    return out


def binomial_tail(k, n, p):
    return min(1.0, sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1)))


def field_quality(db, checks):
    """On-time arrival and quality, by who did the work. A group is marked only if chance is a poor explanation."""
    parties = defaultdict(list)
    for v in rows(db, "SELECT * FROM visits WHERE arrived IS NOT NULL ORDER BY booked"):
        parties[v["worked_by"]].append(v)
    late = {k: sum(v["arrived"] > v["window_end"] for v in g) for k, g in parties.items()}
    out = []
    for k, g in sorted(parties.items()):
        others = sum(len(x) for p, x in parties.items() if p != k)
        rate = sum(n for p, n in late.items() if p != k) / others
        first, reports = {}, [v for v in g if v["outcome"] == "fixed"]
        for v in g:
            if v["outcome"]:
                first.setdefault(v["repair_id"], v)
        judged = [v for v in first.values() if checks.get(v["visit_id"]) != "checking"]
        right = sum(checks.get(v["visit_id"]) in ("confirmed", "failed again") for v in judged)
        out.append(dict(worked_by=k, visits=len(g), late=late[k], on_time=round(1 - late[k] / len(g), 3),
                        late_flag=binomial_tail(late[k], len(g), rate) < 0.01 / len(parties),
                        repairs=len(judged), first_time=round(right / len(judged), 3),
                        reports=len(reports), disputed=sum(checks[v["visit_id"]] == "disputed" for v in reports)))
    return out


def demand(db, end, ahead=4, back=8):
    """Visits to expect in each region over the next weeks: the recent rate, with an 80% range."""
    out = []
    for region, in db.execute("SELECT DISTINCT region FROM sites ORDER BY 1").fetchall():
        arrived = [t for t, in db.execute("SELECT arrived FROM visits JOIN sites USING (site_id) WHERE region = ? AND arrived < ?", (region, end))]
        weeks = [sum(end - (w + 1) * 7 * DAY <= t < end - w * 7 * DAY for t in arrived) for w in range(back)][::-1]
        rate = sum(weeks) / back
        expect = rate * ahead
        spread = 1.28 * sqrt(expect * (1 + ahead / back))
        out.append(dict(region=region, recent=weeks, expected=round(expect, 1), low=max(0, int(expect - spread)), high=int(expect + spread) + 1))
    return out


def backtest(db, end, ahead=4):
    """Forecast the last four weeks from the weeks before them. Returns (regions inside the range, regions)."""
    cut = end - ahead * 7 * DAY
    hit, plan = 0, demand(db, cut, ahead)
    for d in plan:
        real, = db.execute("SELECT COUNT(*) FROM visits JOIN sites USING (site_id) WHERE region = ? AND arrived >= ?", (d["region"], cut)).fetchone()
        hit += d["low"] <= real <= d["high"]
    return hit, len(plan)
