"""Run the browser-side logic tests under node, so one command runs everything.

The editor's arithmetic - which guide a drag snaps to, where aligned layers end
up - is worth testing directly rather than by driving a browser, but a test file
that has to be remembered and run by hand is a test file that rots. Pytest knows
about it, so it cannot.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SUITES = sorted((ROOT / "tests" / "js").glob("*.test.mjs"))

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node is not on PATH")


@pytest.mark.parametrize("suite", SUITES, ids=lambda p: p.stem)
def test_browser_logic(suite: Path):
    r = subprocess.run(["node", str(suite)], capture_output=True, text=True,
                       cwd=ROOT, timeout=120)
    if r.returncode != 0:
        pytest.fail(f"{suite.name} failed:\n{r.stdout}\n{r.stderr}")


def test_there_are_suites_to_run():
    """A glob that matches nothing passes silently, which is the one way this
    file could lie about what it covers."""
    assert SUITES, "no .test.mjs suites found under tests/js"
