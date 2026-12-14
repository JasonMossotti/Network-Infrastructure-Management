"""Simulate a quarter: telemetry as state intervals, planned work, repairs, and the hidden fault list.

Telemetry is stored the way on-change streaming telemetry is: one row per state, valid from minute t0 to
minute t1. A fault or a harmless event changes some attributes of some entities for a while.
"""
from __future__ import annotations

import random
from bisect import bisect_right
from collections import defaultdict

from .capacity import simulate_capacity
from .fieldwork import DAYTIME, is_daytime, simulate_fieldwork
from .model import BAD_LOT, BAD_SERVER, build_network

HOUR, DAY = 60, 1440
PARTS = {"optic_degrade": "optic", "psu_fail": "power supply", "fan_fail": "fan", "device_crash": "router or switch",
         "server_dead": "server board", "server_disk": "disk", "server_memory": "memory module", "gpu_fault": "GPU"}


class Timeline:
    """Attributes of one entity over time: a base that steps at `cuts`, plus overlays."""

    def __init__(self, end, cuts, base):
        self.end, self.cuts, self.base, self.over = end, cuts, base, []

    def add(self, t0, t1, fn, step=None):
        t0, t1 = max(0, int(t0)), int(t1)
        if t1 > t0 and t0 < self.end:
            self.over.append((t0, t1, fn, step))

    def rows(self):
        marks = set(self.cuts)
        for t0, t1, _, step in self.over:
            marks.update((t0, t1))
            if step:
                marks.update(range(t0, t1, step))
        marks = sorted(m for m in marks if m < self.end)
        out = []
        for i, t in enumerate(marks):
            vals = dict(self.base[bisect_right(self.cuts, t) - 1])
            for t0, t1, fn, _ in self.over:
                if t0 <= t < t1:
                    fn(vals, t, t0, t1)
            nxt = marks[i + 1] if i + 1 < len(marks) else self.end
            if out and out[-1][2] == vals:
                out[-1][1] = nxt
            else:
                out.append([t, nxt, vals])
        return out


def _set(**kw):
    def fn(v, *_):
        v.update(kw)
    return fn


