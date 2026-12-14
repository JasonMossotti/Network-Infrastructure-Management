"""The change gate: check every planned change before it is approved.

A change is stopped if it would cut a site off, alone or together with other changes and faults that are
open now. It needs a fix if a rule is not met. Approved changes pass every check.
"""
from __future__ import annotations

import random
import tomllib
from collections import defaultdict
from datetime import timedelta

from .capacity import free_gbps
from .model import ROOT
from .team import Roster, holders

HOUR, DAY = 60, 1440
EXTERNAL = ("host_uplink", "peering", "transit")
STOP = ("last-path", "combined", "known-defect")
TIMING = {"combined", "hours", "notice", "freeze", "skill", "busy", "room"}        # problems that another time could solve
ISSUE = {
    "last-path": "Cuts the site off", "combined": "Cuts a site off in combination", "known-defect": "Known defect",
    "weak-part": "Part group under investigation", "hours": "Outside quiet hours", "notice": "Too little notice", "freeze": "Inside the change freeze",
    "rollback": "No way back", "skill": "No one on shift with the skill", "busy": "Too close to another change at the site", "room": "No room to move the traffic"}


def load_rules():
    with open(ROOT / "config" / "changes.toml", "rb") as f:
        return tomllib.load(f)


class Topology:
    """What is cut off when some devices and links are out of service."""

    def __init__(self, net):
        self.devices, self.links, self.role = defaultdict(list), defaultdict(list), {}
        for d in net["devices"]:
            self.role[d["device_id"]] = d["role"]
            if d["role"] not in ("backbone", "optical"):
                self.devices[d["site_id"]].append(d["device_id"])
        self.backbone = [x for x in net["links"] if x["role"] == "backbone"]
        self.site_of = {d["device_id"]: d["site_id"] for d in net["devices"]}
        for x in net["links"]:
            if x["role"] != "backbone":
                self.links[x["site_id"]].append(x)
        self.link = {x["link_id"]: x for x in net["links"]}

    def unreached(self, site, out):
        """Devices at the site that are in service but cannot reach the outside. lab/run.py checks this on real routers."""
        live = [d for d in self.devices[site] if d not in out]
        near, start = defaultdict(list), []
        for x in self.links[site]:
            if x["link_id"] in out or x["device_id"] in out:
                continue
            if x["role"] in EXTERNAL:
                start.append(x["device_id"])
            elif x["far_end"] not in out:
                near[x["device_id"]].append(x["far_end"])
                near[x["far_end"]].append(x["device_id"])
        seen, queue = set(start), list(start)
        while queue:
            for d in near[queue.pop()]:
                if d not in seen:
                    seen.add(d)
                    queue.append(d)
        return {d for d in live if d not in seen}

    def cut_off(self, site, out):
        """True if a device at the site is stranded, or if none is left in service."""
        return bool(self.unreached(site, out)) or all(d in out for d in self.devices[site])

    def backbone_split(self, out):
        hubs = {self.site_of[e] for x in self.backbone for e in (x["device_id"], x["far_end"])}
        group = {h: h for h in hubs}

        def find(h):
            while group[h] != h:
                h = group[h]
            return h
        for x in self.backbone:
            if not {x["link_id"], x["device_id"], x["far_end"]} & out:
                group[find(self.site_of[x["device_id"]])] = find(self.site_of[x["far_end"]])
        return len({find(h) for h in hubs}) > 1

    def broken(self, sites, out):
        """The sites from the list that are cut off, plus 'the backbone' if its hubs no longer reach each other."""
        bad = [s for s in sorted(sites) if self.cut_off(s, out)]
        if any(self.link[k]["role"] == "backbone" for k in out if k in self.link) and self.backbone_split(out):
            bad.append("the backbone")
        return bad


def out_of_service(c):
    return set(c["devices"]) | set(c["links"])


