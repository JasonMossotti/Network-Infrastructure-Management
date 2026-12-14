"""Write every page and its assets."""
import re
from hashlib import sha256

from .model import ROOT
from .pages import alerts_page, overview, reliability_page
from .pages_live import live_page
from .pages_ops import events_page, field_page, repairs_page
from .pages_plan import changes_page, sites_page
from .pages_team import handoff_page, team_page

PAGES = {"": overview, "alerts": alerts_page, "events": events_page, "repairs": repairs_page, "field": field_page,
         "reliability": reliability_page, "team": team_page, "review": handoff_page,
         "changes": changes_page, "sites": sites_page, "live": live_page}


ASSETS = ("style.css", "site.js", "engine.js", "lab.js")


def versioned(html):
    """Add a content hash to asset links, so a browser never pairs a new page with an old cached asset."""
    for name in ASSETS:
        tag = sha256((ROOT / "templates" / name).read_bytes()).hexdigest()[:8]
        html = re.sub(rf'((?:href|src)="(?:\.\./)?{re.escape(name)})"', rf'\1?v={tag}"', html)
    return html


def write_site(cfg, res, out):
    for tab, build in PAGES.items():
        (out / tab).mkdir(parents=True, exist_ok=True)
        (out / tab / "index.html").write_text(versioned(build(cfg, res)), encoding="utf-8", newline="\n")
    for name in ASSETS:
        (out / name).write_bytes((ROOT / "templates" / name).read_bytes())
    (out / "vendor").mkdir(exist_ok=True)
    for f in (ROOT / "vendor" / "sqljs").iterdir():
        (out / "vendor" / f.name).write_bytes(f.read_bytes())
