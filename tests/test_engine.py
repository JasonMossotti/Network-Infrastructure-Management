"""The network, the simulator, the alert engine, and the reliability check."""
import sqlite3

import pytest

from nim import alerts, changes, reliability, score
from nim.simulate import simulate


def tiny(rows, work=()):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE x (key, site_id, t0, t1)")
    db.executemany("INSERT INTO x VALUES (?, ?, ?, ?)", rows)
    db.execute("CREATE TABLE planned_work (site_id, t0, t1)")
    db.executemany("INSERT INTO planned_work VALUES (?, ?, ?)", work)
    return db


def alert(**kw):
    return dict(id="a", priority="page", fire_after=5, clear_after=10, quiet_in_work=False, sql="SELECT * FROM x") | kw


def fired(rows, work=(), **kw):
    return [(i["fired"], i["cleared"]) for i in alerts.evaluate(tiny(rows, work), alert(**kw), 1000)]


def test_network_matches_the_readme(net):
    assert len(net["sites"]) == 72 and len(net["devices"]) == 390
    for kind, key in (("devices", "device_id"), ("links", "link_id"), ("servers", "server_id")):
        ids = [x[key] for x in net[kind]]
        assert len(ids) == len(set(ids))


def test_the_network_is_connected_and_survives_losing_any_one_router(net):
    """Partner sites have a single router, so they are the only ones that may go dark."""
    topology = changes.Topology(net)
    assert topology.broken([s["site_id"] for s in net["sites"]], set()) == []
    assert not topology.backbone_split(set())
    kind = {s["site_id"]: s["kind"] for s in net["sites"]}
    for d in net["devices"]:
        if d["role"] in ("router", "border", "spine"):
            assert topology.cut_off(d["site_id"], {d["device_id"]}) == (kind[d["site_id"]] == "partner")


def test_same_seed_gives_the_same_quarter(cfg, net, sim):
    again = simulate(cfg, net=net)
    assert again["faults"] == sim["faults"] and again["repairs"] == sim["repairs"]


def test_state_intervals_cover_the_period_without_gaps(sim):
    for _, timelines in sim["state"].values():
        for tl in list(timelines.values())[:60]:
            rows = tl.rows()
            assert rows[0][0] == 0 and rows[-1][1] == sim["end"]
            assert all(a[1] == b[0] for a, b in zip(rows, rows[1:]))


def test_fires_only_after_the_condition_has_held():
    assert fired([("k", "s", 100, 104)]) == []
    assert fired([("k", "s", 100, 105)]) == [(105, 115)]


def test_short_absence_does_not_open_a_second_alert():
    assert fired([("k", "s", 100, 120), ("k", "s", 125, 140)]) == [(105, 150)]
    assert fired([("k", "s", 100, 120), ("k", "s", 130, 140)]) == [(105, 130), (135, 150)]


def test_touching_rows_are_one_condition():
    assert fired([("k", "s", 100, 103), ("k", "s", 103, 106)]) == [(105, 116)]


def test_planned_work_does_not_count_towards_firing():
    work = [("s", 90, 120)]
    assert fired([("k", "s", 100, 122)], work, quiet_in_work=True) == []
    assert fired([("k", "s", 100, 140)], work, quiet_in_work=True) == [(125, 150)]
    assert fired([("k", "other", 100, 110)], work, quiet_in_work=True) == [(105, 120)]


def test_alert_still_active_at_the_end_stays_open():
    assert fired([("k", "s", 990, 1000)]) == [(995, None)]


def test_an_alert_never_uses_the_future(db, sim):
    """Cutting the data short must not change any alert that had already fired."""
    cut = sim["end"] // 2
    for a in alerts.load_catalog("proposed"):
        full = [(i["key"], i["fired"]) for i in alerts.evaluate(db, a, sim["end"]) if i["fired"] < cut]
        short = dict(a, sql=f"SELECT key, site_id, t0, MIN(t1, {cut}) FROM ({a['sql']}) WHERE t0 < {cut}")
        assert [(i["key"], i["fired"]) for i in alerts.evaluate(db, short, cut)] == full, a["id"]


@pytest.mark.parametrize("name", ["current", "proposed"])
def test_catalog_is_complete_and_blind_to_the_answers(name):
    catalog = alerts.load_catalog(name)
    assert len({a["id"] for a in catalog}) == len(catalog)
    for a in catalog:
        assert a["priority"] in ("page", "queue") and "truth_" not in a["sql"]
        assert name == "current" or a["why"]


def test_every_alert_gets_exactly_one_label(db, sim):
    catalog = alerts.load_catalog("current")
    run = score.classify(db, alerts.run_catalog(db, catalog, sim["end"]))
    s = score.summarize(db, catalog, run, sim["end"])
    assert sum(s["page_classes"].values()) == s["pages"]
    assert sum(a["found"] for a in s["per_alert"]) == s["faults_found"]


def test_reliability_marks_the_planted_parts_only(db, sim):
    groups = reliability.part_groups(db, sim["end"])
    assert {g["group"] for g in groups if g["flagged"]} == {"SR-2431", "SRV-B1"}


def test_poisson_tail():
    assert reliability.poisson_tail(0, 3.0) == 1.0
    assert reliability.poisson_tail(1, 1.0) == pytest.approx(0.6321, abs=1e-4)
    assert reliability.poisson_tail(5, 2.0) == pytest.approx(0.0527, abs=1e-4)


def test_repeat_repairs_match_the_simulated_repeats(db, sim):
    planted = [f for f in sim["faults"] if f["repeat_of"]]
    assert 0 < len(reliability.repeat_repairs(db)["pairs"]) <= len(planted)
