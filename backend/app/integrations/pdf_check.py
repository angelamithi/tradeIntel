"""Looks for active content in a PDF, as `python -m app.integrations.pdf_check < file` in its own process.

The parser reads hostile input, so it gets no environment, little memory and little time, and imports nothing
of the application. It prints "clean" or the reason for a refusal.
"""

import io
import logging
import resource
import sys
from typing import Any

# Actions, scripts, embedded files and forms that run code. Links are allowed.
FORBIDDEN = {
    "/JavaScript": "script", "/JS": "script", "/Launch": "starts_programs", "/EmbeddedFile": "embedded_file",
    "/EmbeddedFiles": "embedded_file", "/RichMedia": "embedded_media", "/XFA": "dynamic_form",
    "/SubmitForm": "sends_data", "/ImportData": "sends_data", "/GoToE": "embedded_file",
}  # fmt: skip
MAX_OBJECTS = 200_000


def check(raw: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject

    try:
        reader = PdfReader(io.BytesIO(raw), strict=False)
        if reader.is_encrypted:
            return "encrypted"
        if not 1 <= len(reader.pages) <= 500:
            return "damaged"
        seen: set[tuple[int, int]] = set()
        todo: list[Any] = [reader.trailer]
        count = 0
        while todo:
            node = todo.pop()
            count += 1
            if count > MAX_OBJECTS:
                return "too_complex"
            if isinstance(node, IndirectObject):
                key = (node.idnum, node.generation)
                if key not in seen:
                    seen.add(key)
                    todo.append(node.get_object())
            elif isinstance(node, DictionaryObject):
                for name, value in node.items():
                    if name in FORBIDDEN:
                        return FORBIDDEN[name]
                    todo.append(value)
            elif isinstance(node, ArrayObject):
                todo.extend(node)
            elif isinstance(node, NameObject) and node in FORBIDDEN:
                return FORBIDDEN[node]
    except Exception:
        return "damaged"
    return "clean"


def main() -> None:
    logging.disable(logging.CRITICAL)
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    sys.stdout.write(check(sys.stdin.buffer.read()))


if __name__ == "__main__":
    main()
