"""Join events to repairs: what is open now, who has the next step, and one fault followed from start to finish."""
from __future__ import annotations

from .events import load_runbooks
from .repairs import rows


def repair_for(event, repairs, end):
    """The repair on the same equipment that was open while the event was open."""
    until = end if event["closed"] is None else event["closed"]
    return next((r for r in repairs if r["entity"] == event["key"] and r["opened"] <= until
                 and (r["closed"] is None or r["closed"] >= event["opened"])), None)


def open_events(db, events, pipeline, end):
    books, stages = load_runbooks(), {p["repair_id"]: p for p in pipeline}
    repairs, out = rows(db, "SELECT * FROM repairs ORDER BY opened"), []
    for e in events:
        if e["closed"] is not None:
            continue
        r = repair_for(e, repairs, end)
        p = stages.get(r["repair_id"]) if r else None
        out.append(dict(event_id=e["event_id"], site_id=e["site_id"], key=e["key"], kind=e["kind"], alerts=e["alerts"], paged=e["paged"],
                        age=end - e["opened"], repair_id=p["repair_id"] if p else None, owner=p["owner"] if p else e["owner"],
                        step=f'{p["stage"]}: {p["step"].lower()}' if p else books[e["kind"]]["steps"][0], late=bool(p and p["late"])))
    return sorted(out, key=lambda x: (not x["late"], -x["age"]))


def story(db, events, checks, end):
    """The closed event with the most alerts whose first "fixed" report was wrong and whose part was credited."""
    repairs = rows(db, "SELECT * FROM repairs ORDER BY opened")
    best = None
    for e in events:
        r = repair_for(e, repairs, end)
        if not r or e["closed"] is None or r["opened"] < e["opened"]:
            continue
        visits = rows(db, "SELECT * FROM visits WHERE repair_id = ? ORDER BY booked", r["repair_id"])
        back = rows(db, "SELECT * FROM returns WHERE repair_id = ? AND credited IS NOT NULL", r["repair_id"])
        results = [checks.get(v["visit_id"]) for v in visits]
        if back and "disputed" in results and results[-1] == "confirmed" and (best is None or e["alerts"] > best[0]["alerts"]):
            best = (e, r, visits, back[0])
    e, r, visits, back = best
    book = load_runbooks()[e["kind"]]
    steps = [(e["opened"], f'First alert. Event {e["event_id"]} opens', f'Likely cause: {book["name"].lower()}. Owner: {e["owner"].lower()}.')]
    if e["alerts"] > 1:
        steps.append((max(a["fired"] for a in e["members"]), f'{e["alerts"]} alerts so far, still one event', "Related alerts join the event and do not open new ones."))
    steps.append((r["opened"], f'Repair {r["repair_id"]} opens', f'{r["part"].capitalize()}, {r["model"]}, on {r["entity"]}.'))
    steps.append((r["accepted"], "Job accepted", f'By: {r["worked_by"].lower()}.'))
    for v in visits:
        steps.append((v["left"], f'Visit {v["visit_id"]}: reported {"fixed" if v["outcome"] == "fixed" else "as needing a part"}', {
            "disputed": "Telemetry still shows the fault, so the repair stays open and goes back with the evidence.",
            "confirmed": "Telemetry is healthy for the next 24 hours, so the repair can close."}.get(checks.get(v["visit_id"]), "A part is ordered.")))
    steps += [(back["sent"], f'Return {back["return_id"]} sent', f'To: {back["vendor"].lower()}.'), (back["credited"], "Vendor credit received", "The repair record is complete.")]
    return dict(event_id=e["event_id"], site_id=e["site_id"], kind=e["kind"], steps=[dict(at=a, what=w, detail=d) for a, w, d in sorted(steps, key=lambda s: s[0])])
