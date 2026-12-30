#!/usr/bin/env python3
"""Create .env from .env.example with random local secrets. Refuses to overwrite an existing file."""

import base64
import os
import re
import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
target = root / ".env"
if target.exists():
    sys.exit(".env already exists; move it away first if you want new secrets")

text = (root / ".env.example").read_text()
values = {name: secrets.token_hex(20) for name in re.findall(r"^(\w*PASSWORD)=CHANGE_ME$", text, re.M)}
values["TI_ENCRYPTION_KEYS"] = base64.urlsafe_b64encode(os.urandom(32)).decode()
values["TI_SEED_TOTP_SECRET"] = base64.b32encode(os.urandom(20)).decode()
for name, value in values.items():
    text = re.sub(rf"^{name}=CHANGE_ME$", f"{name}={value}", text, flags=re.M)
text = text.replace("ti_owner:CHANGE_ME@", f"ti_owner:{values['TI_DB_OWNER_PASSWORD']}@")
for user, port, name in (
    ("ti_app", 56379, "REDIS_STATE_PASSWORD"),
    ("ti_queue", 56379, "REDIS_QUEUE_PASSWORD"),
    ("ti_app", 56380, "REDIS_CACHE_PASSWORD"),
):
    text = text.replace(f"{user}:CHANGE_ME@localhost:{port}", f"{user}:{values[name]}@localhost:{port}")
if "=CHANGE_ME" in text or ":CHANGE_ME" in text:
    sys.exit("A placeholder was not replaced")
fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as handle:
    handle.write(text)
print("Wrote .env with random local secrets")
