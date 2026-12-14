"""Load a simulated quarter into one SQLite store. Tables named truth_* are the answer key."""
from __future__ import annotations

import sqlite3

INDEXES = [("device_state", "device_id"), ("link_state", "link_id"), ("site_state", "site_id")]


def _table(db, name, rows):
    cols = list(rows[0])
    db.execute(f"CREATE TABLE {name} ({', '.join(cols)})")
    db.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(cols))})", [tuple(r[c] for c in cols) for r in rows])


def build_store(sim: dict, path: str = ":memory:") -> sqlite3.Connection:
    db = sqlite3.connect(path)
    for name, key in (("sites", "sites"), ("devices", "devices"), ("links", "links"), ("bgp_sessions", "sessions"),
                      ("servers", "servers")):
        _table(db, name, sim["net"][key])
    for name, (key, timelines) in sim["state"].items():
        _table(db, name, [{key: k, "t0": t0, "t1": t1, **v} for k, tl in timelines.items() for t0, t1, v in tl.rows()])
    _table(db, "planned_work", sim["work"])
    for name in ("repairs", "visits", "returns", "capacity", "truth_repairs", "truth_visits", "truth_capacity"):
        _table(db, name, sim[name])
    _table(db, "truth_faults", sim["faults"])
    db.execute("CREATE TABLE truth_effects (fault_id, key)")
    db.executemany("INSERT INTO truth_effects VALUES (?, ?)", sim["effects"])
    for table, col in INDEXES:
        db.execute(f"CREATE INDEX ix_{table} ON {table} ({col})")
    db.commit()
    return db
