#!/usr/bin/env python3
"""Write the OpenAPI contract used to generate the frontend client. Run from backend/ with the environment set."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.main import app

target = Path(__file__).resolve().parent.parent / "docs" / "api" / "openapi.json"
target.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n")
print(f"Wrote {target.name}: {len(app.openapi()['paths'])} paths")
