# Network Infrastructure Management

**An operations desk for a 24x7 team that maintains a global edge network, mostly through other people's hands.**

> Portfolio demonstration. All data, parties, sites, and people are synthetic and fictional. Not affiliated with, or based on internal information from, any real company.

**Status: design stage.** Nothing here runs yet. This page describes what is planned.

## The problem

A network with many small sites has few of its own people in the buildings. When a router, optic, or server fails, the maintenance team diagnoses it remotely. The repair then depends on a data center, a carrier, a host network, or a field technician. The manager needs to know which alerts matter, who has the next step on every repair, whether the fix held, and what the team should learn from it.

## Planned pages

| Page | The question it answers |
|---|---|
| Overview | What needs the manager's attention this shift? |
| Alert workbench | Which alerts find real faults early, and which only make noise? |
| Event desk | Which alerts are one fault, who owns it, and what is the next runbook step? |
| Repair pipeline | Where is every open repair, who has the next step, and did the fix hold? |
| Change gate | Does planned work overlap, or remove the last redundant path? |
| Team development | Do we have the skills on every shift, and what should we train next? |
| Weekly review | What do we raise with partners and leadership? |

## Principles

- **Alerts are SQL** that anyone can read, run, and test.
- **Repairs are verified against telemetry** before they close.
- **Detection is measured** on synthetic months the code was not tuned on.
- **Adapters are read-only**, so real sources could replace the synthetic ones without the project being able to change a device.
- **Skills data supports coaching.** It never ranks people.
