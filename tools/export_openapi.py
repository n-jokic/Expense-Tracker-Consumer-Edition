"""export_openapi.py -- dump the phone-sync API contract to protocol/.

The FastAPI app in api.py is the source of truth for the sync protocol the
mobile app implements. This script writes its OpenAPI spec to
protocol/openapi.json so mobile-side work has a committed, diffable contract.

Usage:  python tools/export_openapi.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from api import app  # noqa: E402  (module import only; no server started)

OUT_PATH = ROOT / "protocol" / "openapi.json"


def main() -> int:
    spec = app.openapi()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps(spec, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    paths = len(spec.get("paths", {}))
    print(f"WROTE {OUT_PATH.relative_to(ROOT)} ({paths} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
