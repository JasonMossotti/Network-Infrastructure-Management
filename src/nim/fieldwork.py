"""Simulate the records other parties create for each repair: acceptance, visits, and vendor returns.

Some visits are reported as fixed when the fault is still there. Which ones is part of the answer key.
Anything that would happen after the period ends is left out, as it would be in a live system.
"""
from __future__ import annotations

import random

HOUR, DAY = 60, 1440
WINDOW = 2 * HOUR                      # visits are booked as two-hour arrival windows
DAYTIME = ("partner", "metro")         # sites whose hands-on staff work in the day
LATE = {"Contract field technician": 0.34, "Data center remote hands": 0.10, "Host network staff": 0.14}
EXTRA_VISIT = 0.34                     # chance that an earlier visit did not fix it
CLAIMED_ANYWAY = 0.55                  # of those, how many were still reported as fixed
VENDOR = {"optic": "Optics vendor", "power supply": "Router and switch vendor", "fan": "Router and switch vendor",
          "router or switch": "Router and switch vendor"}
LOST_RETURN = 0.10


def is_daytime(t, utc_offset):
    return 8 * HOUR <= (t + utc_offset * HOUR) % DAY <= 18 * HOUR


def simulate_fieldwork(sim: dict) -> dict:
    rng, end = random.Random(f"{sim['seed']}:field"), sim["end"]
    sites = {s["site_id"]: s for s in sim["net"]["sites"]}
    really_fixed = {x["repair_id"]: x["fixed_at"] for x in sim["truth_repairs"]}
    accepted_at, visits, truth, returns = {}, [], [], []

    def before_end(t):
        return int(t) if t is not None and t < end else None

    def add_visit(rep, booked, arrived, left, outcome, fixed):
        late = rng.random() < LATE[rep["worked_by"]]
        window_end = arrived - rng.uniform(15, 200) if late else arrived + rng.uniform(5, WINDOW - 5)
        window_end = int(window_end // 30 * 30) if late else int(-(-window_end // 30) * 30)
        booked = min(booked, window_end - WINDOW - 15)
        if booked >= end:
            return
        done = left < end
        vid = f"V{len(visits) + 1:04d}"
        visits.append(dict(visit_id=vid, repair_id=rep["repair_id"], site_id=rep["site_id"], worked_by=rep["worked_by"],
                           booked=int(booked), window_start=window_end - WINDOW, window_end=window_end,
                           arrived=before_end(arrived), left=before_end(left), outcome=outcome if done else None))
        if done:
            truth.append(dict(visit_id=vid, fixed=int(fixed)))

    for rep in sim["repairs"]:
        site, opened, fixed_at = sites[rep["site_id"]], rep["opened"], really_fixed[rep["repair_id"]]
        span = fixed_at - opened
        accepted = opened + min(rng.expovariate(1 / 90), 0.25 * span)
        accepted_at[rep["repair_id"]] = before_end(accepted)
        booked = accepted + min(rng.expovariate(1 / (5 * HOUR)), 0.3 * span)
        if span > 10 * HOUR and rng.random() < EXTRA_VISIT:
            for _ in range(12):
                left = accepted + rng.uniform(0.3, 0.8) * (fixed_at - accepted)
                if site["kind"] not in DAYTIME or is_daytime(left, site["utc_offset"]):
                    claimed = rng.random() < CLAIMED_ANYWAY
                    add_visit(rep, booked, left - rng.uniform(25, 100), left, "fixed" if claimed else "part needed", False)
                    booked = left + rng.uniform(0.1, 0.7) * (fixed_at - left)
                    break
        add_visit(rep, booked, fixed_at - rng.uniform(15, 80), fixed_at + rng.uniform(4, 25), "fixed", True)
        asked = fixed_at + rng.uniform(1, 30) * HOUR
        if asked < end:
            sent = None if rng.random() < LOST_RETURN else asked + rng.expovariate(1 / (7 * DAY))
            credited = None if sent is None else sent + rng.uniform(6, 24) * DAY
            returns.append(dict(return_id=f"T{len(returns) + 1:04d}", repair_id=rep["repair_id"], part=rep["part"],
                                vendor=VENDOR.get(rep["part"], "Server vendor"), asked=int(asked),
                                sent=before_end(sent), credited=before_end(credited)))
    return dict(accepted=accepted_at, visits=visits, returns=returns, truth_visits=truth)
