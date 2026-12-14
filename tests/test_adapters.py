"""The read-only adapters, against a small stand-in for NetBox and Prometheus, and the recorded lab run."""
import json
import re
import sys
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from nim import adapters, alerts, changes

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import live  # noqa: E402

START = datetime(2026, 12, 1, tzinfo=timezone.utc)


def slug(x):
    return {"slug": x, "name": x}


def interface(device, name):
    return {"object_type": "dcim.interface", "object": {"name": name, "device": {"name": device}}}


def circuit(cid):
    return {"object_type": "circuits.circuittermination", "object": {"circuit": {"cid": cid}, "term_side": "A"}}


OPTIC = {"optic_model": "OPT-100-LR", "optic_lot": "LR-2440", "rx_install_dbm": -4.5, "shared_path": None}
NETBOX = {
    "/api/dcim/sites/": [dict(name="P1", group=slug("partner-hosted"), region=slug("Europe"), time_zone=None), dict(name="HQ", group=None, region=None, time_zone="UTC")],
    "/api/dcim/devices/": [dict(name=n, site={"name": "P1"}, status={"value": s}, role=slug(r), device_type={"model": m}) for n, s, r, m in (
        ("r1", "active", "edge-router", "RTR-200"), ("sw1", "active", "access-switch", "SW-32"), ("srv1", "failed", "server", "SRV-A1"),
        ("next", "planned", "edge-router", "RTR-400"), ("cam", "active", "camera", "CAM-1"))],
    "/api/circuits/circuits/": [dict(cid="CID-1", type=slug("host-uplink")), dict(cid="CID-2", type=slug("host-uplink"))],
    "/api/dcim/cables/": [
        dict(id=1, label="", a_terminations=[interface("r1", "et0")], b_terminations=[circuit("CID-1")], custom_fields=OPTIC),
        dict(id=2, label="up2", a_terminations=[circuit("CID-2")], b_terminations=[interface("r1", "et1")], custom_fields=OPTIC),
        dict(id=3, label="f1", a_terminations=[interface("r1", "et2")], b_terminations=[interface("sw1", "et0")], custom_fields={}),
        dict(id=4, label="power", a_terminations=[{"object_type": "dcim.powerport", "object": {}}], b_terminations=[], custom_fields={})],
}


def series(minute):
    """What Prometheus would say at each minute: et0 down from 10 to 40, et1 fading from 30, no session data at 50 to 54."""
    yield "up{job", {"device": "r1"}, 1
    yield "up{job", {"device": "sw1"}, 1
    for port in ("et0", "et1", "et2"):
        yield "interface_oper_up", {"device": "r1", "interface": port}, int(not (port == "et0" and 10 <= minute < 40))
    yield "interface_oper_up", {"device": "r1", "interface": "mgmt"}, 1
    yield "interface_optic", {"device": "r1", "interface": "et1"}, -4.5 if minute < 30 else -8.5
    if not 50 <= minute < 55:
        yield "bgp_session", {"device": "r1", "interface": "et0"}, int(not 10 <= minute < 41)


