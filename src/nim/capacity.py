"""Traffic, power and spares: what runs out, where, and when."""
from __future__ import annotations

import random
import tomllib
from collections import Counter, defaultdict
from datetime import date, timedelta
from math import exp

from .model import ROOT

WEEK, DAY = 10080, 1440
LIMITS = {"traffic": ("peak_gbps", "link_gbps", 0.80), "power": ("power_kw", "contract_kw", 0.90)}
PLAN_WEEKS = 26          # time to order, install and test more capacity
LINK = {"partner": 200, "metro": 600, "compute": 1600, "gpu": 800}
SPARES_DAYS = 30         # time for a vendor to resupply a regional store
FAST_GROWERS = 7


def simulate_capacity(sim):
    """Weekly peaks for each site. The underlying line is the answer key; the weekly numbers have noise."""
    rng, weeks = random.Random(f"{sim['seed']}:capacity"), sim["end"] // WEEK
    size = Counter(s["site_id"] for s in sim["net"]["servers"])
    sites = sim["net"]["sites"]
    fast = {s["site_id"] for s in rng.sample(sites, FAST_GROWERS)}
    rows, truth = [], []
    for s in sites:
        link, contract = LINK[s["kind"]], round(size[s["site_id"]] * 0.62 + 6)
        use, power = rng.uniform(0.25, 0.60), rng.uniform(0.50, 0.74)
        grow = rng.uniform(0.008, 0.016) if s["site_id"] in fast else rng.uniform(-0.0005, 0.0035)      # share of the limit, per week
        warm = grow * 0.5
        for w in range(weeks):
            rows.append(dict(site_id=s["site_id"], week=w, link_gbps=link, peak_gbps=round(link * (use + grow * w + rng.gauss(0, 0.012)), 1),
                             contract_kw=contract, power_kw=round(contract * (power + warm * w + rng.gauss(0, 0.006)), 1)))
        for what, level, slope in (("traffic", use, grow), ("power", power, warm)):
            limit = LIMITS[what][2]
            left = (limit - level - slope * (weeks - 1)) / slope if slope > 0 else None
            truth.append(dict(site_id=s["site_id"], resource=what, weeks_left=round(left, 1) if left is not None else None))
    return rows, truth


def fit(ys):
    """Least-squares line. Returns the fitted last value and the change per week."""
    n = len(ys)
    mx, my = (n - 1) / 2, sum(ys) / n
    slope = sum((x - mx) * (y - my) for x, y in enumerate(ys)) / sum((x - mx) ** 2 for x in range(n))
    return my + slope * (n - 1 - mx), slope


def forecast(db):
    """Weeks until each site reaches its limit for traffic and for power, if the last 13 weeks continue."""
    series = defaultdict(list)
    for s, link, gbps, contract, kw in db.execute("SELECT site_id, link_gbps, peak_gbps, contract_kw, power_kw FROM capacity ORDER BY site_id, week"):
        series[(s, "traffic")].append(gbps / link)
        series[(s, "power")].append(kw / contract)
    out = []
    for (site, what), ys in series.items():
        now, slope = fit(ys)
        limit = LIMITS[what][2]
        left = 0.0 if now >= limit else (limit - now) / slope if slope > 1e-4 else None
        out.append(dict(site_id=site, resource=what, use=round(now, 3), weekly=round(slope, 4), weeks_left=round(left, 1) if left is not None else None,
                        flagged=left is not None and left <= PLAN_WEEKS))
    return sorted(out, key=lambda r: (r["weeks_left"] is None, r["weeks_left"] or 0, r["site_id"], r["resource"]))


def score_forecast(db, rows):
    true = {(s, r): w is not None and w <= PLAN_WEEKS for s, r, w in db.execute("SELECT site_id, resource, weeks_left FROM truth_capacity")}
    flagged = {(r["site_id"], r["resource"]) for r in rows if r["flagged"]}
    real = {k for k, v in true.items() if v}
    return dict(real=len(real), found=len(real & flagged), false=len(flagged - real))


def free_gbps(db):
    """Room under the traffic limit at each site, from its last weekly peak."""
    limit = LIMITS["traffic"][2]
    return {s: dict(peak=p, free=max(0.0, limit * link - p)) for s, p, link in
            db.execute("SELECT site_id, peak_gbps, link_gbps FROM capacity WHERE week = (SELECT MAX(week) FROM capacity)")}


def regions(db):
    """Could each region carry its traffic if its busiest partner-hosted or metro site went dark?"""
    room, groups = free_gbps(db), defaultdict(list)
    for s, region in db.execute("SELECT site_id, region FROM sites WHERE kind IN ('partner', 'metro')"):
        groups[region].append(s)
    out = []
    for region, ids in sorted(groups.items()):
        big = max(ids, key=lambda s: (room[s]["peak"], s))
        free = sum(room[s]["free"] for s in ids if s != big)
        out.append(dict(region=region, peak=round(sum(room[s]["peak"] for s in ids)), busiest=big, must_move=round(room[big]["peak"]), free=round(free), ok=free >= room[big]["peak"]))
    return out


def enough(mean, chance=0.95):
    """The smallest stock that covers the demand with the given chance, for a Poisson count."""
    k, term = 0, exp(-mean)
    total = term
    while total < chance:
        k += 1
        term *= mean / k
        total += term
    return k


def spares(db, end, seed):
    """Stock in each regional store against what failures so far suggest for one resupply period."""
    rng = random.Random(f"{seed}:spares")
    used = Counter(db.execute("SELECT region, part FROM repairs JOIN sites USING (site_id)").fetchall())
    parts = sorted({p for _, p in used})
    out = []
    for region, in db.execute("SELECT DISTINCT region FROM sites ORDER BY 1").fetchall():
        for p in parts:
            expect = used[(region, p)] / (end / DAY) * SPARES_DAYS
            need = enough(expect)
            stock = max(0, need + rng.choice([-2, -1, 0, 0, 1, 1, 2, 3]))
            out.append(dict(region=region, part=p, expected=round(expect, 1), need=need, stock=stock, order=max(0, need - stock)))
    return out


def site_plans(db, today):
    """Sites opening and closing. A step marked done is checked against a measurement where there is one."""
    with open(ROOT / "config" / "sites_plan.toml", "rb") as f:
        plans = tomllib.load(f)["site"]
    traffic, out = free_gbps(db), []
    for p in plans:
        steps = []
        for s in p["steps"]:
            state, note = "to do", ""
            if "done" in s:
                state = "done"
                if s.get("signal") == "traffic" and traffic[p["site_id"]]["peak"] > 1:
                    state, note = "disputed", f'The record says done, but the site still carried {traffic[p["site_id"]]["peak"]:.0f} Gbps last week.'
            elif s["due"] < today:
                state = "late"
            steps.append(dict(step=s["step"], owner=s["owner"], due=s["due"].isoformat(), state=state, note=note))
        bad = [s for s in steps if s["state"] in ("late", "disputed")]
        out.append(dict(site_id=p["site_id"], change=p["change"], kind=p["kind"], target=p["target"].isoformat(), days=(p["target"] - today).days, steps=steps,
                        done=sum(s["state"] == "done" for s in steps), verdict="At risk" if bad else "On plan"))
    return out


def review(db, cfg, seed, today):
    rows = forecast(db)
    return dict(forecast=rows, score=score_forecast(db, rows), regions=regions(db), spares=spares(db, cfg["minutes"], seed), plans=site_plans(db, today))