def simulate_requests(net, cfg, rules, faults, seed, n=26):
    """Planned changes for the next three weeks. Some have a problem planted in them."""
    rng, end = random.Random(f"{seed}:changes"), cfg["minutes"]
    sites, devices, links = {s["site_id"]: s for s in net["sites"]}, defaultdict(list), defaultdict(list)
    model = {d["device_id"]: d["model"] for d in net["devices"]}
    for d in net["devices"]:
        devices[d["site_id"], d["role"]].append(d["device_id"])
    for x in net["links"]:
        links[x["site_id"], x["role"]].append(x["link_id"])
    good = {m: next(v for v in vs if not any(m in d["models"] and d["version"] == v for d in rules["defect"])) for m, vs in rules["versions"].items()}
    out, truth = [], []

    def quiet_start(site, first, last):
        d = rng.randint(first, last)
        return end + d * DAY + (rng.choice([23, 24, 25, 26]) - site["utc_offset"]) * HOUR

    def add(kind, site, minutes, devs=(), lks=(), version=None, lot=None, drained=False, t0=None, plant=None, **kw):
        s = sites[site]
        t0 = t0 if t0 is not None else quiet_start(s, 8, 15)
        c = dict(change_id=f"C{len(out) + 1:03d}", kind=kind, site_id=site, devices=list(devs), links=list(lks), t0=t0, t1=t0 + minutes, version=version,
                 lot=lot, drained=drained, rollback=True, asked=end - rng.randint(1, 5) * DAY) | kw
        out.append(c)
        if plant:
            truth.append((c["change_id"], plant))
        return c

    def upgrade(site, role, **kw):
        free = [d for d in devices[site, role] if not any(d in c["devices"] for c in out)]
        if not free:
            return None
        d = rng.choice(free)
        kw.setdefault("version", good[model[d]])
        return add("Router software upgrade" if role in ("router", "border") else "Switch replacement", site, rng.choice([90, 120]), [d], **kw)

    partner = rng.sample([s for s in sites if sites[s]["kind"] == "partner"], 14)
    metro = rng.sample([s for s in sites if sites[s]["kind"] == "metro"], 12)
    # Planted problems, one or more of each kind.
    upgrade(partner[0], "router", plant="last-path")
    add("Power feed work", metro[0], 180, devices[metro[0], "router"], plant="last-path")
    a = upgrade(metro[1], "router")
    other = next(d for d in devices[metro[1], "router"] if d != a["devices"][0])
    add("Router software upgrade", metro[1], 120, [other], version=good[model[other]], t0=a["t0"] + 60, plant="combined")
    old = next((d for s in metro[2:] for d in devices[s, "router"] if model[d] == "RTR-400"), None)
    if old:
        add("Router software upgrade", next(x["site_id"] for x in net["devices"] if x["device_id"] == old), 120, [old], version="7.4.2", plant="known-defect")
    add("Optic replacement", metro[3], 60, lks=[rng.choice(links[metro[3], "fabric"])], lot="SR-2431", plant="weak-part")
    s = sites[metro[4]]
    upgrade(metro[4], "switch", t0=end + 10 * DAY + (rng.choice([11, 14, 16]) - s["utc_offset"]) * HOUR, plant="hours")
    upgrade(partner[1], "router", drained=True, t0=quiet_start(sites[partner[1]], 2, 4), plant="notice")
    upgrade(metro[5], "router", t0=quiet_start(sites[metro[5]], 18, 19), plant="freeze")
    upgrade(metro[6], "router", rollback=False, plant="rollback")
    # A change that is safe on paper, but not while a fault is open on the other link.
    for k in faults:
        x = next((x for x in net["links"] if x["link_id"] == k and x["role"] == "host_uplink"), None)
        if x:
            twin = next(y for y in links[x["site_id"], "host_uplink"] if y != k)
            add("Optic replacement", x["site_id"], 60, lks=[twin], lot="LR-2440", plant="combined")
            break
    paths = sorted({x["shared_path"] for x in net["links"] if x["shared_path"]})
    path = rng.choice(paths)
    cut = [x for x in net["links"] if x["shared_path"] == path]
    add("Carrier fiber work", cut[0]["site_id"], 240, lks=[x["link_id"] for x in cut])
    # The rest are ordinary.
    while len(out) < n:
        pick = rng.random()
        if pick < 0.35:
            upgrade(rng.choice(partner[2:]), "router", drained=True)
        elif pick < 0.6:
            upgrade(rng.choice(metro[7:]), rng.choice(["router", "switch"]))
        elif pick < 0.8:
            site = rng.choice([s for s in sites if sites[s]["kind"] == "compute"])
            upgrade(site, rng.choice(["border", "spine"]))
        else:
            site = rng.choice(metro[7:])
            add("Optic replacement", site, 60, lks=[rng.choice(links[site, "fabric"])], lot="SR-2440")
    return out, truth


