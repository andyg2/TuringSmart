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


# ------------------------------------------------- the launch scripts

ROOT = Path(__file__).resolve().parents[1]


def test_the_launch_scripts_use_windows_line_endings():
    """A .cmd with bare LF endings fails in ways that are hard to read.

    cmd.exe keeps the stray CR as part of the token, so a label or a path
    silently becomes something else.
    """
    for name in ("editor.cmd", "editor-stop.cmd"):
        data = (ROOT / name).read_bytes()
        bare = data.count(b"\n") - data.count(b"\r\n")
        assert bare == 0, f"{name} has {bare} bare LF line endings"


def test_the_stop_script_does_not_kill_every_python():
    """Killing python.exe by name would take out an exported app or a build."""
    text = (ROOT / "editor-stop.cmd").read_text(encoding="utf-8")
    assert "app.backend.main" in text, \
        "the stop script must match the editor's command line, not just python.exe"
    assert "taskkill" not in text.lower(), \
        "taskkill /im python.exe would stop unrelated processes"


def test_the_start_script_names_the_port_the_editor_serves_on():
    text = (ROOT / "editor.cmd").read_text(encoding="utf-8")
    assert "8765" in text
    assert "app.backend.main:app" in text


def test_a_dialogs_buttons_stay_in_view_when_its_list_is_long():
    """The Close button scrolled out of sight once a dialog outgrew the window,
    leaving only Escape, which reads as cancel. The button bar is sticky."""
    css = (FRONTEND / "css" / "app.css").read_text(encoding="utf-8")
    rule = re.search(r"dialog \.dlg-actions, dialog > menu \{([^}]*)\}", css)
    assert rule and "position: sticky" in rule.group(1) and "bottom:" in rule.group(1)
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    for body in re.findall(r"<dialog[^>]*>(.*?)</dialog>", html, re.S):
        assert 'class="dlg-actions"' in body or "<menu>" in body, body[:60]
