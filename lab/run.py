"""Build four sites from real FRR routers, break them, and compare what happens with what the code says.

Each device is a container, each link is a virtual cable, and one more router at each site plays the outside world.
Every device runs BGP with each neighbor, so a device is cut off only when no path is left.

    Part 1  takes equipment out of service at three sites and asks which devices the outside can still reach.
            The change gate must name exactly the same devices.
    Part 2  breaks two more sites for real minutes. The routers feed Prometheus, the read-only adapter feeds the
            store, and the unmodified alerts must page for the two faults and for nothing else.

Needs Linux, Docker and sudo. GitHub Actions runs it: see .github/workflows/lab.yml.
"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from nim import adapters, alerts  # noqa: E402
from nim.changes import EXTERNAL, Topology  # noqa: E402
from nim.model import build_network, load_config  # noqa: E402

FRR, PROMETHEUS = "quay.io/frrouting/frr:10.7.1", "prom/prometheus:v3.17.0"
GATE_SITES = ("EU-P11", "EU-M01", "AM-C02")         # sites with planned changes on the Change gate page
DRILL_METRO, DRILL_PARTNER = "AP-M04", "AM-P03"
DRILL_MINUTES = 14

DAEMONS = 'bgpd=yes\nvtysh_enable=yes\nzebra_options="  -A 127.0.0.1 -s 90000000"\nbgpd_options="  -A 127.0.0.1"\nstaticd_options="-A 127.0.0.1"\n'


def scenarios(net, site, n, seed="lab-1"):
    """Sets of equipment to take out: each main item alone, planned work at the site, whole groups, then random mixes."""
    rng, topology = random.Random(f"{seed}:{site}"), Topology(net)
    role = topology.role
    core = [d for d in topology.devices[site] if role[d] != "leaf"]
    leaves = [d for d in topology.devices[site] if role[d] == "leaf"]
    external = [x["link_id"] for x in topology.links[site] if x["role"] in EXTERNAL]
    fabric = [x for x in topology.links[site] if x["role"] == "fabric"]
    out = [[x] for x in core + external]
    planned = json.loads((ROOT / "reports" / "results.json").read_text(encoding="utf-8"))["changes"]["changes"]
    mine = [c["targets"] for c in planned if c["site_id"] == site]
    out += mine + [a + b for a in mine for b in mine if a < b]
    out += [external, external[1:], [d for d in core if role[d] in ("router", "border")]]
    if leaves:
        spines = [d for d in core if role[d] == "spine"]
        out += [spines, spines[1:], [leaves[0]], [x["link_id"] for x in fabric if x["far_end"] == leaves[1]]]
    else:
        switch = next(d for d in core if role[d] == "switch")
        out += [[x["link_id"] for x in fabric if switch in (x["device_id"], x["far_end"])]]
    pool = core + external + [x["link_id"] for x in rng.sample(fabric, min(len(fabric), 8))]
    unique = {tuple(sorted(set(s))) for s in out}
    edge = external + [d for d in core if role[d] == "border"]
    for i in range(1000):
        if len(unique) >= n:
            break
        some = edge if leaves and i % 2 else pool           # at large sites, half of the mixes hit the way out
        unique.add(tuple(sorted(rng.sample(some, rng.randint(1, min(6, len(some)))))))
    return sorted(unique, key=lambda s: (len(s), s))


def sh(*args, check=True, timeout=60):
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(args)[:200]}: {(r.stderr or r.stdout).strip()[-500:]}")
    return r.stdout


class Site:
    """One site as running routers. Interfaces are named after the link they carry, at both ends."""

    def __init__(self, topology, site, number, folder):
        self.site, self.outside, self.folder = site, f"outside-{site}", folder
        self.links = topology.links[site]
        self.devices = list(topology.devices[site])
        names = [self.outside] + self.devices
        self.address = {d: f"10.77.{number}.{i + 1}" for i, d in enumerate(names)}
        self.asn = {d: 4200000000 + number * 1000 + i for i, d in enumerate(names)}
        self.ends = {x["link_id"]: (x["device_id"], self.outside if x["role"] in EXTERNAL else x["far_end"]) for x in self.links}
        self.ports = {d: [k for k, ends in self.ends.items() if d in ends] for d in names}

    def config(self, d):
        peers = "".join(f" neighbor {p} interface remote-as external\n neighbor {p} timers connect 1\n" for p in self.ports[d])
        return (f"frr defaults datacenter\nhostname {d}\n!\ninterface lo\n ip address {self.address[d]}/32\n!\n"
                f"router bgp {self.asn[d]}\n bgp router-id {self.address[d]}\n no bgp ebgp-requires-policy\n bgp bestpath as-path multipath-relax\n{peers}"
                f" address-family ipv4 unicast\n  network {self.address[d]}/32\n  maximum-paths 64\n exit-address-family\n!\n")

    def start(self):
        for d in self.ports:
            home = self.folder / d
            home.mkdir(parents=True)
            for name, text in (("daemons", DAEMONS), ("frr.conf", self.config(d)), ("vtysh.conf", "")):
                (home / name).write_text(text)
                (home / name).chmod(0o644)
            # The container waits for its cables before the router starts.
            sh("docker", "run", "-d", "--init", "--privileged", "--network", "none", "--name", d, "--hostname", d,
               "--sysctl", "net.ipv4.ip_forward=1", "--sysctl", "net.ipv6.conf.all.disable_ipv6=0", "--sysctl", "net.ipv6.conf.default.disable_ipv6=0",
               "--sysctl", "net.ipv6.conf.all.forwarding=1", "--sysctl", "net.ipv6.conf.default.accept_dad=0",
               "--sysctl", "net.ipv4.conf.all.rp_filter=0", "--sysctl", "net.ipv4.conf.default.rp_filter=0",
               "-v", f"{home}:/config:ro", "--entrypoint", "sh", FRR, "-c",
               "while [ ! -e /go ]; do sleep 0.2; done; cp /config/* /etc/frr/; chown frr:frr /etc/frr/*; exec /usr/lib/frr/docker-start")
        pid = {d: sh("docker", "inspect", "-f", "{{.State.Pid}}", d).strip() for d in self.ports}
        for k, (a, b) in self.ends.items():
            sh("sudo", "ip", "link", "add", k, "netns", pid[a], "type", "veth", "peer", "name", k, "netns", pid[b])
        for d in self.ports:
            self.set_ports(d, self.ports[d], "up")
            sh("docker", "exec", d, "touch", "/go")

    def set_ports(self, d, ports, state):
        sh("docker", "exec", d, "sh", "-c", "; ".join(f"ip link set {p} {state}" for p in ports))

    def switch(self, items, state):
        """Take items out of service, or bring them back. A device is out when all of its ports are down."""
        for x in items:
            if x in self.ends:
                self.set_ports(self.ends[x][0], [x], state)
            else:
                self.set_ports(x, self.ports[x], state)

    def reached(self):
        """The devices that answer a ping from the outside router."""
        ping = f"ping -c1 -W1 -I {self.address[self.outside]}"
        tests = " ".join(f"({ping} {ip} >/dev/null 2>&1 || {ping} {ip} >/dev/null 2>&1) && echo {d} &" for d, ip in self.address.items() if d != self.outside)
        return set(sh("docker", "exec", self.outside, "sh", "-c", f"{tests} wait").split())

    def wait_healthy(self, seconds=150):
        until = time.time() + seconds
        while (got := self.reached()) != set(self.devices):
            if time.time() > until:
                d = sorted(set(self.devices) - got)[0]
                seen = sh("docker", "exec", d, "vtysh", "-c", "show bgp summary", check=False)[-900:]
                raise RuntimeError(f"{self.site}: {d} did not become reachable. {seen} LOG {sh('docker', 'logs', d, check=False)[-500:]}")
            time.sleep(0.5)

    def lost(self, out, seconds=40):
        """Break things, wait until the answer stops changing, and name the working devices that went dark."""
        self.wait_healthy()
        self.switch(out, "down")
        time.sleep(3)
        until, last, same = time.time() + seconds, None, 0
        while same < 2 and time.time() < until:
            now = self.reached()
            same = same + 1 if now == last else 0
            last = now
            time.sleep(1)
        self.switch(out, "up")
        return sorted(set(self.devices) - set(out) - last)


def check_gate(site, topology, tests):
    rows = []
    for out in tests:
        lost = site.lost(out)
        expected = sorted(topology.unreached(site.site, set(out)))
        rows.append(dict(out=list(out), lost=lost))
        print(f"{site.site} {'same' if lost == expected else 'DIFFERENT, gate says ' + str(expected)}: out {list(out)}, lost {lost}", flush=True)
    return rows


# ---- Part 2 ----

class Exporter:
    """Publishes the state of the lab's routers in the Prometheus text format."""

    def __init__(self, sites):
        self.sites, self.text, self.running = sites, "", True
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = outer.text.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 9109), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.collect()
        threading.Thread(target=self.loop, daemon=True).start()

    def collect(self):
        devices = [(s, d) for s in self.sites for d in s.devices]

        def ask(command, read):
            def one(pair):
                try:
                    return read(sh("docker", "exec", pair[1], "vtysh", "-c", command, timeout=10))
                except (RuntimeError, ValueError, subprocess.TimeoutExpired):
                    return None
            return one
        with ThreadPoolExecutor(8) as pool:
            # Sessions are read before ports, so a session never looks down while its port still looks up.
            sessions = list(pool.map(ask("show bgp summary json", adapters.frr_sessions), devices))
            ports = list(pool.map(ask("show interface json", adapters.frr_ports), devices))
            probes = list(pool.map(lambda s: bool(s.reached()), self.sites))
        lines = [f'lab_site_up{{site="{s.site}"}} {int(ok)}' for s, ok in zip(self.sites, probes)]
        for (s, d), peers, ifs in zip(devices, sessions, ports):
            lines.append(f'lab_device_up{{device="{d}"}} {int(ifs is not None)}')
            external = [k for k in s.ports[d] if s.outside in s.ends[k]]
            mine = [k for k in s.ports[d] if s.ends[k][0] == d]
            lines += [f'lab_session_up{{device="{d}",interface="{k}"}} {peers[k]}' for k in external if peers and k in peers]
            lines += [f'lab_port_up{{device="{d}",interface="{k}"}} {ifs[k]}' for k in mine if ifs and k in ifs]
        self.text = "\n".join(lines) + "\n"

    def loop(self):
        while self.running:
            self.collect()
            time.sleep(1)


