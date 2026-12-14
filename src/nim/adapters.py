"""Read real sources into the same tables the simulator fills, so the alerts run on them unchanged.

Sources: NetBox for inventory, Prometheus for telemetry, iCalendar notices for planned work, and FRR routers.
Everything here only reads. `http_get` is the only function that opens a connection, and it can only send GET.
Anything a source does not say is reported in `problems`. It is never guessed, and never counted as healthy.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .model import HANDS

SCHEMA = {
    "sites": "site_id kind region utc_offset hands",
    "devices": "device_id site_id role model",
    "links": "link_id site_id role device_id far_end optic_model optic_lot rx_install_dbm shared_path",
    "bgp_sessions": "session_id site_id device_id link_id peer_kind",
    "servers": "server_id site_id model",
    "device_state": "device_id t0 t1 reachable cpu_pct mem_pct inlet_c psu_failed fan_failed",
    "link_state": "link_id t0 t1 oper_up rx_dbm crc_per_min",
    "bgp_state": "session_id t0 t1 established",
    "server_state": "server_id t0 t1 reachable disk_errors memory_errors gpu_errors",
    "site_state": "site_id t0 t1 probe_ok",
    "planned_work": "work_id site_id t0 t1 summary",
}
MAX_POINTS = 10_000          # Prometheus refuses a range query with more than 11,000 points a series


# ---- Connections ----

class _NoRedirect(HTTPRedirectHandler):
    """A redirect could carry the token to another host, so it is an error."""

    def redirect_request(self, *args):
        return None


def http_get(url, params=None, token=None):
    parts = urlsplit(url)
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError(f"{parts.hostname}: only https is allowed, except on this machine")
    headers = {"Accept": "application/json", "User-Agent": "nim-read-only"}
    if token:
        headers["Authorization"] = token
    request = Request(url + ("?" + urlencode(params) if params else ""), headers=headers, method="GET")
    with build_opener(_NoRedirect).open(request, timeout=30) as reply:
        return json.load(reply)


# ---- Inventory: NetBox ----

def netbox_list(url, path, token):
    """Every object from a NetBox list, page by page. Asks by offset and ignores the `next` link, which names its own host."""
    if token:
        token = f"Bearer {token}" if token.startswith("nbt_") else f"Token {token}"
    out = []
    while True:
        page = http_get(f"{url.rstrip('/')}/api/{path}/", dict(limit=200, offset=len(out)), token)
        out += page["results"]
        if not page["results"] or len(out) >= page["count"]:
            return out


def _offset(zone, at, problems, site):
    if zone:
        try:
            return at.astimezone(ZoneInfo(zone)).utcoffset().total_seconds() / 3600
        except ZoneInfoNotFoundError:
            pass
    problems.append(f"{site}: time zone {zone or 'missing'}, so UTC is used")
    return 0


def read_netbox(cfg, token, at):
    """Sites, devices, links and sessions. `ports` maps (device, interface) to a link and `circuits` maps a circuit to its site."""
    url, problems = cfg["url"], []
    sites, devices, servers, links, sessions, ports, circuits = [], [], [], [], [], {}, {}
    for s in netbox_list(url, "dcim/sites", token):
        kind = cfg["site_kinds"].get((s.get("group") or {}).get("slug"))
        if not kind:
            problems.append(f"{s['name']}: site group is not mapped, so the site is left out")
            continue
        sites.append(dict(site_id=s["name"], kind=kind, region=(s.get("region") or {}).get("name"),
                          utc_offset=_offset(s.get("time_zone"), at, problems, s["name"]), hands=HANDS[kind]))
    known, role_of = {s["site_id"] for s in sites}, {}
    for d in netbox_list(url, "dcim/devices", token):
        if d["site"]["name"] not in known or d["status"]["value"] in ("planned", "inventory", "decommissioning"):
            continue
        role = cfg["device_roles"].get(d["role"]["slug"])
        if not role:
            problems.append(f"{d['name']}: role {d['role']['slug']} is not mapped, so the device is left out")
        elif role == "server":
            servers.append(dict(server_id=d["name"], site_id=d["site"]["name"], model=d["device_type"]["model"]))
        else:
            role_of[d["name"]] = (role, d["site"]["name"])
            devices.append(dict(device_id=d["name"], site_id=d["site"]["name"], role=role, model=d["device_type"]["model"]))
    circuit_type = {c["cid"]: c["type"]["slug"] for c in netbox_list(url, "circuits/circuits", token)}
    for c in netbox_list(url, "dcim/cables", token):
        ends = c["a_terminations"] + c["b_terminations"]
        near = [(e["object"]["device"]["name"], e["object"]["name"]) for e in ends if e["object_type"] == "dcim.interface" and e["object"]["device"]["name"] in role_of]
        cid = next((e["object"]["circuit"]["cid"] for e in ends if e["object_type"] == "circuits.circuittermination"), None)
        link, extra = c["label"] or f"cable-{c['id']}", c.get("custom_fields") or {}
        if len(near) == 2:
            role, far = "backbone" if all(role_of[d][0] == "backbone" for d, _ in near) else "fabric", near[1][0]
        elif len(near) == 1 and cid:
            role, far = cfg["circuit_types"].get(circuit_type[cid]), cid
        else:
            continue                                            # a power, console or server cable
        if not role:
            problems.append(f"{link}: circuit type {circuit_type[cid]} is not mapped, so the link is left out")
            continue
        device, site = near[0][0], role_of[near[0][0]][1]
        if extra.get("rx_install_dbm") is None:
            problems.append(f"{link}: no light level at install, so fading cannot be judged")
        links.append(dict(link_id=link, site_id=site, role=role, device_id=device, far_end=far, optic_model=extra.get("optic_model"),
                          optic_lot=extra.get("optic_lot"), rx_install_dbm=extra.get("rx_install_dbm"), shared_path=extra.get("shared_path")))
        ports.update({end: link for end in near})
        if cid:
            circuits[cid] = site
            if role != "backbone":
                sessions.append(dict(session_id=f"bgp-{link}", site_id=site, device_id=device, link_id=link, peer_kind=role))
    return dict(sites=sites, devices=devices, links=links, sessions=sessions, servers=servers, ports=ports, circuits=circuits, problems=problems)


# ---- Telemetry: Prometheus ----

def query_range(url, query, start, end, step, token=None):
    """Yields (labels, {sample number: value})."""
    for first in range(0, int((end - start) // step) + 1, MAX_POINTS):
        a = start + first * step
        reply = http_get(f"{url.rstrip('/')}/api/v1/query_range", dict(query=query, start=a, end=min(end, a + (MAX_POINTS - 1) * step), step=step),
                         f"Bearer {token}" if token else None)
        if reply["status"] != "success":
            raise RuntimeError(reply.get("error", "Prometheus refused the query"))
        for series in reply["data"]["result"]:
            yield series["metric"], {round((float(t) - start) / step): float(v) for t, v in series["values"] if v != "NaN"}


def minutes_of(sample, step):
    m = sample * step / 60
    return int(m) if m == int(m) else round(m, 3)


def to_intervals(samples, attrs, last, step):
    """Turns {attribute: {sample: value}} into one row for each state. A sample with no data at all leaves a gap."""
    rows, gaps = [], 0
    for k in range(last):
        values = {a: samples.get(a, {}).get(k) for a in attrs}
        if all(v is None for v in values.values()):
            gaps += 1
            continue
        values = {a: int(v) if v is not None and v == int(v) else v for a, v in values.items()}
        t0, t1 = minutes_of(k, step), minutes_of(k + 1, step)
        if rows and rows[-1][1] == t0 and rows[-1][2] == values:
            rows[-1][1] = t1
        else:
            rows.append([t0, t1, values])
    return rows, gaps


def read_prometheus(cfg, entities, start, end, token=None):
    """State tables for the entities. `entities` is {table: {label values: key}}; `start` and `end` are UTC datetimes."""
    step, t0 = cfg["step_seconds"], start.timestamp()
    last = int((end.timestamp() - t0) // step)
    state, problems = {}, []
    for table, keys in entities.items():
        key_name, *_ = SCHEMA[table].split()
        attrs, spec = SCHEMA[table].split()[3:], cfg["tables"].get(table)
        state[table] = []
        if not spec:
            continue
        samples, unknown = defaultdict(lambda: defaultdict(dict)), set()
        for attr, query in spec["queries"].items():
            for labels, values in query_range(cfg["url"], query, t0, end.timestamp(), step, token):
                name = tuple(labels.get(x, "") for x in spec["labels"])
                if name in keys:
                    samples[keys[name]][attr].update(values)
                else:
                    unknown.add(name)
        if unknown:
            problems.append(f"{table}: {len(unknown)} series match nothing in the inventory, such as {' '.join(sorted(unknown)[0])}")
        holes = []
        for key in sorted(set(keys.values())):
            rows, gaps = to_intervals(samples[key], attrs, last, step)
            if gaps:
                holes.append(f"{key} for {gaps} of {last} samples")
            state[table] += [{key_name: key, "t0": a, "t1": b, **v} for a, b, v in rows]
        if holes:
            problems.append(f"{table}: {len(holes)} of {len(set(keys.values()))} have missing data, such as {holes[0]}")
    return state, problems


# ---- Planned work: iCalendar notices with the industry's X-MAINTNOTE fields ----

def _ical_time(params, value):
    if value.endswith("Z"):
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    zone = re.search(r"TZID=([^;:]+)", params)
    if not zone:
        raise ValueError("the notice has a time with no time zone")
    return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=ZoneInfo(zone[1].strip('"'))).astimezone(timezone.utc)


def read_notices(texts, site_of, start):
    """Planned work from calendar notices. `site_of` maps a circuit or link to its site.

    The newest version of a notice wins. Only work that is confirmed, and that can affect service, quiets alerts."""
    latest, problems = {}, []
    for text in texts:
        for block in re.findall(r"BEGIN:VEVENT\s(.*?)END:VEVENT", re.sub(r"\r?\n[ \t]", "", text), re.S):
            fields = defaultdict(list)
            for line in block.splitlines():
                m = re.match(r"([\w-]+)((?:;[\w-]+=(?:\"[^\"]*\"|[^;:\"]*))*):(.*)", line)
                if m:
                    fields[m[1].upper()].append((m[2], m[3].strip()))
            one = {k: v[0][1] for k, v in fields.items()}
            uid, number = one["UID"], int(one.get("SEQUENCE", 0))
            if uid not in latest or number >= latest[uid][0]:
                latest[uid] = (number, fields, one)
    work = []
    for uid, (_, fields, one) in sorted(latest.items()):
        name, status = one.get("X-MAINTNOTE-MAINTENANCE-ID", uid), one.get("X-MAINTNOTE-STATUS", "").upper()
        if status not in ("CONFIRMED", "IN-PROCESS", "COMPLETED") or one.get("X-MAINTNOTE-IMPACT", "").upper() == "NO-IMPACT":
            problems.append(f"{name}: {status.lower() or 'no status'}, impact {one.get('X-MAINTNOTE-IMPACT', 'not given').lower()}, so it quiets nothing")
            continue
        try:
            t0, t1 = ((_ical_time(*fields[k][0]) - start).total_seconds() / 60 for k in ("DTSTART", "DTEND"))
        except (ValueError, ZoneInfoNotFoundError) as e:
            problems.append(f"{name}: {e}, so it quiets nothing")
            continue
        objects = [v for _, v in fields["X-MAINTNOTE-OBJECT-ID"]]
        problems += [f"{name}: {o} is not in the inventory" for o in objects if o not in site_of]
        for site in sorted({site_of[o] for o in objects if o in site_of}):
            work.append(dict(work_id=name, site_id=site, t0=round(t0, 3), t1=round(t1, 3), summary=one.get("SUMMARY", "")))
    return work, problems


# ---- Routers: FRR, from the JSON that `vtysh` prints ----

def frr_sessions(text):
    """`show bgp summary json` as {interface or address: 1 if established}."""
    peers = {}
    for family in json.loads(text).values():
        if isinstance(family, dict):
            peers.update({name: int(p["state"] == "Established") for name, p in family.get("peers", {}).items()})
    return peers


def frr_ports(text):
    """`show interface json` as {interface: 1 if up}."""
    return {name: int(p["administrativeStatus"] == "up" and p.get("operationalStatus", "up") == "up") for name, p in json.loads(text).items()}


# ---- Store ----

def live_store(inventory, state, work):
    db = sqlite3.connect(":memory:")
    rows = {t: inventory[k] for t, k in (("sites", "sites"), ("devices", "devices"), ("links", "links"), ("bgp_sessions", "sessions"), ("servers", "servers"))}
    for table, columns in SCHEMA.items():
        cols = columns.split()
        db.execute(f"CREATE TABLE {table} ({', '.join(cols)})")
        data = work if table == "planned_work" else rows.get(table, state.get(table, []))
        db.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(cols))})", [tuple(r[c] for c in cols) for r in data])
    db.commit()
    return db


def blind_alerts(db, catalog):
    """Alerts that can never fire, because a measurement they use has no data. Silence from these means nothing."""
    empty = defaultdict(set)
    for table, columns in SCHEMA.items():
        if table.endswith("_state"):
            for col in columns.split()[3:]:
                if not db.execute(f"SELECT COUNT({col}) FROM {table}").fetchone()[0]:
                    empty[table].add(col)
    out = {}
    for a in catalog:
        source = re.search(r"FROM (\w+_state)", a["sql"])[1]
        missing = sorted(c for c in empty[source] if re.search(rf"\bs\.{c}\b|(?<!\.)\b{c}\b", a["sql"]))
        if missing:
            out[a["id"]] = missing
    return out