class Gate:
    def __init__(self, db, net, cfg, rules, team, faults, weak_groups):
        self.cfg, self.rules, self.team, self.roster = cfg, rules, team, Roster(team)
        self.net, self.faults, self.weak = Topology(net), faults, weak_groups
        self.sites, self.room = {s["site_id"]: s for s in net["sites"]}, free_gbps(db)
        self.model = {d["device_id"]: d["model"] for d in net["devices"]}

    def affected(self, c):
        return {c["site_id"]} | {self.net.site_of[d] for d in c["devices"]}

    def local(self, c, t):
        return self.cfg["start"] + timedelta(minutes=t, hours=self.sites[c["site_id"]]["utc_offset"])

    def check(self, c, others):
        """All problems with a change, each with a reason a reviewer can verify."""
        found, sites, mine = [], self.affected(c), out_of_service(c)
        together = [o for o in others if o is not c and o["t0"] < c["t1"] and c["t0"] < o["t1"]]
        planned_dark = {c["site_id"]} if c["drained"] else set()
        alone = [s for s in self.net.broken(sites, mine) if s not in planned_dark]
        if alone:
            found.append(("last-path", f"{', '.join(alone)} would have no working path. Move the traffic away first, or split the work."))
        else:
            rest = set().union(*(out_of_service(o) for o in together)) if together else set()
            both = [s for s in self.net.broken(sites, mine | rest | set(self.faults)) if s not in planned_dark]
            if both:
                near = [o["change_id"] for o in together if self.affected(o) & sites or "the backbone" in both]
                bad = [f"{k}, which has an open fault ({e})," for k, e in self.faults.items() if (self.net.link[k]["site_id"] if k in self.net.link else self.net.site_of.get(k)) in sites]
                found.append(("combined", f"{', '.join(both)} would have no working path while {' and '.join(near + bad)} is also out of service."))
        for d in self.rules["defect"]:
            if c["version"] == d["version"] and any(self.model[x] in d["models"] for x in c["devices"]):
                found.append(("known-defect", f'{d["id"]}: {d["summary"]}'))
        if c["lot"] in self.weak:
            found.append(("weak-part", f'Lot {c["lot"]} fails far more than its peers. Use another lot.'))
        return found + self.timing(c, together, others) + ([("rollback", "The request has no tested way back.")] if not c["rollback"] else [])

    def timing(self, c, together, others):
        found, rules = [], self.rules
        first, last = rules["quiet_hours"]
        a, b = self.local(c, c["t0"]), self.local(c, c["t1"] - 1)
        if not all(t.hour >= first or t.hour < last for t in (a, b)):
            found.append(("hours", f"It runs {a:%H:%M} to {b + timedelta(minutes=1):%H:%M} site time. Quiet hours are {first}:00 to 0{last}:00."))
        if c["t0"] - self.cfg["minutes"] < rules["notice_days"] * DAY and self.sites[c["site_id"]]["kind"] == "partner":
            found.append(("notice", f'The host network needs {rules["notice_days"]} days of notice.'))
        if rules["freeze"][0] <= a.date() <= rules["freeze"][1] or rules["freeze"][0] <= b.date() <= rules["freeze"][1]:
            found.append(("freeze", f'The freeze starts on {rules["freeze"][0].day} {rules["freeze"][0]:%b}.'))
        skill = rules["needs"][c["kind"]]
        for i in range(self.roster.shift_at(c["t0"]), self.roster.shift_at(c["t1"] - 1) + 1):
            if not holders(self.team, self.roster.on(i), skill):
                found.append(("skill", f'Crew {self.roster.crew(i)} has no one who can work alone in {self.team["skills"][skill].lower()} on that shift.'))
                break
        gap = rules["settle_hours"] * HOUR
        same = [o["change_id"] for o in others if o is not c and o["site_id"] == c["site_id"] and o["t0"] < c["t1"] + gap and c["t0"] < o["t1"] + gap]
        if same:
            found.append(("busy", f'{" and ".join(same)} runs at the same site within {rules["settle_hours"]} hours.'))
        if c["drained"]:
            region, dark = self.sites[c["site_id"]]["region"], {c["site_id"]} | {o["site_id"] for o in together if o["drained"]}
            dark = {s for s in dark if self.sites[s]["region"] == region}
            free = sum(r["free"] for s, r in self.room.items() if self.sites[s]["region"] == region and self.sites[s]["kind"] in ("partner", "metro") and s not in dark)
            if sum(self.room[s]["peak"] for s in dark) > free:
                found.append(("room", "The rest of the region cannot carry this site's traffic."))
        return found

    def safe_window(self, c, others):
        """The earliest start, on the half hour, at which no timing or overlap problem is left."""
        length, first = c["t1"] - c["t0"], self.cfg["minutes"] + (self.rules["notice_days"] if self.sites[c["site_id"]]["kind"] == "partner" else 2) * DAY
        for t in range(first, self.cfg["minutes"] + self.rules["horizon_days"] * DAY, 30):
            moved = c | dict(t0=t, t1=t + length)
            problems = {k for k, _ in self.check(moved, [o for o in others if o is not c])}
            if not problems & TIMING:
                return t
        return None