def notice(circuit, start, minutes):
    """A carrier's maintenance notice, in the standard calendar format."""
    def stamp(t):
        return t.strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//lab//notice//EN", "BEGIN:VEVENT", f"DTSTAMP:{stamp(start)}", f"DTSTART:{stamp(start)}",
             f"DTEND:{stamp(start + timedelta(minutes=minutes))}", "UID:lab-1@example.com", "SEQUENCE:1", "SUMMARY:Splicing on the host circuit",
             "X-MAINTNOTE-PROVIDER:example.com", "X-MAINTNOTE-ACCOUNT:lab", "X-MAINTNOTE-MAINTENANCE-ID:LAB-1", f"X-MAINTNOTE-OBJECT-ID:{circuit}",
             "X-MAINTNOTE-IMPACT:OUTAGE", "X-MAINTNOTE-STATUS:CONFIRMED", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"


def drill(net, metro, partner, folder):
    for s in (metro, partner):
        s.wait_healthy()
    Exporter([metro, partner])
    (folder / "prometheus.yml").write_text(
        "global: {scrape_interval: 5s}\nscrape_configs:\n  - job_name: lab\n    static_configs: [{targets: ['127.0.0.1:9109']}]\n")
    folder.chmod(0o755)
    sh("docker", "run", "-d", "--name", "prometheus", "--network", "host", "-v", f"{folder}/prometheus.yml:/etc/prometheus/prometheus.yml:ro", PROMETHEUS)
    time.sleep(40)
    start = datetime.now(timezone.utc).replace(microsecond=0)

    def until(minute):
        time.sleep(max(0, (start + timedelta(minutes=minute) - datetime.now(timezone.utc)).total_seconds()))
    external = [x for x in metro.links if x["role"] in EXTERNAL]
    cut = next(x["link_id"] for x in external if x["role"] == "transit")
    blip, session = [x["link_id"] for x in external if x["role"] == "peering" and x["link_id"] != cut][:2]
    planned = next(x["link_id"] for x in partner.links if x["role"] in EXTERNAL)
    until(1)
    metro.switch([cut, blip], "down")
    sh("docker", "exec", metro.outside, "vtysh", "-c", "configure terminal", "-c", f"router bgp {metro.asn[metro.outside]}", "-c", f"neighbor {session} shutdown")
    partner.switch([planned], "down")
    until(3)
    metro.switch([blip], "up")
    until(9)
    partner.switch([planned], "up")
    until(DRILL_MINUTES)

    with open(ROOT / "lab" / "telemetry.toml", "rb") as f:
        spec = tomllib.load(f)
    ids = {metro.site, partner.site}
    inventory = dict(sites=[s for s in net["sites"] if s["site_id"] in ids], servers=[],
                     devices=[d for d in net["devices"] if d["device_id"] in metro.devices + partner.devices], links=metro.links + partner.links)
    inventory["sessions"] = [s for s in net["sessions"] if s["site_id"] in ids]
    session_of = {s["link_id"]: s["session_id"] for s in inventory["sessions"]}
    port = {(x["device_id"], x["link_id"]): x["link_id"] for x in inventory["links"]}
    entities = dict(device_state={(d["device_id"],): d["device_id"] for d in inventory["devices"]}, link_state=port,
                    bgp_state={p: session_of[k] for p, k in port.items() if k in session_of}, site_state={(s,): s for s in ids})
    state, problems = adapters.read_prometheus(spec, entities, start, start + timedelta(minutes=DRILL_MINUTES))
    work, skipped = adapters.read_notices([notice(planned, start, 12)], {x["link_id"]: x["site_id"] for x in inventory["links"]}, start)
    catalog = alerts.load_catalog("proposed")

    def fired(work):
        db = adapters.live_store(inventory, state, work)
        return [dict(alert=i["alert"], key=i["key"], minute=round(i["fired"], 2)) for i in alerts.run_catalog(db, catalog, DRILL_MINUTES)], db
    got, db = fired(work)
    without, _ = fired([])
    broken = [dict(what="Transit link cut", key=cut, alert="external-link-down"), dict(what="BGP session stopped, link still up", key=session_of[session], alert="bgp-down"),
              dict(what="Peering link down for two minutes", key=blip, alert=None), dict(what="Host link down for eight minutes of announced work", key=planned, alert=None)]
    blind = adapters.blind_alerts(db, catalog)
    return dict(minutes=DRILL_MINUTES, broke_at=1, broken=broken, fired=got, without_notice=without, problems=problems + skipped,
                watched=len(catalog) - len(blind), alerts=len(catalog), sites=sorted(ids))


