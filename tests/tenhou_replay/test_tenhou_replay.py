"""Check local raw logs, or one full game per mode from the archived corpus."""

import json
import os
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

import pytest

from tests.corpus.run import verify_row
from tests.corpus.select import read_entry

from . import driver, parser

XML_DIR = Path(os.environ.get("TENHOU_XML_DIR", Path(__file__).parents[1] / "xml"))
XML_FILES = sorted(p for p in XML_DIR.rglob("*") if p.name.endswith((".xml", ".mjlog", ".xml.gz")))
if "TENHOU_XML_DIR" in os.environ and not XML_FILES:
    raise ValueError(f"No XML files in {XML_DIR}")


def _inputs():
    for p in XML_FILES:
        yield pytest.param(p, None, id=str(p.relative_to(XML_DIR)))
    if "TENHOU_XML_DIR" in os.environ:
        return
    for source in ("tenhou", "mjai"):
        folder = XML_DIR / source
        manifest = folder / "selection.json"
        if not manifest.exists():
            continue
        rows = json.loads(manifest.read_text())["splits"]["dev"]
        for mode in sorted({r["mode"] for r in rows}):
            row = next(r for r in rows if r["mode"] == mode)
            yield pytest.param(folder, row, id=source + "-" + mode)


@pytest.mark.parametrize(
    "path,row",
    list(_inputs())
    or [pytest.param(None, None, marks=pytest.mark.skip(reason="No local corpus or mjlog files"))],
)
def test_replay(path, row):
    if row is None:
        rounds = parser.parse(path)
        assert rounds, f"No hands in {path}"
        driver.replay_game(rounds)
        return
    with ZipFile(path / row["archive"]) as z:
        raw = read_entry(z, row["name"])

    def fail(i, exc):
        raise AssertionError(f"hand {i}: {exc}") from exc

    verify_row(row, raw, path.name, Counter(), fail)
