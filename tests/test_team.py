"""The rotation, skill gaps, cover suggestions, training plan, and the rule that people are never ranked."""
from datetime import timedelta

import pytest

from nim import alerts, events, score, team


@pytest.fixture(scope="module")
def people(cfg):
    return team.load_team(cfg)


@pytest.fixture(scope="module")
def roster(people):
    return team.Roster(people)


@pytest.fixture(scope="module")
def review(cfg, db, sim):
    catalog = alerts.load_catalog("proposed")
    grouped = events.group(db, score.classify(db, alerts.run_catalog(db, catalog, sim["end"])), catalog)
    return team.review(cfg, grouped, sim["seed"])


def test_rotation_is_fair_and_rested(roster):
    """Over eight weeks every crew works the same shifts and nights, and never two shifts in a row."""
    crews = [roster.crew(i) for i in range(112)]
    assert {crews.count(c) for c in "ABCD"} == {28}
    assert {sum(roster.crew(i) == c for i in range(1, 112, 2)) for c in "ABCD"} == {14}
    assert all(a != b for a, b in zip(crews, crews[1:]))


def test_day_shift_starts_at_seven_team_time(cfg, people, roster):
    i = roster.shift_at(5000)
    local = cfg["start"] + timedelta(minutes=roster.team["first_shift"] + i * team.SHIFT, hours=people["team_time"])
    assert local.hour == (19 if i % 2 else 7) and local.date() == roster.date(i)


def test_every_event_kind_needs_a_known_skill(people):
    assert set(people["needs"]) == set(events.EXPECTED)
    assert set(people["needs"].values()) <= set(people["skills"])
    assert all(set(e["skills"]) == set(people["skills"]) for e in people["engineer"])


def test_gaps_match_the_people_on_shift(people, review):
    for c in review["ahead"]:
        for s in people["skills"]:
            able = [n for n in c["on"] if people["people"][n]["skills"][s] in ("alone", "teach")]
            assert (s in c["gaps"]) == (not able)


def test_cover_respects_rest_hours_and_leave(people, roster, review):
    extra = {}
    for c in review["ahead"]:
        for skill, n in c["cover"].items():
            if n:
                assert people["people"][n]["skills"][skill] in ("alone", "teach")
                assert roster.date(c["shift"]) not in roster.away[n]
                extra.setdefault(n, set()).add(c["shift"])
    assert extra
    for n, added in extra.items():
        worked = {i for i in range(min(added) - 14, max(added) + 15) if n in roster.on(i)}
        assert not worked & added
        for i in added:
            assert not (worked | added) & {i - 1, i + 1}
            assert all(sum(a <= j < a + 14 for j in worked | added) <= team.MAX_SHIFTS_IN_7_DAYS for a in range(i - 13, i + 1))


def test_training_plan_counts_the_gaps_it_closes(review):
    left = review["training"]["gaps"]
    assert left == sum(len(c["gaps"]) for c in review["ahead"])
    for step in review["training"]["steps"]:
        left -= step["closes"]
        assert step["closes"] > 0 and step["left"] == left


def test_only_the_planted_runbook_is_marked(review):
    assert [r["kind"] for r in review["runbooks"] if r["flagged"]] == [team.WEAK_RUNBOOK]


def test_people_are_never_ranked(people, review):
    """Alphabetical order, and no number attached to a person, apart from a new engineer's day in the plan."""
    assert list(review["matrix"]) == sorted(people["people"])
    for n in people["people"]:
        values = [*review["matrix"][n].values(), *review["practice"][n]]
        assert all(isinstance(v, str) for v in values)
    assert "taken_by" not in str(review)


def test_by_week():
    week = 7 * 1440
    assert team.by_week([0, week, 2 * week - 1], 2 * week, 2) == [1, 2]