@pytest.fixture()
def server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url, q = urlsplit(self.path), {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
            seen.append((self.command, url.path, self.headers.get("Authorization")))
            if url.path == "/moved/api/dcim/sites/":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/")
                self.end_headers()
                return
            if url.path in NETBOX:
                at = int(q["offset"])
                body = dict(count=len(NETBOX[url.path]), next="http://wrong.example/", results=NETBOX[url.path][at:at + 2])      # pages of two
            else:
                found, t, step = {}, float(q["start"]), float(q["step"])
                while t <= float(q["end"]):
                    for name, labels, value in series((t - START.timestamp()) / 60):
                        if name in q["query"]:
                            found.setdefault(json.dumps(labels), []).append([t, str(value)])
                    t += step
                body = dict(status="success", data=dict(resultType="matrix", result=[dict(metric=json.loads(k), values=v) for k, v in found.items()]))
            data = json.dumps(body).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

        do_POST = do_PUT = do_PATCH = do_DELETE = do_GET

        def log_message(self, *args):
            pass
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{http.server_port}", seen
    http.shutdown()


NOTICE = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:n1@example.com
SEQUENCE:{seq}
DTSTART;VALUE=DATE-TIME:20261201T00{start}00Z
DTEND:20261201T010000Z
SUMMARY:Splicing in
  the street
X-MAINTNOTE-MAINTENANCE-ID;X-MAINTNOTE-PRECEDENCE=PRIMARY:WO-1
X-MAINTNOTE-OBJECT-ID;ALTREP="https://example.org/x?id=1":CID-1
X-MAINTNOTE-IMPACT:{impact}
X-MAINTNOTE-STATUS:{status}
END:VEVENT
END:VCALENDAR
"""


def notice(seq=0, start="05", impact="OUTAGE", status="CONFIRMED"):
    return NOTICE.format(seq=seq, start=start, impact=impact, status=status).replace("\n", "\r\n")


@pytest.fixture()
def run(server, tmp_path):
    import tomllib
    cfg = tomllib.loads((ROOT / "config" / "live.toml").read_text(encoding="utf-8"))
    cfg["netbox"]["url"] = cfg["prometheus"]["url"] = server[0]
    cfg["notices"]["folder"] = str(tmp_path)

    def go(*notices):
        for i, text in enumerate(notices):
            (tmp_path / f"{i}.ics").write_text(text, encoding="utf-8", newline="")
        return live.load(cfg, START, START + timedelta(hours=2), {"NIM_NETBOX_TOKEN": "nbt_k.secret", "NIM_PROMETHEUS_TOKEN": "t"})
    return go


def pages(db):
    return {(i["alert"], i["key"], i["fired"]) for i in alerts.run_catalog(db, alerts.load_catalog("proposed"), 120)}


def test_live_tables_match_the_simulated_ones(db):
    for table, columns in adapters.SCHEMA.items():
        assert [r[1] for r in db.execute(f"PRAGMA table_info({table})")] == columns.split(), table


def test_the_same_alerts_run_on_live_data(run):
    db, problems = run()
    assert pages(db) == {("external-link-down", "cable-1", 15), ("light-falling", "up2", 90)}
    assert db.execute("SELECT device_id, role FROM devices ORDER BY 1").fetchall() == [("r1", "router"), ("sw1", "switch")]
    assert db.execute("SELECT link_id, role, device_id, far_end FROM links ORDER BY 1").fetchall() == [
        ("cable-1", "host_uplink", "r1", "CID-1"), ("f1", "fabric", "r1", "sw1"), ("up2", "host_uplink", "r1", "CID-2")]
    text = "\n".join(problems)
    for expected in ("HQ: site group is not mapped", "cam: role camera is not mapped", "f1: no light level at install", "P1: time zone missing",
                     "link_state: 1 series match nothing in the inventory, such as r1 mgmt", "bgp_state: 2 of 2 have missing data"):
        assert expected in text


def test_missing_data_is_a_gap_and_not_health(run):
    db, _ = run()
    rows = db.execute("SELECT t0, t1, established FROM bgp_state WHERE session_id = 'bgp-cable-1' ORDER BY t0").fetchall()
    assert rows == [(0, 10, 1), (10, 41, 0), (41, 50, 1), (55, 120, 1)]


def test_alerts_without_data_are_named(run):
    db, _ = run()
    blind = adapters.blind_alerts(db, alerts.load_catalog("proposed"))
    assert "cpu_pct" not in blind.get("external-link-down", []) and "external-link-down" not in blind
    assert blind["site-dark"] == ["probe_ok"] and blind["memory-climbing"] == ["mem_pct"]


def test_a_confirmed_notice_quiets_its_site(run):
    assert ("external-link-down", "cable-1", 15) not in pages(run(notice())[0])


@pytest.mark.parametrize("texts", [[notice(status="TENTATIVE")], [notice(impact="NO-IMPACT")], [notice(seq=2, status="CANCELLED"), notice(seq=1)]])
def test_a_notice_that_does_not_apply_quiets_nothing(run, texts):
    db, problems = run(*texts)
    assert ("external-link-down", "cable-1", 15) in pages(db)
    assert any("WO-1" in p and "quiets nothing" in p for p in problems)


def test_a_moved_notice_replaces_the_first():
    work, _ = adapters.read_notices([notice(0, "05"), notice(1, "30")], {"CID-1": "P1"}, START)
    assert work == [dict(work_id="WO-1", site_id="P1", t0=30, t1=60, summary="Splicing in the street")]


def test_adapters_only_read(run, server):
    run()
    assert {m for m, _, _ in server[1]} == {"GET"}
    assert {a for _, p, a in server[1] if p in NETBOX} == {"Bearer nbt_k.secret"}
    code = (ROOT / "src" / "nim" / "adapters.py").read_text(encoding="utf-8")
    assert re.findall(r'method="(\w+)"', code) == ["GET"] and code.count(".open(") == 1 and "data=" not in code


def test_tokens_do_not_travel_in_the_clear_or_to_another_host(server):
    with pytest.raises(ValueError):
        adapters.http_get("http://netbox.example.com/api/", token="x")
    with pytest.raises(Exception, match="302"):
        adapters.netbox_list(server[0] + "/moved", "dcim/sites", "x")


def test_frr_output():
    summary = json.dumps({"ipv4Unicast": {"routerId": "10.0.0.1", "peers": {"L0001": {"state": "Established"}, "L0002": {"state": "Idle (Admin)"}}}})
    assert adapters.frr_sessions(summary) == {"L0001": 1, "L0002": 0}
    ports = json.dumps({"a": {"administrativeStatus": "up", "operationalStatus": "down"}, "b": {"administrativeStatus": "up", "operationalStatus": "up"},
                        "c": {"administrativeStatus": "down"}})
    assert adapters.frr_ports(ports) == {"a": 0, "b": 1, "c": 0}


def test_the_gate_agrees_with_the_recorded_routers(net):
    """reports/lab.json holds what real routers did. The gate must still name the same devices."""
    lab, topology = json.loads((ROOT / "reports" / "lab.json").read_text(encoding="utf-8")), changes.Topology(net)
    tests = [(s, t) for s, r in lab["sites"].items() for t in r["tests"]]
    assert len(tests) > 100 and sum(bool(t["lost"]) for _, t in tests) > 20
    for site, t in tests:
        assert sorted(topology.unreached(site, set(t["out"]))) == t["lost"], (site, t["out"])


def test_the_recorded_drill_paged_for_the_faults_only():
    d = json.loads((ROOT / "reports" / "lab.json").read_text(encoding="utf-8"))["drill"]
    assert sorted((f["alert"], f["key"]) for f in d["fired"]) == sorted((b["alert"], b["key"]) for b in d["broken"] if b["alert"])
    assert len(d["without_notice"]) == len(d["fired"]) + 1