def drill_passed(d):
    key = [(f["alert"], f["key"]) for f in d["fired"]]
    return sorted(key) == sorted((b["alert"], b["key"]) for b in d["broken"] if b["alert"]) and len(d["without_notice"]) == len(key) + 1


def main():
    net = build_network(load_config())
    topology = Topology(net)
    folder = Path(tempfile.mkdtemp())
    sites = {s: Site(topology, s, i + 1, folder) for i, s in enumerate(GATE_SITES + (DRILL_METRO, DRILL_PARTNER))}
    for s in sites.values():
        s.start()
    print(f"{sum(len(s.ports) for s in sites.values())} routers started", flush=True)
    with ThreadPoolExecutor(4) as pool:
        gate = {s: pool.submit(check_gate, sites[s], topology, scenarios(net, s, 60)) for s in GATE_SITES}
        live = pool.submit(drill, net, sites[DRILL_METRO], sites[DRILL_PARTNER], folder)
        result = dict(routers=FRR.split("/")[-1], telemetry=PROMETHEUS.split("/")[-1], date=f"{datetime.now(timezone.utc):%Y-%m-%d}", run=os.environ.get("GITHUB_RUN_ID"),
                      sites={s: dict(devices=len(sites[s].devices), links=len(sites[s].links), tests=f.result()) for s, f in gate.items()}, drill=live.result())
    wrong = sum(t["lost"] != sorted(topology.unreached(s, set(t["out"]))) for s, r in result["sites"].items() for t in r["tests"])
    (ROOT / "reports" / "lab.json").write_text(json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(result["drill"], indent=1))
    total = sum(len(r["tests"]) for r in result["sites"].values())
    print(f"{total - wrong} of {total} outage tests agree with the change gate. Alert drill: {'passed' if drill_passed(result['drill']) else 'FAILED'}")
    return 1 if wrong or not drill_passed(result["drill"]) else 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    finally:
        if shutil.which("docker"):
            names = sh("docker", "ps", "-aq", "--filter", f"ancestor={FRR}", "--filter", f"ancestor={PROMETHEUS}").split()
            if names:
                sh("docker", "rm", "-f", *names, check=False, timeout=300)
    sys.exit(code)
