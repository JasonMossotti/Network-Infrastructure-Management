"""The built site: links resolve, numbers match the results, and the browser engine equals the Python one."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from nim import alerts, score

ROOT = Path(__file__).resolve().parents[1]
PAGES = tuple(f"{t}index.html" for t in ("", "alerts/", "events/", "repairs/", "field/", "reliability/", "team/", "review/", "changes/", "sites/", "live/"))


def test_results_file_is_current(built):
    changed = subprocess.run(["git", "diff", "--stat", "--", "reports/results.json"], cwd=ROOT, capture_output=True, text=True)
    assert changed.stdout == "", "reports/results.json changed on rebuild: commit the new one"


@pytest.mark.parametrize("name", PAGES)
def test_local_links_resolve(built, name):
    page = built / name
    for ref in re.findall(r'(?:href|src)="([^"#:]+)"', page.read_text(encoding="utf-8")):
        target = (page.parent / ref.split("?")[0]).resolve()
        assert (target / "index.html").exists() if target.is_dir() else target.exists(), ref


def test_pages_state_the_measured_numbers(built):
    res = json.loads((ROOT / "reports" / "results.json").read_text(encoding="utf-8"))
    home, page = ((built / p).read_text(encoding="utf-8") for p in PAGES[:2])
    for name in ("current", "proposed"):
        assert str(res[name]["pages_per_week"]) in home and str(res[name]["pages_per_week"]) in page
    pipeline = res["repairs"]["pipeline"]
    assert f'<b>{len(pipeline)}</b>repairs not yet confirmed' in home
    assert all(p["repair_id"] in (built / "repairs/index.html").read_text(encoding="utf-8") for p in pipeline)


def test_readme_states_the_measured_numbers(net):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    res, rob = (json.loads((ROOT / "reports" / f"{n}.json").read_text(encoding="utf-8")) for n in ("results", "robustness"))
    cur, new = res["current"], res["proposed"]
    assert all(f"{len(net[k]):,} {name}" in readme for k, name in (("sites", "sites"), ("devices", "network devices"), ("links", "links"), ("servers", "servers")))
    assert f'| Pages a week | {cur["pages_per_week"]} | {new["pages_per_week"]} |' in readme
    assert f'| Pages with nothing to fix | {cur["needless_share"]:.0%} | {new["needless_share"]:.0%} |' in readme
    assert f'| Faults found, of {new["faults"]} | {cur["faults_found"]} | {new["faults_found"]} |' in readme
    assert f'On {rob["quarters"]} other simulated quarters' in readme
    assert f'median of {rob["proposed"]["pages_per_week"]["median"]} times a week' in readme
    assert f'found {rob["proposed"]["found_share"]:.1%} of faults' in readme


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_browser_engine_equals_python(db, sim, tmp_path):
    cases = []
    for name in ("current", "proposed"):
        for a in alerts.load_catalog(name):
            run = score.classify(db, alerts.evaluate(db, a, sim["end"]))
            run.sort(key=lambda i: (i["fired"], i["key"]))
            cases.append(dict(alert=a, rows=db.execute(a["sql"]).fetchall(),
                              want=[[i["key"], i["fired"], i["cleared"], i["fault"]] for i in run],
                              by_fired=score_labels(run)))
    tables = {q: db.execute(q).fetchall() for q in (
        "SELECT site_id, t0, t1 FROM planned_work ORDER BY t0", "SELECT fault_id, kind, t0, t1 FROM truth_faults",
        "SELECT fault_id, key FROM truth_effects")}
    data = tmp_path / "cases.json"
    data.write_text(json.dumps(dict(cases=cases, tables=tables, end=sim["end"])), encoding="utf-8")
    out = subprocess.run(["node", str(ROOT / "tests" / "parity.cjs"), str(data)], capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr
    assert f"{len(cases)} alerts agree" in out.stdout


def score_labels(run):
    """Label counts do not depend on how ties in time are ordered."""
    counts = dict(found=0, repeat=0, planned=0, noise=0)
    for i in run:
        counts[i["class"]] += 1
    return counts