def review(db, net, cfg, team, open_events, weak_groups, seed):
    rules = load_rules()
    # Only faults on the devices and links themselves count as being out of service.
    faults = {e["key"]: e["event_id"] for e in open_events if e["kind"] in ("external-link", "fabric-link", "device-down", "optic-fading", "connector", "fiber-cut")}
    requests, truth = simulate_requests(net, cfg, rules, faults, seed)
    gate, out = Gate(db, net, cfg, rules, team, faults, weak_groups), []
    for c in requests:
        issues = gate.check(c, requests)
        kinds = {k for k, _ in issues}
        # Later changes plan around windows already suggested, so two suggestions never collide.
        others = [o if not (s := next((x["safe"] for x in out if x["change_id"] == o["change_id"]), None)) else o | dict(t0=s, t1=s + o["t1"] - o["t0"])
                  for o in requests if o is not c]
        # When two changes clash, moving one of them is enough. The second keeps its time.
        keep = bool(kinds & TIMING) and not {k for k, _ in gate.check(c, others)} & TIMING
        safe = c["t0"] if keep else gate.safe_window(c, others) if kinds & TIMING else None
        out.append(dict(change_id=c["change_id"], kind=c["kind"], site_id=c["site_id"], targets=c["devices"] + c["links"], t0=c["t0"], t1=c["t1"], drained=c["drained"],
                        verdict="Stop" if kinds & set(STOP) else "Fix first" if kinds else "Approve",
                        issues=[dict(kind=k, reason=r) for k, r in issues], needs_window=bool(kinds & TIMING), safe=safe))
    found = {(x["change_id"], i["kind"]) for x in out for i in x["issues"]}
    return dict(changes=sorted(out, key=lambda x: (("Stop", "Fix first", "Approve").index(x["verdict"]), x["t0"])),
                score=dict(planted=len(truth), found=sum(t in found for t in truth)), faults=len(faults))
