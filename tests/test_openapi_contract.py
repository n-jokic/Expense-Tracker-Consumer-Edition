"""NJO-36: protocol/openapi.json is the committed contract of the phone API.

Only operations and field names are compared. The full text also depends on
the installed FastAPI version."""

import json
from pathlib import Path

from api import app

CONTRACT = Path(__file__).resolve().parents[1] / "protocol" / "openapi.json"


def test_committed_contract_matches_the_api():
    committed = json.loads(CONTRACT.read_text(encoding="utf-8"))
    current = app.openapi()
    for part in (
            lambda spec: {path: sorted(ops) for path, ops in spec["paths"].items()},
            lambda spec: {name: sorted(schema.get("properties", {})) for name, schema
                          in spec["components"]["schemas"].items()}):
        assert part(committed) == part(current), "run python tools/export_openapi.py"
