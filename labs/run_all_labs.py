#!/usr/bin/env python3
"""Run all Zero-GPU verification labs and write data/exports/lab-verification-results.json."""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LABS_DIR = Path(__file__).resolve().parent
OUT_PATH = ROOT / "data" / "exports" / "lab-verification-results.json"


def main() -> int:
    results = []
    for p in sorted(LABS_DIR.glob("lab*.py")):
        spec = importlib.util.spec_from_file_location(p.stem, p)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        res = mod.simulate()
        results.append(res)
        print(f"PASS {res['lab_id']}: {res['metrics']}")

    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "lab_count": len(results),
        "labs": results,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(results)} lab results -> {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
