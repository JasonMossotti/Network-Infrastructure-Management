"""Simulate the quarter, score the alerts, and build the site.

    python scripts/build.py                  build _site/ and refresh reports/results.json
    python scripts/build.py --check          fail if reports/results.json is out of date
    python scripts/build.py --robustness 60  also re-measure on 60 quarters the alerts were not tuned on (about 1 minute)
"""
import argparse
import json
import shutil
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from nim import alerts, capacity, changes, desk, events, reliability, repairs, score, team, website  # noqa: E402
from nim.model import BAD_LOT, BAD_SERVER, build_network, load_config  # noqa: E402
from nim.simulate import simulate  # noqa: E402
from nim.store import build_store  # noqa: E402

LAB = ROOT / "reports" / "lab.json"          # recorded by lab/run.py on real routers
RESULTS, ROBUST = ROOT / "reports" / "results.json", ROOT / "reports" / "robustness.json"
CATALOGS = ("current", "proposed")


def measure(cfg, sim, db):
    end, res, runs = sim["end"], {}, {}
    for name in CATALOGS:
        catalog = alerts.load_catalog(name)
        runs[name] = score.classify(db, alerts.run_catalog(db, catalog, end))
        res[name] = score.summarize(db, catalog, runs[name], end)
    live = runs["proposed"]
    res["active"] = [{k: i[k] for k in ("alert", "key", "site_id", "priority", "fired")} for i in live if i["cleared"] is None]
    counts = {}
    for i in live:
        if i["fired"] >= end - 28 * 1440:
            counts[i["site_id"]] = counts.get(i["site_id"], 0) + 1
    res["site_alerts"] = counts
    res["reliability"] = dict(groups=reliability.part_groups(db, end), repeats=reliability.repeat_repairs(db))
    grouped, checks = events.group(db, live, alerts.load_catalog("proposed")), repairs.check_reports(db, end)
    pipeline = repairs.pipeline(db, end, checks)
    res["events"] = dict(score=events.score(db, grouped), open=desk.open_events(db, grouped, pipeline, end), story=desk.story(db, grouped, checks, end))
    res["repairs"] = dict(pipeline=pipeline, check_score=repairs.score_checks(db, checks), disputed=sum(c == "disputed" for c in checks.values()),
                          stages=repairs.stage_times(db, checks), returns=repairs.returns(db, end))
    res["field"] = dict(quality=repairs.field_quality(db, checks), demand=repairs.demand(db, end))
    res["team"] = team.review(cfg, grouped, sim["seed"])
    res["weekly"] = team.weekly(db, cfg, grouped, checks, res["team"].pop("uncovered_by_week"))
    weak = {g["group"] for g in res["reliability"]["groups"] if g["flagged"]}
    people = team.load_team(cfg)
    res["changes"] = changes.review(db, sim["net"], cfg, people, res["events"]["open"], weak, sim["seed"])
    today = (cfg["start"] + timedelta(minutes=end, hours=people["team_time"])).date()
    res["capacity"] = capacity.review(db, cfg, sim["seed"], today) | dict(today=today.isoformat())
    return res


