"""Cheap checks on the editor's own files.

A CSS variable that is never defined fails silently: the property is simply
dropped and the element renders with no background, no border, no colour. That
has slipped through twice by eye, so it is checked here instead.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "app" / "frontend"

# Variables the browser provides or that are set from JavaScript rather than in
# a stylesheet. Anything else must be defined in the CSS.
EXTERNAL: set[str] = set()


def test_every_css_variable_used_is_also_defined():
    css = "\n".join(p.read_text(encoding="utf-8") for p in FRONTEND.rglob("*.css"))
    js = "\n".join(p.read_text(encoding="utf-8") for p in FRONTEND.rglob("*.js"))

    defined = set(re.findall(r"(--[A-Za-z0-9_-]+)\s*:", css))
    defined |= set(re.findall(r"setProperty\(\s*[\"'](--[A-Za-z0-9_-]+)", js))
    used = set(re.findall(r"var\(\s*(--[A-Za-z0-9_-]+)", css))

    missing = sorted(used - defined - EXTERNAL)
    assert not missing, (
        "these CSS variables are used but never defined, so the browser drops "
        f"the property and the element renders unstyled: {missing}")


def test_no_css_variable_is_defined_and_never_used():
    """Not a fault, but a dead variable is usually a renamed one."""
    css = "\n".join(p.read_text(encoding="utf-8") for p in FRONTEND.rglob("*.css"))
    js = "\n".join(p.read_text(encoding="utf-8") for p in FRONTEND.rglob("*.js"))
    defined = set(re.findall(r"(--[A-Za-z0-9_-]+)\s*:", css))
    used = set(re.findall(r"var\(\s*(--[A-Za-z0-9_-]+)", css + js))
    unused = sorted(defined - used)
    assert not unused, f"defined but never used: {unused}"


def test_every_module_the_html_loads_exists():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    for src in re.findall(r'<script[^>]+src="([^"]+)"', html):
        if src.startswith("http"):
            continue
        assert (FRONTEND / src.lstrip("/")).is_file(), f"index.html loads a missing {src}"
    for href in re.findall(r'<link[^>]+href="([^"]+)"', html):
        if href.startswith("http") or href.startswith("data:"):
            continue
        assert (FRONTEND / href.lstrip("/")).is_file(), f"index.html loads a missing {href}"


def test_every_local_import_resolves():
    """A typo in an import leaves a module silently not loaded."""
    bad = []
    for path in (FRONTEND / "js").rglob("*.js"):
        text = path.read_text(encoding="utf-8")
        for spec in re.findall(r'^\s*import[^"\']*["\'](\./[^"\']+)["\']', text, re.M):
            if not (path.parent / spec).is_file():
                bad.append(f"{path.name} imports {spec}, which does not exist")
    assert not bad, bad