def simulate(cfg: dict, seed: int | None = None, net: dict | None = None) -> dict:
    net = net or build_network(cfg)
    seed = cfg["period"]["seed"] if seed is None else seed
    end = cfg["minutes"]
    # Each layer has its own random stream, so adding to one never changes another.
    streams = {k: random.Random(f"{seed}:{k}") for k in ("base", "faults", "decoys", "work", "repairs", "hours")}
    b = streams["base"]

    dev, link, bgp, srv, site = {}, {}, {}, {}, {}
    for d in net["devices"]:
        cuts = [0] + [k * DAY + b.randint(-200, 200) for k in range(1, end // DAY)]
        cpu, mem, inlet = b.uniform(18, 42), b.uniform(38, 62), b.uniform(21.5, 25.5)
        dev[d["device_id"]] = Timeline(end, cuts, [dict(
            reachable=1, cpu_pct=round(cpu + b.uniform(-6, 6)), mem_pct=round(mem + b.uniform(-3, 3)),
            inlet_c=round(inlet + b.uniform(-1, 1), 1), psu_failed=0, fan_failed=0) for _ in cuts])
    for lk in net["links"]:
        cuts = [0] + [k * 2 * DAY + b.randint(-400, 400) for k in range(1, end // (2 * DAY))]
        link[lk["link_id"]] = Timeline(end, cuts, [dict(
            oper_up=1, rx_dbm=round(lk["rx_install_dbm"] + b.uniform(-0.5, 0.4), 1), crc_per_min=0) for _ in cuts])
    for s in net["sessions"]:
        bgp[s["session_id"]] = Timeline(end, [0], [dict(established=1)])
    for s in net["servers"]:
        srv[s["server_id"]] = Timeline(end, [0], [dict(reachable=1, disk_errors=0, memory_errors=0, gpu_errors=0)])
    for s in net["sites"]:
        site[s["site_id"]] = Timeline(end, [0], [dict(probe_ok=1)])

    keys_of = (("devices", "device_id"), ("links", "link_id"), ("sessions", "session_id"), ("servers", "server_id"),
               ("sites", "site_id"))
    by_site = defaultdict(lambda: defaultdict(list))
    site_of = {}
    for kind, key in keys_of:
        for x in net[kind]:
            by_site[x["site_id"]][kind].append(x[key])
            site_of[x[key]] = x["site_id"]
    dev_links, dev_bgp, link_bgp = defaultdict(list), defaultdict(list), defaultdict(list)
    for lk in net["links"]:
        dev_links[lk["device_id"]].append(lk["link_id"])
        if lk["far_end"] in dev:
            dev_links[lk["far_end"]].append(lk["link_id"])
    for s in net["sessions"]:
        dev_bgp[s["device_id"]].append(s["session_id"])
        link_bgp[s["link_id"]].append(s["session_id"])
    links_by_id = {x["link_id"]: x for x in net["links"]}
    server_model = {x["server_id"]: x["model"] for x in net["servers"]}
    device_model = {x["device_id"]: x["model"] for x in net["devices"]}
    hands = {x["site_id"]: x["hands"] for x in net["sites"]}

    down_link, down_bgp, unreachable = _set(oper_up=0, rx_dbm=-40.0), _set(established=0), _set(reachable=0)

    def take_down_device(d, t0, t1):
        dev[d].add(t0, t1, unreachable)
        keys = [d]
        for lk in dev_links[d]:
            link[lk].add(t0, t1, down_link)
            keys.append(lk)
        for s in dev_bgp[d]:
            bgp[s].add(t0, t1 + 3, down_bgp)
            keys.append(s)
        return keys

    faults, effects, repairs = [], [], []
    f, r = streams["faults"], streams["repairs"]
    busy = set()          # one unrelated fault per target keeps the answer key unambiguous

    site_info = {x["site_id"]: x for x in net["sites"]}
    hours = streams["hours"]

    def hands_on(target, t1):
        """Where hands-on staff work in the day, a repair that would end at night waits for the next day shift."""
        s = site_info[site_of[target]]
        if s["kind"] not in DAYTIME or is_daytime(t1, s["utc_offset"]):
            return t1
        local = (t1 + s["utc_offset"] * HOUR) % DAY
        return t1 + (9 * HOUR - local) % DAY + hours.randint(0, 8 * HOUR)

    def record_repair(kind, target, where, t0, t1):
        if target in links_by_id:
            model, lot = links_by_id[target]["optic_model"], links_by_id[target]["optic_lot"]
        else:
            model, lot = server_model.get(target) or device_model[target], None
        # Slow faults are noticed part way through; the rest within a couple of hours.
        opened = int(t0 + (r.uniform(0.3, 0.7) * (t1 - t0) if kind == "optic_degrade" else r.uniform(5, min(90, (t1 - t0) / 2))))
        if opened < end:
            repairs.append(dict(repair_id=None, entity=target, site_id=where, part=PARTS[kind],
                                model=model, lot=lot, opened=opened, closed=t1 if t1 < end else None,
                                worked_by=hands[where], fixed_at=t1))

    def apply_fault(kind, target, t0, repeat_of=None):
        t0 = int(t0)
        keys = [target]
        if kind == "optic_degrade":
            t1, drop = hands_on(target, int(t0 + f.uniform(4, 16) * DAY)), f.uniform(4.5, 9)

            def fade(v, t, a, z):
                lost = drop * (t - a) / (z - a)
                v["rx_dbm"] = round(v["rx_dbm"] - lost, 1)
                if lost > 3.8:
                    v["crc_per_min"] = round((lost - 3.8) * 28) + 4
            link[target].add(t0, t1, fade, step=6 * HOUR)
        elif kind == "connector_dirty":
            t1, drop, crc = int(t0 + f.uniform(8, 70) * HOUR), f.uniform(3, 6), f.randint(14, 220)

            def dirty(v, *_):
                v["rx_dbm"] = round(v["rx_dbm"] - drop, 1)
                v["crc_per_min"] = crc
            link[target].add(t0, t1, dirty)
        elif kind == "link_outage":
            t1 = int(t0 + f.uniform(1, 14) * HOUR)
            link[target].add(t0, t1, down_link)
            for s in link_bgp[target]:
                bgp[s].add(t0 + 1, t1 + 2, down_bgp)
                keys.append(s)
        elif kind == "fiber_cut":
            t1 = int(t0 + f.uniform(5, 30) * HOUR)
            keys = [x["link_id"] for x in net["links"] if x["shared_path"] == target]
            for k in keys:
                link[k].add(t0, t1, down_link)
        elif kind in ("psu_fail", "fan_fail"):
            t1 = hands_on(target, int(t0 + f.uniform(12, 110) * HOUR))
            dev[target].add(t0, t1, _set(**{kind.split("_")[0] + "_failed": 1}))
        elif kind == "device_crash":
            t1 = hands_on(target, int(t0 + f.uniform(1, 10) * HOUR))
            keys = take_down_device(target, t0, t1)
        elif kind == "memory_leak":
            t1 = int(t0 + f.uniform(4, 11) * DAY)

            def leak(v, t, a, z):
                v["mem_pct"] = round(v["mem_pct"] + (97 - v["mem_pct"]) * (t - a) / (z - a))
            dev[target].add(t0, t1, leak, step=4 * HOUR)
        elif kind == "bgp_fault":
            t1 = int(t0 + f.uniform(0.6, 9) * HOUR)
            bgp[target].add(t0, t1, down_bgp)
        elif kind == "site_isolated":
            t1 = int(t0 + f.uniform(1, 9) * HOUR)
            site[target].add(t0, t1, _set(probe_ok=0))
            for d in by_site[target]["devices"]:
                keys += take_down_device(d, t0, t1)
            for s in by_site[target]["servers"]:
                srv[s].add(t0, t1, unreachable)
                keys.append(s)
        elif kind == "cooling_fault":
            t1, rise = int(t0 + f.uniform(3, 14) * HOUR), f.uniform(15, 20)
            keys = list(by_site[target]["devices"])

            def warm(v, t, a, z):
                v["inlet_c"] = round(v["inlet_c"] + min(1, (t - a + 15) / 60) * rise, 1)
            for k in keys:
                dev[k].add(t0, t1, warm, step=30)
        elif kind == "server_dead":
            t1 = hands_on(target, int(t0 + f.uniform(8, 140) * HOUR))
            srv[target].add(t0, t1, unreachable)
        else:
            t1 = hands_on(target, int(t0 + f.uniform(10, 150) * HOUR))
            attr = {"server_disk": "disk_errors", "server_memory": "memory_errors", "gpu_fault": "gpu_errors"}[kind]
            srv[target].add(t0, t1, _set(**{attr: f.randint(12, 90)}))
        fid = f"F{len(faults) + 1:03d}"
        where = links_by_id[keys[0]]["site_id"] if kind == "fiber_cut" else site_of[target]
        faults.append(dict(fault_id=fid, kind=kind, target=target, site_id=where, t0=t0, t1=t1, repeat_of=repeat_of))
        effects.extend((fid, k) for k in dict.fromkeys(keys))
        if kind in PARTS:
            record_repair(kind, target, where, t0, t1)
        return fid, t1

    def choose(kind, pool):
        if kind == "optic_degrade":
            w = [cfg["bad_parts"]["optic_lot"] if links_by_id[k]["optic_lot"] == BAD_LOT else 1.0 for k in pool]
        elif kind == "server_memory":
            w = [cfg["bad_parts"]["server_memory"] if server_model[k] == BAD_SERVER else 1.0 for k in pool]
        else:
            return f.choice(pool)
        return f.choices(pool, weights=w)[0]

    all_links, all_devices, all_servers = list(link), list(dev), list(srv)
    pools = dict(
        optic_degrade=all_links, connector_dirty=all_links,
        link_outage=[x["link_id"] for x in net["links"] if x["role"] in ("host_uplink", "peering", "transit")],
        fiber_cut=sorted({x["shared_path"] for x in net["links"] if x["shared_path"]}),
        psu_fail=all_devices, fan_fail=all_devices, memory_leak=all_devices, bgp_fault=list(bgp),
        device_crash=[x["device_id"] for x in net["devices"] if x["role"] != "optical"],
        site_isolated=[x["site_id"] for x in net["sites"] if x["kind"] == "partner"],
        cooling_fault=[x["site_id"] for x in net["sites"]],
        server_dead=all_servers, server_disk=all_servers, server_memory=all_servers,
        gpu_fault=[k for k, m in server_model.items() if m == "SRV-G8"])
    for kind, n in cfg["faults"].items():
        for _ in range(n):
            target = choose(kind, pools[kind])
            while target in busy:
                target = choose(kind, pools[kind])
            busy.add(target)
            fid, t1 = apply_fault(kind, target, f.uniform(HOUR, end - 2 * HOUR))
            if kind in PARTS and f.random() < cfg["repeat"]["chance"]:
                again = t1 + f.uniform(2, 25) * DAY
                if again < end - 2 * HOUR:
                    apply_fault(kind, target, again, repeat_of=fid)

    repairs.sort(key=lambda x: x["opened"])
    for i, x in enumerate(repairs):
        x["repair_id"] = f"R{i + 1:04d}"
    truth_repairs = [dict(repair_id=x["repair_id"], fixed_at=x.pop("fixed_at")) for x in repairs]

    # Planned work: announced windows, at night local time, when equipment really does go away for a while.
    w, work, n_ = streams["work"], [], cfg["decoys"]
    for i in range(n_["planned_work"]):
        s = w.choice(net["sites"])
        t0 = w.randrange(1, end // DAY - 1) * DAY + (w.choice([1, 2, 3]) - s["utc_offset"]) % 24 * HOUR
        t1 = t0 + w.choice([120, 180, 240])
        work.append(dict(work_id=f"W{i + 1:03d}", site_id=s["site_id"], t0=t0, t1=t1, summary=w.choice(
            ["Router software upgrade", "Switch replacement", "Power feed work by the building"])))
        for d in w.sample(by_site[s["site_id"]]["devices"], 2):
            a = t0 + w.randint(5, 40)
            take_down_device(d, a, a + w.randint(9, 45))

    # Harmless events. Durations have long tails, so no waiting time separates them cleanly from real faults.
    q = streams["decoys"]

    def lasts(typical):
        return max(1, round(q.expovariate(1 / typical)))

    def when():
        return q.uniform(0, end - DAY)

    for _ in range(n_["link_blip"]):
        k, t = q.choice(all_links), when()
        link[k].add(t, t + lasts(2), down_link)
    for _ in range(n_["management_gap"]):
        k, t = q.choice(all_devices), when()
        dev[k].add(t, t + lasts(3), unreachable)
    for _ in range(n_["bgp_reset"]):
        k, t = q.choice(pools["bgp_fault"]), when()
        bgp[k].add(t, t + lasts(4), down_bgp)
    for _ in range(n_["cpu_spike"]):
        k, t = q.choice(all_devices), when()
        dev[k].add(t, t + q.randint(6, 45), _set(cpu_pct=q.randint(81, 97)))
    for _ in range(n_["memory_spike"]):
        k, t = q.choice(all_devices), when()
        dev[k].add(t, t + q.randint(30, 400), _set(mem_pct=min(96, 74 + lasts(5))))
    for _ in range(n_["warm_afternoon"]):
        s, t, up = q.choice(pools["cooling_fault"]), when(), 4 + q.expovariate(1 / 3)

        def warmer(v, *_, up=up):
            v["inlet_c"] = round(v["inlet_c"] + up, 1)
        for k in by_site[s]["devices"]:
            dev[k].add(t, t + 240, warmer)
    for _ in range(n_["crc_burst"]):
        k, t = q.choice(all_links), when()
        link[k].add(t, t + lasts(6), _set(crc_per_min=q.randint(1, 40)))

    sim = dict(net=net, end=end, seed=seed, faults=faults, effects=effects, repairs=repairs, work=work,
               truth_repairs=truth_repairs,
               state=dict(device_state=("device_id", dev), link_state=("link_id", link), bgp_state=("session_id", bgp),
                          server_state=("server_id", srv), site_state=("site_id", site)))
    field = simulate_fieldwork(sim)
    for x in repairs:
        x["accepted"] = field["accepted"][x["repair_id"]]
    sim["capacity"], sim["truth_capacity"] = simulate_capacity(sim)
    return sim | dict(visits=field["visits"], returns=field["returns"], truth_visits=field["truth_visits"])
