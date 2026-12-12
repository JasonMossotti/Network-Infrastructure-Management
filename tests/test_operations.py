"""Grouping alerts into events, checking repairs against telemetry, and the field figures."""
import sqlite3

import pytest

from nim import alerts, events, repairs, score


@pytest.fixture(scope="module")
def grouped(db, sim):
    catalog = alerts.load_catalog("proposed")
    return events.group(db, score.classify(db, alerts.run_catalog(db, catalog, sim["end"])), catalog)


@pytest.fixture(scope="module")
def checks(db, sim):
    return repairs.check_reports(db, sim["end"])


def test_every_alert_is_in_exactly_one_event(db, sim, grouped):
    total = len(alerts.run_catalog(db, alerts.load_catalog("proposed"), sim["end"]))
    members = [id(a) for e in grouped for a in e["members"]]
    assert len(members) == len(set(members)) == total


def test_every_event_kind_has_a_runbook():
    books = events.load_runbooks()
    assert set(books) == set(events.EXPECTED)
    assert all(b["steps"] and b["verify"] for b in books.values())


def test_grouping_does_not_use_later_alerts(db, sim):
    catalog, cut = alerts.load_catalog("proposed"), sim["end"] // 2
    run = alerts.run_catalog(db, catalog, sim["end"])
    full = {(a["alert"], a["key"], a["fired"]): e["event_id"] for e in events.group(db, run, catalog) for a in e["members"]}
    early = events.group(db, [a for a in run if a["fired"] < cut], catalog)
    assert all(full[(a["alert"], a["key"], a["fired"])] == e["event_id"] for e in early for a in e["members"])


def test_grouping_scores_well(db, grouped):
    s = events.score(db, grouped)
    assert s["mixed"] <= 2
    assert s["faults_in_one_event"] >= 0.98 * s["faults_alerted"]


def test_records_stop_at_the_end_of_the_period(sim):
    for table, fields in (("visits", ("booked", "arrived", "left")), ("returns", ("asked", "sent", "credited")), ("repairs", ("opened", "accepted", "closed"))):
        assert all(r[f] is None or r[f] < sim["end"] for r in sim[table] for f in fields)


def test_repair_records_run_in_order(sim):
    opened = {r["repair_id"]: r for r in sim["repairs"]}
    for r in opened.values():
        assert r["closed"] is None or r["opened"] < r["closed"]
    for v in sim["visits"]:
        assert opened[v["repair_id"]]["opened"] <= v["window_end"]
        assert v["left"] is None or v["arrived"] < v["left"]


def fan(bad, left, end=10_000):
    db = sqlite3.connect(":memory:")
    db.executescript("""CREATE TABLE planned_work (site_id, t0, t1); CREATE TABLE repairs (repair_id, entity, part);
        CREATE TABLE visits (visit_id, repair_id, site_id, left, outcome); CREATE TABLE device_state (device_id, t0, t1, fan_failed);
        INSERT INTO repairs VALUES ('R1', 'd1', 'fan');""")
    db.execute("INSERT INTO visits VALUES ('V1', 'R1', 's', ?, 'fixed')", (left,))
    db.executemany("INSERT INTO device_state VALUES ('d1', ?, ?, 1)", bad)
    return repairs.check_reports(db, end)["V1"]


def test_a_fix_is_checked_against_telemetry():
    assert fan([(0, 1000)], 1000) == "confirmed"
    assert fan([(0, 1020)], 1000) == "confirmed"          # inside the settling time
    assert fan([(0, 1500)], 1000) == "disputed"
    assert fan([(0, 1000), (5000, 5400)], 1000) == "failed again"
    assert fan([(0, 9500)], 9500) == "checking"           # 24 hours have not passed yet


def test_checks_catch_the_planted_wrong_reports(db, checks):
    s = repairs.score_checks(db, checks)
    assert s["wrong_reports"] > 10
    assert s["caught"] >= 0.95 * s["wrong_reports"] and s["wrongly_disputed"] <= 2


def test_confirmed_repairs_leave_the_pipeline(db, sim, checks):
    open_ids = {p["repair_id"] for p in repairs.pipeline(db, sim["end"], checks)}
    assert {r["repair_id"] for r in sim["repairs"] if r["closed"] is None} <= open_ids


def test_only_the_planted_late_group_is_marked(db, checks):
    assert [q["worked_by"] for q in repairs.field_quality(db, checks) if q["late_flag"]] == ["Contract field technician"]
