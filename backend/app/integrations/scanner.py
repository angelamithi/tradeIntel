"""Checks of uploaded PDF files, run by the worker: malware (ClamAV) and active content."""

import os
import socket
import struct
import subprocess  # nosec B404
import sys
from pathlib import Path

from app.core.config import get_settings

CHUNK = 65_536
ROOT = Path(__file__).resolve().parents[2]


class ScannerUnavailable(Exception):
    pass


def configured() -> bool:
    return bool(get_settings().clamav_address)


def find_malware(raw: bytes) -> bool:
    """INSTREAM command of clamd. Anything but a clear answer is an error, so that the file stays closed."""
    host, _, port = get_settings().clamav_address.partition(":")
    try:
        with socket.create_connection((host, int(port)), timeout=5) as s:
            s.settimeout(60)
            s.sendall(b"zINSTREAM\0")
            for i in range(0, len(raw), CHUNK):
                part = raw[i : i + CHUNK]
                s.sendall(struct.pack(">I", len(part)) + part)
            s.sendall(struct.pack(">I", 0))
            answer = b""
            while not answer.endswith(b"\0") and len(answer) < 1000:
                data = s.recv(1000)
                if not data:
                    break
                answer += data
    except OSError as exc:
        raise ScannerUnavailable from exc
    text = answer.rstrip(b"\0").decode("ascii", "replace")
    if text == "stream: OK":
        return False
    if text.startswith("stream: ") and text.endswith(" FOUND"):
        return True
    raise ScannerUnavailable


def active_content(raw: bytes) -> str:
    """ "clean", or what was found. A parser that crashes or runs too long counts as a finding."""
    try:
        done = subprocess.run(  # nosec B603
            [sys.executable, "-m", "app.integrations.pdf_check"],
            input=raw, capture_output=True, timeout=20, cwd=ROOT, env={"PATH": os.defpath}, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return "too_complex"
    answer = done.stdout.decode("ascii", "replace")
    return answer if done.returncode == 0 and answer else "too_complex"
