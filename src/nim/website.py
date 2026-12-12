"""Write every page and its assets."""
from .model import ROOT
from .pages import alerts_page, overview, reliability_page
from .pages_ops import events_page, field_page, repairs_page

PAGES = {"": overview, "alerts": alerts_page, "events": events_page, "repairs": repairs_page, "field": field_page,
         "reliability": reliability_page}


def write_site(cfg, res, out):
    for tab, build in PAGES.items():
        (out / tab).mkdir(parents=True, exist_ok=True)
        (out / tab / "index.html").write_text(build(cfg, res), encoding="utf-8", newline="\n")
    for name in ("style.css", "site.js", "engine.js", "lab.js"):
        (out / name).write_bytes((ROOT / "templates" / name).read_bytes())
    (out / "vendor").mkdir(exist_ok=True)
    for f in (ROOT / "vendor" / "sqljs").iterdir():
        (out / "vendor" / f.name).write_bytes(f.read_bytes())
