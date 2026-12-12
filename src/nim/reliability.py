"""Which parts fail more than their population predicts, and which repairs do not hold.

Reads the inventory and the repair records only. A part group is flagged when its failure count would be
very unlikely (Poisson tail, corrected for the number of groups) if it failed at the rate of its peers.
"""
from __future__ import annotations

from collections import Counter
from math import exp

ALPHA = 0.01
REPEAT_DAYS = 30


def poisson_tail(k, mean):
    """P(X >= k) for a Poisson count."""
    term, total = exp(-mean), 0.0
    for i in range(k):
        total += term
        term *= mean / (i + 1)
    return max(0.0, 1 - total)


def populations(db):
    pop = {}
    for model, lot, n in db.execute("SELECT optic_model, optic_lot, COUNT(*) FROM links GROUP BY 1, 2"):
        pop[("optic", lot)] = (n, model)
    device = list(db.execute("SELECT model, COUNT(*) FROM devices GROUP BY 1"))
    server = list(db.execute("SELECT model, COUNT(*) FROM servers GROUP BY 1"))
    for part, rows in (("power supply", device), ("fan", device), ("router or switch", device),
                       ("disk", server), ("memory module", server), ("server board", server)):
        for model, n in rows:
            pop[(part, model)] = (n, model)
    return pop


def part_groups(db, end):
    pop = populations(db)
    # A repeat of the same repair counts once: it says the fix failed, not that a second part did.
    repeats = {p["second"] for p in repeat_repairs(db)["pairs"]}
    count = Counter((part, lot or model) for rid, part, model, lot in
                    db.execute("SELECT repair_id, part, model, lot FROM repairs") if rid not in repeats)
    days = end / 1440
    total_n, total_k = Counter(), Counter()
    for (part, g), (n, _) in pop.items():
        total_n[part] += n
        total_k[part] += count[(part, g)]
    rows = []
    for (part, g), (n, model) in pop.items():
        k = count[(part, g)]
        peers_n, peers_k = total_n[part] - n, total_k[part] - k
        expected = peers_k / peers_n * n if peers_n else 0.0
        p = poisson_tail(k, expected) if k and expected else 1.0
        rows.append(dict(part=part, group=g, model=model, installed=n, failures=k, expected=round(expected, 1),
                         ratio=round(k / expected, 1) if expected else None,
                         mtbf_years=round(n * days / k / 365.25, 1) if k else None,
                         p=float(f"{p:.2g}"), flagged=p < ALPHA / len(pop) and k >= 4))
    return sorted(rows, key=lambda r: (not r["flagged"], r["p"], r["part"], r["group"]))


def repeat_repairs(db):
    """A repeat: the same part on the same equipment fails within 30 days of being fixed."""
    last, total, again, pairs = {}, Counter(), Counter(), []
    for rid, entity, part, opened, closed, by, site in db.execute(
            "SELECT repair_id, entity, part, opened, closed, worked_by, site_id FROM repairs ORDER BY opened, repair_id"):
        prev = last.get((entity, part))
        if prev and prev["closed"] is not None and 0 <= opened - prev["closed"] <= REPEAT_DAYS * 1440:
            again[prev["by"]] += 1
            pairs.append(dict(first=prev["id"], second=rid, entity=entity, part=part, site_id=site, worked_by=prev["by"],
                              days=round((opened - prev["closed"]) / 1440, 1)))
        if closed is not None:
            total[by] += 1
        last[(entity, part)] = dict(id=rid, closed=closed, by=by)
    return dict(by_party=[dict(worked_by=p, repairs=total[p], repeats=again[p], held=round(1 - again[p] / total[p], 3))
                          for p in sorted(total)], pairs=pairs)


def open_repairs(db, end):
    return [dict(repair_id=r, entity=e, part=p, site_id=s, worked_by=w, age_hours=round((end - o) / 60))
            for r, e, p, s, w, o in db.execute("SELECT repair_id, entity, part, site_id, worked_by, opened FROM repairs "
                                               "WHERE closed IS NULL ORDER BY opened")]