def robustness(cfg, net, n):
    per = {c: [] for c in CATALOGS}
    optic = memory = false = 0
    total, people = Counter(), team.load_team(cfg)
    roster = team.Roster(people)
    for seed in range(1, n + 1):
        sim = simulate(cfg, seed=seed, net=net)
        db = build_store(sim)
        for c in CATALOGS:
            catalog = alerts.load_catalog(c)
            run = score.classify(db, alerts.run_catalog(db, catalog, sim["end"]))
            per[c].append(score.summarize(db, catalog, run, sim["end"]))
        desk_events = events.group(db, run, catalog)      # the proposed catalog is the last one
        weak = {r["kind"] for r in team.runbook_review(team.simulate_log(people, roster, desk_events, seed)) if r["flagged"]}
        grouped = events.score(db, desk_events)
        grouped.pop("by_kind")
        checks = repairs.check_reports(db, sim["end"])
        inside, forecasts = repairs.backtest(db, sim["end"])
        late = {q["worked_by"] for q in repairs.field_quality(db, checks) if q["late_flag"]}
        total.update(grouped | repairs.score_checks(db, checks) | dict(
            inside=inside, forecasts=forecasts, late_found="Contract field technician" in late, late_false=len(late - {"Contract field technician"}),
            runbook_found=team.WEAK_RUNBOOK in weak, runbook_false=len(weak - {team.WEAK_RUNBOOK})))
        flagged = {(g["part"], g["group"]) for g in reliability.part_groups(db, sim["end"]) if g["flagged"]}
        open_now = desk.open_events(db, desk_events, repairs.pipeline(db, sim["end"], checks), sim["end"])
        gate = changes.review(db, net, cfg, people, open_now, {g for _, g in flagged}, seed)["score"]
        limits = capacity.score_forecast(db, capacity.forecast(db))
        total.update({f"gate_{k}": v for k, v in gate.items()} | {f"limit_{k}": v for k, v in limits.items()})
        planted = {("optic", BAD_LOT), ("memory module", BAD_SERVER)}
        optic, memory = optic + (("optic", BAD_LOT) in flagged), memory + (("memory module", BAD_SERVER) in flagged)
        false += len(flagged - planted)
        db.close()

    def spread(values):
        return dict(median=round(median(values), 1), min=min(values), max=max(values))
    out = dict(quarters=n, faults=sum(s["faults"] for s in per["current"]),
               reliability=dict(optic_found=optic, memory_found=memory, false_flags=false),
               events=dict(events=total["events"], mixed=total["mixed"], right_cause=round(total["right_cause"] / total["real"], 4),
                           one_event=round(total["faults_in_one_event"] / total["faults_alerted"], 4)),
               repairs={k: total[k] for k in ("reports", "wrong_reports", "caught", "wrongly_disputed")},
               field={k: total[k] for k in ("inside", "forecasts", "late_found", "late_false")},
               team={k: total[k] for k in ("runbook_found", "runbook_false")},
               changes={k: total[f"gate_{k}"] for k in ("planted", "found")},
               capacity={k: total[f"limit_{k}"] for k in ("real", "found", "false")})
    for c in CATALOGS:
        out[c] = dict(pages_per_week=spread([s["pages_per_week"] for s in per[c]]),
                      needless_share=spread([round(s["needless_share"] * 100, 1) for s in per[c]]),
                      found_share=round(sum(s["faults_found"] for s in per[c]) / out["faults"], 4))
    return out


def schema(db):
    lines = []
    for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'truth_%'").fetchall():
        lines.append(f"{name}: " + ", ".join(r[1] for r in db.execute(f"PRAGMA table_info({name})")))
    return "\n".join(lines)


def dump(x):
    return json.dumps(x, indent=1, sort_keys=True) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "_site")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--robustness", type=int, metavar="N")
    args = ap.parse_args()

    cfg = load_config()
    net = build_network(cfg)
    if args.robustness:
        ROBUST.parent.mkdir(exist_ok=True)
        ROBUST.write_text(dump(robustness(cfg, net, args.robustness)), encoding="utf-8", newline="\n")
    sim = simulate(cfg, net=net)
    if args.check:
        fresh = dump(measure(cfg, sim, build_store(sim)))
        if fresh != RESULTS.read_text(encoding="utf-8"):
            sys.exit("reports/results.json is out of date. Run: python scripts/build.py")
        print("reports/results.json is current")
        return
    if args.out.exists():
        shutil.rmtree(args.out)
    args.out.mkdir(parents=True)
    db = build_store(sim, str(args.out / "nim.sqlite"))
    res = measure(cfg, sim, db)
    RESULTS.parent.mkdir(exist_ok=True)
    RESULTS.write_text(dump(res), encoding="utf-8", newline="\n")
    res["robustness"] = json.loads(ROBUST.read_text(encoding="utf-8"))
    res["lab"], topology = json.loads(LAB.read_text(encoding="utf-8")), changes.Topology(net)
    for site, r in res["lab"]["sites"].items():
        for t in r["tests"]:
            t["same"] = sorted(topology.unreached(site, set(t["out"]))) == t["lost"]
    res["schema"] = schema(db)
    res["network"] = dict(sites=net["sites"], counts={k: len(v) for k, v in net.items()})
    db.close()
    website.write_site(cfg, res, args.out)
    print(f"Built {args.out}")


if __name__ == "__main__":
    main()
