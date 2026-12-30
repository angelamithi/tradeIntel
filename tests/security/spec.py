"""The description of the API with real IDs of the signed-in organisation, for ZAP: with invented IDs most answers would
be 404 before anything interesting happens. Usage: python3 spec.py "Bearer ..." < openapi.json > filled.json
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request

base = os.environ["BASE_URL"].rstrip("/")
spec = json.load(sys.stdin)


def first(path: str) -> str | None:
    request = urllib.request.Request(base + path, headers={"Authorization": sys.argv[1]})
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:  # noqa: S310 # nosec B310
            data = json.load(answer)
    except (urllib.error.HTTPError, ValueError):
        return None
    rows = data.get("items", []) if isinstance(data, dict) else data
    return str(rows[0]["id"]) if rows and isinstance(rows[0], dict) and "id" in rows[0] else None


known: dict[str, str | None] = {}
filled = 0
for path, operations in spec["paths"].items():
    values, real = {}, path
    while match := re.search(r"\{(\w+)\}", real):
        parent = real[: match.start()].rstrip("/")
        if parent not in known:
            known[parent] = first(parent)
        value = known[parent]
        if value is None:
            break
        values[match[1]] = value
        real = real[: match.start()] + value + real[match.end() :]
    for operation in operations.values():
        for parameter in operation.get("parameters", []):
            if parameter["in"] == "path" and parameter["name"] in values:
                parameter["example"] = values[parameter["name"]]
                filled += 1
print(f"{filled} IDs filled in", file=sys.stderr)
json.dump(spec, sys.stdout)
