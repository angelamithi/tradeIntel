#!/usr/bin/env python3
"""Signs a fictional person in and prints an access token, for scans of our own staging or a local stack.

BASE_URL, TI_SEED_PASSWORD and TI_SEED_TOTP_SECRET come from the environment. Needs no packages.
"""

import base64
import hashlib
import hmac
import json
import os
import struct
import sys
import time
import urllib.request

base = os.environ["BASE_URL"].rstrip("/")
if not base.startswith(("https://", "http://localhost", "http://127.0.0.1")):
    sys.exit("Only https, or this machine")


def post(path: str, body: dict[str, str]) -> dict[str, object]:
    headers = {"Content-Type": "application/json", "X-Client-Type": "native"}
    request = urllib.request.Request(f"{base}/api/v1/auth{path}", json.dumps(body).encode(), headers)  # noqa: S310
    with urllib.request.urlopen(request, timeout=20) as answer:  # noqa: S310
        return json.load(answer)


person = sys.argv[1] if len(sys.argv) > 1 else "owner@savanna.example"
found = post("/login", {"email": person, "password": os.environ["TI_SEED_PASSWORD"]})
if found["status"] == "mfa_required":
    key = base64.b32decode(os.environ["TI_SEED_TOTP_SECRET"])
    digest = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    at = digest[-1] & 15
    code = str((struct.unpack(">I", digest[at : at + 4])[0] & 0x7FFFFFFF) % 10**6).zfill(6)
    found = post("/mfa/verify", {"mfa_token": str(found["mfa_token"]), "code": code})
print(found["tokens"]["access_token"])  # type: ignore[index,call-overload]
