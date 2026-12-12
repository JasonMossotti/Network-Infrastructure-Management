"""Score alerts against the hidden fault list. Nothing here is used to decide when an alert fires."""
from __future__ import annotations

from collections import Counter, defaultdict
from statistics import median

from .alerts import work_windows

# found: first alert on a fault. repeat: another alert on the same fault.
# planned: caused by announced work. noise: nothing was wrong.
CLASSES = ("found", "repeat", "planned", "noise")


def classify(db, instances):
    faults = {f: (t0, t1) for f, t0, t1 in db.execute("SELECT fault_id, t0, t1 FROM truth_faults")}
    by_key = defaultdict(list)
    for f, key in db.execute("SELECT fault_id, key FROM truth_effects"):
        by_key[key].append(f)
    work, seen = work_windows(db), set()
    for i in instances:
        hit = next((f for f in by_key.get(i["key"], ()) if faults[f][0] <= i["fired"] <= faults[f][1]), None)
        i["fault"] = hit
        if hit:
            i["class"] = "repeat" if hit in seen else "found"
            seen.add(hit)
        elif any(a <= i["fired"] <= b for a, b in work.get(i["site_id"], ())):
            i["class"] = "planned"
        else:
            i["class"] = "noise"
    return instances


def summarize(db, catalog, instances, end):
    weeks = end / 10080
    faults = list(db.execute("SELECT fault_id, kind, t0 FROM truth_faults"))
    first = {}
    for i in instances:
        if i["fault"]:
            first.setdefault(i["fault"], i["fired"])
    kinds = {}
    for kind in dict.fromkeys(k for _, k, _ in faults):
        group = [(f, t0) for f, k, t0 in faults if k == kind]
        delays = [first[f] - t0 for f, t0 in group if f in first]
        kinds[kind] = dict(faults=len(group), found=len(delays), median_minutes=round(median(delays)) if delays else None)
    per_alert = []
    for a in catalog:
        mine = [i for i in instances if i["alert"] == a["id"]]
        c = Counter(i["class"] for i in mine)
        per_alert.append(dict(id=a["id"], name=a["name"], priority=a["priority"], fired=len(mine),
                              **{k: c[k] for k in CLASSES}, faults=len({i["fault"] for i in mine if i["fault"]})))
    pages = [i for i in instances if i["priority"] == "page"]
    c = Counter(i["class"] for i in pages)
    return dict(alerts=len(instances), pages=len(pages), pages_per_week=round(len(pages) / weeks, 1),
                queued_per_week=round((len(instances) - len(pages)) / weeks, 1),
                page_classes={k: c[k] for k in CLASSES},
                needless_share=round((c["noise"] + c["planned"]) / len(pages), 3) if pages else 0.0,
                faults=len(faults), faults_found=len(first), kinds=kinds, per_alert=per_alert)
