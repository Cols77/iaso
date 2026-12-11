"""The browser bundle that ``iaso ui`` serves is built from ``ui/src``. The 2026-12-08 landing
carried the source rule that lets a study scroll (``#study-room`` in ui/src/app.css) but not
the rebuilt bundle, so the room served an old stylesheet and a long study could not be
scrolled at widths of 1100px and over. This reads no browser: it asks that every selector the
source stylesheet writes is in the stylesheet the server sends."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _norm(text: str) -> str:
    text = re.sub(r"\s+", "", text).replace("'", "").replace('"', "")
    return text.replace("::before", ":before").replace("::after", ":after")


def test_served_stylesheet_has_every_selector_of_the_source():
    source = re.sub(r"/\*.*?\*/", "", (ROOT / "ui/src/app.css").read_text(encoding="utf-8"),
                    flags=re.S)
    built = sorted((ROOT / "src/iaso/browser/static/assets").glob("index-*.css"))
    assert len(built) == 1, "one built stylesheet is expected; rebuild with `npm run build` in ui/"
    served = _norm(built[0].read_text(encoding="utf-8"))
    missing = []
    for head in re.findall(r"([^{}]+)\{", source):
        if head.strip().startswith("@"):
            continue
        missing += [s for s in map(_norm, head.split(",")) if s and s not in served]
    assert not missing, (f"src/iaso/browser/static is older than ui/src/app.css (missing "
                         f"{sorted(set(missing))}): run `npm run build` in ui/ and commit it")
