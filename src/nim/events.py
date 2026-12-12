"""Group alerts into events: one event for one fault, with a likely cause, an owner and a runbook.

Alerts are taken in the order they fired. Each joins an open event it is related to, or opens a new one.
The decision uses only what was known when the alert fired.
"""
from __future__ import annotations

import tomllib
from collections import Counter, defaultdict

from .model import ROOT

REOPEN = 12 * 60        # the same problem on the same equipment within 12 hours continues the old event
SAME_CUT = 10           # backbone circuits on one fiber path that fail within 10 minutes are one cut
FAMILY = {"light-falling": "optic", "link-errors": "optic"}
SUDDEN_HOURS = 12

# Which planted faults each event kind should turn out to be. Used for scoring only.
EXPECTED = {
    "site-down": {"site_isolated"}, "fiber-cut": {"fiber_cut"}, "device-down": {"device_crash"},
    "external-link": {"link_outage"}, "fabric-link": set(), "optic-fading": {"optic_degrade"},
    "connector": {"connector_dirty"}, "bgp": {"bgp_fault"}, "memory": {"memory_leak"}, "cooling": {"cooling_fault"},
    "power-or-fan": {"psu_fail", "fan_fail"}, "server-down": {"server_dead"},
    "server-part": {"server_disk", "server_memory", "gpu_fault"}}


def load_runbooks():
    with open(ROOT / "runbooks" / "runbooks.toml", "rb") as f:
        return tomllib.load(f)


def group(db, instances, catalog):
    wait = {a["id"]: a["fire_after"] for a in catalog}
    links = {i: dict(ends=(a, b), path=p, role=r) for i, a, b, p, r in
             db.execute("SELECT link_id, device_id, far_end, shared_path, role FROM links")}
    sessions = {s: dict(device=d, link=k) for s, d, k in db.execute("SELECT session_id, device_id, link_id FROM bgp_sessions")}
    events, by_site, by_path = [], defaultdict(list), defaultdict(list)

    def is_open(e, t):
        return e["last"] is None or e["last"] > t

    def related(e, a, start):
        family = FAMILY.get(a["alert"], a["alert"])
        if (a["key"], family) in e["keys"]:
            return e["last"] is None or a["fired"] - e["last"] <= REOPEN
        if not is_open(e, a["fired"]) or start < e["start"] - 1:
            return False
        if a["site_id"] in e["dark"]:
            return True
        if a["alert"] in ("fabric-link-down", "external-link-down"):
            return any(d in e["down"] for d in links[a["key"]]["ends"])
        if a["alert"] == "bgp-down":
            s = sessions[a["key"]]
            return s["device"] in e["down"] or s["link"] in e["cut"]
        return False

    for a in sorted(instances, key=lambda i: (i["fired"], i["alert"] != "site-dark", i["alert"] != "device-unreachable", i["key"])):
        start = a["fired"] - wait[a["alert"]]
        path = links[a["key"]]["path"] if a["alert"] == "external-link-down" else None
        e = next((e for e in reversed(by_site[a["site_id"]]) if related(e, a, start)), None)
        if e is None and path:
            e = next((e for e in reversed(by_path[path]) if is_open(e, a["fired"]) and abs(start - e["start"]) <= SAME_CUT), None)
        if e is None:
            e = dict(event_id=f"E{len(events) + 1:04d}", site_id=a["site_id"], opened=a["fired"], start=start, last=0,
                     alerts=[], keys=set(), dark=set(), down=set(), cut=set())
            events.append(e)
        if e not in by_site[a["site_id"]]:
            by_site[a["site_id"]].append(e)
        if path and e not in by_path[path]:
            by_path[path].append(e)
        e["alerts"].append(a)
        e["keys"].add((a["key"], FAMILY.get(a["alert"], a["alert"])))
        e["last"] = None if a["cleared"] is None or e["last"] is None else max(e["last"], a["cleared"])
        for alert, field in (("site-dark", "dark"), ("device-unreachable", "down"), ("external-link-down", "cut")):
            if a["alert"] == alert:
                e[field].add(a["key"])
    return [describe(db, e, links) for e in events]


