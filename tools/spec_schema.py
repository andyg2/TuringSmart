"""Write docs/spec.schema.json, the published JSON Schema of the spec format.

Generated from the model the editor itself validates with, so the two cannot
drift: tests/test_specs.py fails when this file is out of date.

    python tools/spec_schema.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def schema_text() -> str:
    from app.backend.sensors.specs.model import FORMAT, Spec

    schema = Spec.model_json_schema(by_alias=True)
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = "https://github.com/andyg2/TuringSmart/docs/spec.schema.json"
    schema["title"] = f"TuringSmart source spec ({FORMAT})"
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    out = REPO / "docs" / "spec.schema.json"
    out.write_text(schema_text(), encoding="utf-8", newline="\n")
    print(f"wrote {out}")
