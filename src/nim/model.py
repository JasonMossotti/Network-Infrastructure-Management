"""Build the fictional network: sites, devices, links, BGP sessions, servers."""
from __future__ import annotations

import random
import tomllib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

REGIONS = [("AM", "Americas", -6), ("EU", "Europe", 1), ("AP", "Asia Pacific", 8)]
KIND_LETTER = {"partner": "P", "metro": "M", "compute": "C", "gpu": "G"}
KIND_LABEL = {"partner": "Partner-hosted", "metro": "Metro", "compute": "Compute region", "gpu": "GPU region"}
# Who does the hands-on work at each kind of site.
HANDS = {"partner": "Host network staff", "metro": "Contract field technician",
         "compute": "Data center remote hands", "gpu": "Data center remote hands"}

ROUTERS = [("RTR-200", 0.6), ("RTR-400", 0.4)]
SWITCHES = [("SW-32", 0.7), ("SW-64", 0.3)]
SERVERS = [("SRV-A1", 0.45), ("SRV-A2", 0.33), ("SRV-B1", 0.22)]
LOTS = [2418, 2422, 2427, 2431, 2436, 2440, 2445, 2451]
# model, light level at install (dBm): long-reach parts run darker than short-reach parts
OPTICS = {"fabric": ("OPT-100-SR", -2.5), "host_uplink": ("OPT-100-LR", -4.5), "peering": ("OPT-100-LR", -4.5),
          "transit": ("OPT-100-LR", -4.5), "backbone": ("OPT-400-ZR", -7.2)}
BAD_LOT = "SR-2431"
BAD_SERVER = "SRV-B1"


def load_config(path: Path | None = None) -> dict:
    with open(path or ROOT / "config" / "network.toml", "rb") as f:
        cfg = tomllib.load(f)
    start = datetime.fromisoformat(cfg["period"]["start"].replace("Z", "+00:00"))
    cfg["start"] = start.astimezone(timezone.utc)
    cfg["minutes"] = cfg["period"]["weeks"] * 7 * 1440
    return cfg


def _pick(rng: random.Random, weighted):
    x, total = rng.random(), 0.0
    for name, w in weighted:
        total += w
        if x < total:
            return name
    return weighted[-1][0]


def build_network(cfg: dict) -> dict:
    """The network is fixed by its own seed, so every simulated quarter runs on the same network."""
    rng = random.Random("network-1")
    sites, devices, links, sessions, servers = [], [], [], [], []

    def add_device(site, role, n):
        fixed = {"backbone": "RTR-800", "optical": "OTN-8", "spine": "SW-64"}
        model = fixed.get(role) or _pick(rng, ROUTERS if role in ("router", "border") else SWITCHES)
        d = dict(device_id=f"{site['site_id']}-{role[:3]}{n:02d}", site_id=site["site_id"], role=role, model=model)
        devices.append(d)
        return d["device_id"]

    def add_link(site, role, a, far, shared_path=None):
        model, base = OPTICS[role]
        lk = dict(link_id=f"L{len(links) + 1:04d}", site_id=site["site_id"], role=role, device_id=a, far_end=far,
                  optic_model=model, optic_lot=f"{model.split('-')[2]}-{rng.choice(LOTS)}",
                  rx_install_dbm=round(base + rng.uniform(-0.9, 0.9), 1), shared_path=shared_path)
        links.append(lk)
        return lk["link_id"]

    def add_session(site, device, link, kind):
        sessions.append(dict(session_id=f"B{len(sessions) + 1:04d}", site_id=site["site_id"], device_id=device,
                             link_id=link, peer_kind=kind))

    for kind in ("partner", "metro", "compute", "gpu"):
        for i in range(cfg["sites"][kind]):
            code, region, offset = REGIONS[i % 3]
            n = sum(1 for s in sites if s["kind"] == kind and s["region"] == region) + 1
            site = dict(site_id=f"{code}-{KIND_LETTER[kind]}{n:02d}", kind=kind, region=region, utc_offset=offset,
                        hands=HANDS[kind])
            sites.append(site)
            if kind == "partner":
                r, sw = add_device(site, "router", 1), add_device(site, "switch", 1)
                for _ in range(2):
                    add_session(site, r, add_link(site, "host_uplink", r, "host network"), "host network")
                add_link(site, "fabric", r, sw)
            elif kind == "metro":
                rs = [add_device(site, "router", k) for k in (1, 2)]
                sws = [add_device(site, "switch", k) for k in (1, 2, 3, 4)]
                for r in rs:
                    for sw in sws:
                        add_link(site, "fabric", r, sw)
                    for _ in range(2):
                        add_session(site, r, add_link(site, "peering", r, "peer"), "peer")
                    add_session(site, r, add_link(site, "transit", r, "transit provider"), "transit")
            else:
                spines, leaves = (4, 18) if kind == "compute" else (8, 32)
                bs = [add_device(site, "border", k) for k in (1, 2)]
                sp = [add_device(site, "spine", k) for k in range(1, spines + 1)]
                lv = [add_device(site, "leaf", k) for k in range(1, leaves + 1)]
                for s in sp:
                    for leaf in lv:
                        add_link(site, "fabric", s, leaf)
                for b in bs:
                    for _ in range(2):
                        add_session(site, b, add_link(site, "transit", b, "transit provider"), "transit")
            lo, hi = cfg["servers"][kind]
            for k in range(rng.randint(lo, hi)):
                servers.append(dict(server_id=f"{site['site_id']}-s{k + 1:03d}", site_id=site["site_id"],
                                    model="SRV-G8" if kind == "gpu" else _pick(rng, SERVERS)))

    hubs = [s for s in sites if s["kind"] == "metro"][: cfg["backbone"]["hubs"]]
    routers = {h["site_id"]: [add_device(h, "backbone", k) for k in (1, 2)] for h in hubs}
    for h in hubs:
        for k in (1, 2):
            add_device(h, "optical", k)
    for c in range(cfg["backbone"]["circuits"]):
        a, b = hubs[c % len(hubs)], hubs[(c + 1 + c // len(hubs)) % len(hubs)]
        far = routers[b["site_id"]][c % 2]
        add_link(a, "backbone", routers[a["site_id"]][c % 2], far, f"PATH-{c % cfg['backbone']['shared_paths'] + 1}")
    # Every border router connects to every spine, so a region stays up when any one of them is out.
    role = {d["device_id"]: d["role"] for d in devices}
    for site in (s for s in sites if s["kind"] in ("compute", "gpu")):
        mine = [d["device_id"] for d in devices if d["site_id"] == site["site_id"]]
        for b in (d for d in mine if role[d] == "border"):
            for s in (d for d in mine if role[d] == "spine"):
                add_link(site, "fabric", b, s)
    return dict(sites=sites, devices=devices, links=links, sessions=sessions, servers=servers)