def describe(db, e, links):
    """Likely cause and owner, from the alerts in the event and one look back at the light level."""
    ids, first = {a["alert"] for a in e["alerts"]}, e["alerts"][0]
    site = dict(zip(("hands", "utc_offset"), db.execute("SELECT hands, utc_offset FROM sites WHERE site_id = ?", (e["site_id"],)).fetchone()))
    owner = site["hands"]
    if e["dark"]:
        kind, owner = "site-down", "Host network operations"
    elif e["down"]:
        kind = "device-down"
    elif e["cut"]:
        roles = {links[k]["role"] for k in e["cut"]}
        kind = "fiber-cut" if len(e["cut"]) > 1 and roles == {"backbone"} else "external-link"
        owner = {"backbone": "Fiber carrier", "host_uplink": "Host network operations", "peering": "Peer network",
                 "transit": "Transit provider"}[links[min(e["cut"])]["role"]]
    elif ids & {"light-falling", "link-errors"}:
        kind = "connector" if dropped_suddenly(db, first["key"], e["start"], e["opened"]) else "optic-fading"
    elif "bgp-down" in ids:
        kind = "bgp"
        peer = db.execute("SELECT peer_kind FROM bgp_sessions WHERE session_id = ?", (first["key"],)).fetchone()[0]
        owner = {"host network": "Host network operations", "peer": "Peer network", "transit": "Transit provider"}[peer]
    else:
        kind = {"fabric-link-down": "fabric-link", "memory-climbing": "memory", "site-hot": "cooling",
                "power-or-fan": "power-or-fan", "server-unreachable": "server-down", "server-hardware": "server-part"}[first["alert"]]
        owner = {"memory": "Our team", "cooling": "Building operator"}.get(kind, owner)
    return dict(event_id=e["event_id"], site_id=e["site_id"], key=first["key"], kind=kind, owner=owner, opened=e["opened"],
                closed=e["last"], alerts=len(e["alerts"]), paged=any(a["priority"] == "page" for a in e["alerts"]),
                members=e["alerts"])


def dropped_suddenly(db, link, start, now):
    """A dirty or disturbed connector loses light at once. A failing optic loses it over days."""
    level = "SELECT rx_dbm FROM link_state WHERE link_id = ? AND t0 <= ? AND t1 > ?"
    then = max(0, start - SUDDEN_HOURS * 60)
    before = db.execute(level, (link, then, then)).fetchone()[0]
    return before - db.execute(level, (link, now, now)).fetchone()[0] > 2


def score(db, events):
    """Compare the grouping and the likely cause with the planted faults."""
    kinds = dict(db.execute("SELECT fault_id, kind FROM truth_faults"))
    where, mixed, right, judged = defaultdict(set), 0, 0, 0
    by_kind = defaultdict(Counter)
    for e in events:
        faults = {a["fault"] for a in e["members"] if a["fault"]}
        for f in faults:
            where[f].add(e["event_id"])
        mixed += len(faults) > 1
        c = by_kind[e["kind"]]
        c["events"] += 1
        if not faults:
            c["nothing_wrong"] += 1
            continue
        judged += 1
        ok = all(kinds[f] in EXPECTED[e["kind"]] for f in faults)
        right += ok
        c["right"] += ok
    return dict(alerts=sum(e["alerts"] for e in events), events=len(events), real=judged, right_cause=right, mixed=mixed,
                faults_alerted=len(where), faults_in_one_event=sum(len(v) == 1 for v in where.values()),
                by_kind={k: dict(events=c["events"], right=c["right"], nothing_wrong=c["nothing_wrong"]) for k, c in by_kind.items()})
