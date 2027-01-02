"""Check spec files against the format and their own recorded answers.

    python tools/check_specs.py [file-or-folder ...]

With no arguments, checks the shipped specs folder. Exits non-zero when any
spec fails, so CI can run it. No device is needed: each spec carries the
answers it was written against.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def main(argv: list[str]) -> int:
    from app.backend.sensors import specs

    targets = [Path(a) for a in argv] or [REPO / "specs"]
    files = []
    for t in targets:
        files += sorted(t.glob("*.y*ml")) if t.is_dir() else [t]
    bad = 0
    for f in files:
        try:
            spec = specs.load_text(f.read_text(encoding="utf-8"), f.name)
            problems = specs.check(spec)
        except specs.SpecError as e:
            problems = [str(e)]
        if problems:
            bad += 1
            print(f"FAIL {f.name}")
            for p in problems:
                print(f"     {p}")
        else:
            hosts = specs.written_hosts(spec)
            print(f"ok   {f.name}" + (f"  (contacts {', '.join(hosts)})" if hosts else ""))
    print(f"{len(files) - bad} of {len(files)} specs pass")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
