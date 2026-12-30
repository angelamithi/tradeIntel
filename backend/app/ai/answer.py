"""Checks what the model wrote before anyone sees it.

The model may refer to a figure only by its reference, as in "The margin is {F3}". The server adds the figure.
A sentence that holds a number of its own, an address or an unknown reference is withheld.
"""

import re
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.ai.redaction import clean

_REF = re.compile(r"\{([A-Z]\d{1,4})\}")
_UNIT_AFTER_REF = re.compile(r"(\{F\d{1,4}\})\s?(?:percent\b|%)", re.I)
_ADDRESS = re.compile(
    r"(?:https?:|www\.|//|\]\(|<[a-z!/]|javascript:|data:|\b[\w-]+\.(?:com|net|org|io|ke|co|dev|app|xyz)\b)",
    re.I,
)
_NUMBER_WORD = re.compile(
    r"\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen"
    r"|(?:twen|thir|for|fif|six|seven|eigh|nine)ty|dozens?|hundreds?|thousands?|millions?|billions?|percent"
    r"|half|halves|double[ds]?|triple[ds]?|twice|thrice|quarters?)\b",
    re.I,
)


class Point(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class Answer(BaseModel):
    """What the model has to call with."""

    model_config = ConfigDict(extra="forbid")
    points: Annotated[list[Point], Field(min_length=1, max_length=8)]
    limits: Annotated[str, StringConstraints(strip_whitespace=True, max_length=600)] = ""


class Fact(BaseModel):
    """One figure or name from the organisation's own records."""

    ref: str
    label: str
    value: str
    unit: str = ""
    about: str | None = None  # Reference of the product it belongs to
    supplier: str | None = None  # Reference of the supplier who made the offer
    hidden: bool = False  # Shown to the person, never to the model
    source_type: str
    source_id: str | None


class CheckedPoint(BaseModel):
    text: str  # Still with references. The interface shows them as figures with their source
    refs: list[str]


class Result(BaseModel):
    points: list[CheckedPoint]
    limits: str
    withheld: int
    facts: list[Fact]


def check(raw: Answer, facts: dict[str, Fact]) -> Result:
    points, used, withheld = [], set(), 0
    for point in raw.points:
        text = _UNIT_AFTER_REF.sub(r"\1", clean(point.text))  # The figure brings its own unit
        refs = _REF.findall(text)
        if not set(refs) <= facts.keys() or not acceptable(text):
            withheld += 1
            continue
        used.update(refs)
        points.append(CheckedPoint(text=text, refs=refs))
    limits = clean(raw.limits)
    if _REF.search(limits) or not acceptable(limits):
        limits, withheld = "", withheld + 1
    used |= {f for ref in list(used) for f in (facts[ref].about, facts[ref].supplier) if f}
    return Result(
        points=points, limits=limits, withheld=withheld, facts=[f for r, f in facts.items() if r in used]
    )


def acceptable(text: str) -> bool:
    rest = _REF.sub("", text)
    return not (
        any(c.isnumeric() for c in rest)
        or _NUMBER_WORD.search(rest)
        or _ADDRESS.search(rest)
        or set("{}<>") & set(rest)
    )


def schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema in the plain subset that providers accept."""
    full = model.model_json_schema()
    defs = full.pop("$defs", {})

    def plain(node: Any) -> Any:
        if isinstance(node, list):
            return [plain(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return plain(defs[node["$ref"].rpartition("/")[2]])
        return {
            k: ({n: plain(p) for n, p in v.items()} if k == "properties" else plain(v))
            for k, v in node.items()
            if k not in ("title", "default")
        }

    out: dict[str, Any] = plain(full)
    return out
