# Network Infrastructure Management

**An operations desk for a 24x7 team that maintains a global edge network, mostly through other people's hands.**

[Live demo](https://jasonmossotti.github.io/Network-Infrastructure-Management/)

> Portfolio demonstration. All data, parties, sites, and people are synthetic and fictional. Not affiliated with, or based on internal information from, any real company.

## In 30 seconds

A network with many small sites has few of its own people in the buildings. When a router, optic, or server fails, the team diagnoses it remotely, and someone else does the repair. The manager needs to know which alerts matter, who has the next step, whether the fix held, and which parts keep failing.

This demo simulates 13 weeks of that network: 72 sites, 390 network devices, 1,108 links, and 2,545 servers. Real faults are planted among harmless events, so every claim can be scored against a known answer.

| | Current alerts | Proposed alerts |
|---|---|---|
| Pages a week | 153.8 | 9.2 |
| Pages with nothing to fix | 76% | 38% |
| Faults found, of 262 | 223 | 261 |

The price: most urgent faults page a few minutes later, and memory leaks are noticed later. On 60 other simulated quarters that were not used to set the limits, the proposed alerts paged a median of 9.3 times a week and found 99.2% of faults. The faults are simulated, so this tests the method. A real network would need limits set from its own history.

## Pages

| Page | The question it answers | Status |
|---|---|---|
| Overview | What needs the manager's attention? | Built |
| Alert workbench | Which alerts find real faults, and which only make noise? Includes a SQL lab that runs in the browser. | Built |
| Event desk | Which alerts are one fault, who owns it, and what is the next runbook step? | Built |
| Repair pipeline | Where is every repair and vendor return, and did the fix hold? | Built |
| Field operations | Are visits on time, is the work right the first time, and how many visits are coming? | Built |
| Fleet reliability | Which parts fail more than their peers, and which repairs did not hold? | Built |
| Team development | Does every shift have the skills it needs, what should we train first, and which runbooks need work? | Built |
| Handoff and review | What does the next shift need, and what do we raise with partners, vendors and leadership? | Built |
| Change gate | Would a planned change cut off a site, overlap other work, or bring in a known defect? When is a safer time? | Built |
| Capacity and site readiness | Which sites run out of traffic or power first, which spares are short, and is a site ready to open or close? | Built |
| Live data | Would this work on a real network? What has run on real router software, and what has not? | Built |

## How it works

- **Alerts are SQL.** Each alert in [alerts/](alerts) is a query plus timing rules, and each proposed one states its reason. The alert engine is [src/nim/alerts.py](src/nim/alerts.py).
- **The answer key is separate.** Planted faults are in `truth_` tables. Alerts may not read them, and the loader rejects any that try.
- **Alerts cannot see the future.** A test cuts the data in half and requires the same alerts up to that point.
- **One fault becomes one event.** [src/nim/events.py](src/nim/events.py) groups alerts by equipment, topology and shared fiber path, and [runbooks/](runbooks) holds the steps for each kind of event.
- **Repairs are checked against telemetry.** A "fixed" report must be followed by 24 healthy hours. A disputed report means the records do not agree, not that someone was dishonest.
- **Skills plan cover and never rank people.** The team in [config/team.toml](config/team.toml) is fictional. Results show skill levels and gaps, with no counts of any individual's work, and a test enforces that.
- **Changes are tested on the network map.** [src/nim/changes.py](src/nim/changes.py) takes the equipment out of the map, along with overlapping work and open faults, and checks that every site can still reach the outside.
- **The gate is checked on real routers.** [lab/run.py](lab/run.py) builds three of the sites from FRR routers in GitHub Actions, breaks them, and compares which devices go dark with what the gate says. The same lab feeds live telemetry to the unchanged alerts.
- **Live connections only read.** [src/nim/adapters.py](src/nim/adapters.py) reads NetBox, Prometheus and carrier notices into the same tables the simulator fills. The NetBox reader has only been tested against a stand-in server.
- **The browser runs the same engine.** A test compares the JavaScript and Python engines on every alert.
- **Part problems need evidence.** A part is marked only when its failure count would be very unlikely at the rate of its peers.

## Run it

Python 3.11 or later. The build uses only the standard library.

```
python scripts/build.py
python -m http.server -d _site
```

Tests need `pip install pytest`, then `pytest`. The engine comparison also needs Node.js.

To try it on your own data, edit [config/live.toml](config/live.toml), set `NIM_NETBOX_TOKEN` and `NIM_PROMETHEUS_TOKEN` to read-only tokens, and run `python scripts/live.py`. It covers the alerts. Repairs, visits and staffing have no live reader yet.

The routing lab needs Linux, Docker and sudo, and takes about 15 minutes: `python lab/run.py`.

## Third-party software

[sql.js](https://github.com/sql-js/sql.js) (MIT) is in `vendor/sqljs`. The routing lab downloads [FRR](https://frrouting.org) and [Prometheus](https://prometheus.io) when it runs.
