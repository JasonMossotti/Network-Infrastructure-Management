"""The change gate, the capacity forecast, spares, and site plans."""
import json
from datetime import date
from pathlib import Path

import pytest

from nim import capacity, changes, team

RESULTS = json.loads((Path(__file__).resolve().parents[1] / "reports" / "results.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def gate_review(db, net, cfg, sim):
    return changes.review(db, net, cfg, team.load_team(cfg), RESULTS["events"]["open"], {"SR-2431", "SRV-B1"}, sim["seed"])


def reaches_outside(net, site, out):
    """A second, slower way to find devices that still work: spread outwards until nothing changes."""
    links = [x for x in net["links"] if x["site_id"] == site and x["role"] != "backbone" and not {x["link_id"], x["device_id"], x["far_end"]} & out]
    good = {x["device_id"] for x in links if x["role"] != "fabric"}
    while True:
        more = {e for x in links if x["role"] == "fabric" and {x["device_id"], x["far_end"]} & good for e in (x["device_id"], x["far_end"])} | good
        if more == good:
            return good
        good = more


def test_approved_changes_leave_every_device_connected(net, gate_review):
    """Checked with separate code, with all overlapping changes out at the same time."""
    rows = gate_review["changes"]
    site_of = {d["device_id"]: d["site_id"] for d in net["devices"]}
    approved = [c for c in rows if c["verdict"] == "Approve"]
    assert approved
    for c in approved:
        if c["drained"]:
            continue
        out = {t for o in rows if o["t0"] < c["t1"] and c["t0"] < o["t1"] for t in o["targets"]}
        normal = {d["device_id"] for d in net["devices"] if site_of[d["device_id"]] == c["site_id"] and d["role"] not in ("backbone", "optical")}
        assert normal - out == reaches_outside(net, c["site_id"], out) - out, c["change_id"]


def test_the_gate_finds_the_planted_problems(gate_review):
    assert gate_review["score"]["found"] == gate_review["score"]["planted"] >= 9


def test_verdicts_follow_the_issues(gate_review):
    for c in gate_review["changes"]:
        kinds = {i["kind"] for i in c["issues"]}
        assert kinds <= set(changes.ISSUE)
        assert c["verdict"] == ("Stop" if kinds & set(changes.STOP) else "Fix first" if kinds else "Approve")


def test_a_suggested_start_solves_the_timing_problem(db, net, cfg, gate_review):
    rules = changes.load_rules()
    faults = {e["key"]: e["event_id"] for e in RESULTS["events"]["open"] if e["kind"] in ("external-link", "optic-fading", "connector")}
    gate = changes.Gate(db, net, cfg, rules, team.load_team(cfg), faults, set())
    moved = [c for c in gate_review["changes"] if c["safe"] is not None]
    assert moved
    for c in moved:
        request = dict(site_id=c["site_id"], devices=[t for t in c["targets"] if not t.startswith("L")], links=[t for t in c["targets"] if t.startswith("L")],
                       t0=c["safe"], t1=c["safe"] + c["t1"] - c["t0"], drained=c["drained"], kind=c["kind"], version=None, lot=None, rollback=True)
        assert not {k for k, _ in gate.check(request, [])} & changes.TIMING


def test_only_one_of_two_clashing_changes_moves(gate_review):
    by_id = {c["change_id"]: c for c in gate_review["changes"]}
    assert by_id["C003"]["safe"] != by_id["C003"]["t0"] and by_id["C004"]["safe"] == by_id["C004"]["t0"]


def test_suggested_starts_do_not_collide(gate_review):
    by_site = {}
    for c in gate_review["changes"]:
        if c["safe"] is not None:
            by_site.setdefault(c["site_id"], []).append((c["safe"], c["safe"] + c["t1"] - c["t0"]))
    for spans in by_site.values():
        spans.sort()
        assert all(b[0] - a[1] >= 12 * 60 for a, b in zip(spans, spans[1:]))


def test_line_fit():
    assert capacity.fit([1, 2, 3, 4]) == pytest.approx((4, 1))


def test_forecast_finds_the_fast_growers(db):
    s = capacity.score_forecast(db, capacity.forecast(db))
    assert s["real"] > 3 and s["found"] >= 0.8 * s["real"] and s["false"] <= 2


def test_spares_cover_demand_19_times_in_20():
    assert capacity.enough(0) == 0
    assert capacity.enough(1.0) == 3       # P(X <= 3) = 0.981, P(X <= 2) = 0.920
    assert capacity.enough(5.0) == 9       # P(X <= 9) = 0.968, P(X <= 8) = 0.932


def test_a_done_step_is_disputed_when_traffic_disagrees(db):
    plans = {p["site_id"]: p for p in capacity.site_plans(db, date(2026, 11, 30))}
    assert [s["state"] for s in plans["AM-P12"]["steps"]][:2] == ["done", "disputed"]
    assert plans["AM-P12"]["verdict"] == "At risk" and plans["EU-P17"]["verdict"] == "On plan"
