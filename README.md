# Network Infrastructure Management

**An operations desk for a 24x7 team that maintains a global edge network, mostly through other people's hands.**

[Live demo](https://jasonmossotti.github.io/Network-Infrastructure-Management/)

> Portfolio demonstration. All data, parties, sites, and people are synthetic and fictional. Not affiliated with, or based on internal information from, any real company.

## In 30 seconds

A network with many small sites has few of its own people in the buildings. When a router, optic, or server fails, the team diagnoses it remotely, and someone else does the repair. The manager needs to know which alerts matter, who has the next step, whether the fix held, and which parts keep failing.

This demo simulates 13 weeks of that network: 72 sites, 390 network devices, 1,052 links, and 2,545 servers. Real faults are planted among harmless events, so every claim can be scored against a known answer.

| | Current alerts | Proposed alerts |
|---|---|---|
| Pages a week | 151.4 | 9.2 |
| Pages with nothing to fix | 76% | 39% |
| Faults found, of 262 | 223 | 261 |

The price: most urgent faults page a few minutes later, and memory leaks are noticed later. On 60 other simulated quarters that were not used to set the limits, the proposed alerts paged a median of 9.5 times a week and found 99.2% of faults. The faults are simulated, so this tests the method. A real network would need limits set from its own history.

## Pages

| Page | The question it answers | Status |
|---|---|---|
| Overview | What needs the manager's attention? | Built |
| Alert workbench | Which alerts find real faults, and which only make noise? Includes a SQL lab that runs in the browser. | Built |
| Fleet reliability | Which parts fail more than their peers, and which repairs did not hold? | Built |
| Event desk | Which alerts are one fault, who owns it, and what is the next runbook step? | Phase 2 |
| Repair pipeline | Where is every repair and vendor return, and did the fix hold? | Phase 2 |
| Field operations | Which technician visits are due, by region and time zone? | Phase 2 |
| Team development, Weekly review | Is every shift covered, and what should we train next? | Phase 3 |
| Change gate, Site readiness | Does planned work overlap or remove the last redundant path? Is a site ready to open or close? | Phase 4 |
| Live adapters | Read-only connections to real monitoring sources | Phase 5 |

## How it works

- **Alerts are SQL.** Each alert in [alerts/](alerts) is a query plus timing rules, and each proposed one states its reason. The alert engine is [src/nim/alerts.py](src/nim/alerts.py).
- **The answer key is separate.** Planted faults are in `truth_` tables. Alerts may not read them, and the loader rejects any that try.
- **Alerts cannot see the future.** A test cuts the data in half and requires the same alerts up to that point.
- **The browser runs the same engine.** A test compares the JavaScript and Python engines on every alert.
- **Part problems need evidence.** A part is marked only when its failure count would be very unlikely at the rate of its peers.

## Run it

Python 3.11 or later. The build uses only the standard library.

```
python scripts/build.py
python -m http.server -d _site
```

Tests need `pip install pytest`, then `pytest`. The engine comparison also needs Node.js.

## Third-party software

[sql.js](https://github.com/sql-js/sql.js) (MIT) is in `vendor/sqljs`.
