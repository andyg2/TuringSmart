"""Render a panel file to a PNG the way the gallery previews it.

    python tools/render_example.py examples/welcome.panel.yaml out.png

Readings nothing supplies are filled with their samples, as in the editor, so
this shows what someone sees before they connect anything.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.backend.api.render import _preview  # noqa: E402
from app.backend.model.panel import Panel  # noqa: E402
from app.backend.paths import DATA as ROOT  # noqa: E402
from app.backend.render.compositor import Compositor  # noqa: E402


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    panel = Panel.from_yaml(Path(sys.argv[1]).read_text(encoding="utf-8"))
    phase = float(sys.argv[3]) if len(sys.argv) > 3 else 3.0
    img = Compositor(panel, base_dir=ROOT).frame(_preview(panel, phase))
    img.convert("RGB").save(sys.argv[2])
    print(f"{sys.argv[2]}: {img.width}x{img.height}, {len(panel.layers)} layers")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
