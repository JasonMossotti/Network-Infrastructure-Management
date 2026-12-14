"""Run the alerts on live data. Reads only: nothing here can change a device or a record.

    python scripts/live.py --hours 24                  list open alerts, and what the data cannot show
    python scripts/live.py --config my.toml --out live.sqlite
"""
import argparse
import os
import sqlite3
import sys
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from nim import adapters, alerts  # noqa: E402


def load(cfg, start, end, env=os.environ):
    """Reads every source and returns the store and the list of problems."""
    inv = adapters.read_netbox(cfg["netbox"], env.get("NIM_NETBOX_TOKEN"), end)
    entities = dict(
        device_state={(d["device_id"],): d["device_id"] for d in inv["devices"]}, link_state=inv["ports"],
        bgp_state={port: f"bgp-{link}" for port, link in inv["ports"].items() if any(s["link_id"] == link for s in inv["sessions"])},
        server_state={(s["server_id"],): s["server_id"] for s in inv["servers"]}, site_state={(s["site_id"],): s["site_id"] for s in inv["sites"]})
    state, gaps = adapters.read_prometheus(cfg["prometheus"], entities, start, end, env.get("NIM_PROMETHEUS_TOKEN"))
    folder = Path(cfg["notices"]["folder"])
    texts = [f.read_text(encoding="utf-8") for f in sorted(folder.glob("*.ics"))]
    site_of = inv["circuits"] | {x["link_id"]: x["site_id"] for x in inv["links"]}
    work, skipped = adapters.read_notices(texts, site_of, start)
    return adapters.live_store(inv, state, work), inv["problems"] + gaps + skipped


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "live.toml")
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--out", type=Path, help="also save the store as a SQLite file")
    args = ap.parse_args()
    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start = end - timedelta(hours=args.hours)
    db, problems = load(cfg, start, end)
    catalog = alerts.load_catalog("proposed")
    open_now = [i for i in alerts.run_catalog(db, catalog, args.hours * 60) if i["cleared"] is None]
    print(f"{len(open_now)} open alerts at {end:%d %b %Y %H:%M} UTC")
    for i in open_now:
        print(f'  {i["priority"]:5}  {i["alert"]}  {i["key"]}  since {start + timedelta(minutes=i["fired"]):%d %b %H:%M}')
    for a, missing in adapters.blind_alerts(db, catalog).items():
        print(f'  cannot fire: {a} (no data for {", ".join(missing)})')
    print(f"{len(problems)} problems with the data")
    for p in problems:
        print(f"  {p}")
    if args.out:
        args.out.unlink(missing_ok=True)
        with sqlite3.connect(args.out) as copy:
            db.backup(copy)


if __name__ == "__main__":
    main()
