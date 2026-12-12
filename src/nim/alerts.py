"""The alert engine. An alert is a SQL query plus timing rules.

Each row a query returns is a problem condition: (key, site_id, t0, t1), true from minute t0 to minute t1.
An alert fires once its condition has held for `fire_after` minutes and clears once it has been absent for
`clear_after` minutes. With `quiet_in_work`, time inside an announced maintenance window does not count.
templates/engine.js is the same engine in the browser; tests/test_parity.py holds the two together.
"""
from __future__ import annotations

import tomllib
from collections import defaultdict

from .model import ROOT


def load_catalog(name: str) -> list[dict]:
    with open(ROOT / "alerts" / f"{name}.toml", "rb") as f:
        alerts = tomllib.load(f)["alert"]
    for a in alerts:
        a["sql"] = a["sql"].strip()
        if "truth_" in a["sql"]:
            raise ValueError(f"{a['id']}: an alert may not read the answer key")
    return alerts


def merge(intervals):
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def subtract(intervals, windows):
    for w0, w1 in windows:
        kept = []
        for a, b in intervals:
            if w1 <= a or w0 >= b:
                kept.append([a, b])
                continue
            if a < w0:
                kept.append([a, w0])
            if w1 < b:
                kept.append([w1, b])
        intervals = kept
    return intervals


def work_windows(db):
    work = defaultdict(list)
    for site_id, t0, t1 in db.execute("SELECT site_id, t0, t1 FROM planned_work ORDER BY t0"):
        work[site_id].append((t0, t1))
    return work


def evaluate(db, alert: dict, end: int, work=None) -> list[dict]:
    work = work_windows(db) if work is None else work
    present, site = defaultdict(list), {}
    for key, site_id, t0, t1 in db.execute(alert["sql"]):
        present[key].append((t0, t1))
        site[key] = site_id
    out = []
    for key in sorted(present):
        spans = merge(present[key])
        if alert["quiet_in_work"]:
            spans = subtract(spans, work.get(site[key], ()))
        current = None
        for a, b in spans:
            if current and a - current["seen"] < alert["clear_after"]:
                current["seen"] = b
                continue
            if b - a < alert["fire_after"] or a + alert["fire_after"] >= end:
                continue
            current = dict(alert=alert["id"], key=key, site_id=site[key], fired=a + alert["fire_after"], seen=b,
                           priority=alert["priority"])
            out.append(current)
    for i in out:
        cleared = i.pop("seen") + alert["clear_after"]
        i["cleared"] = cleared if cleared < end else None
    return out


def run_catalog(db, catalog, end):
    work = work_windows(db)
    out = [i for a in catalog for i in evaluate(db, a, end, work)]
    return sorted(out, key=lambda i: (i["fired"], i["alert"], i["key"]))
