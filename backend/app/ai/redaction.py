"""Removes personal details from text before it is stored or sent to a provider.

This is a supplement. Patterns cannot recognise a name in a sentence, so tools do not hand over names, and
remarks of buyers stay out unless the organisation chooses to include them.
"""

import re
import unicodedata

_PATTERNS = (
    ("[email]", re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")),
    ("[secret]", re.compile(r"\b(?:AIza[\w-]{20,}|sk-[\w-]{16,}|gh[pousr]_\w{20,}|eyJ[\w-]{10,}\.[\w.-]+)")),
    ("[tax number]", re.compile(r"\b[AP]\d{9}[A-Z]\b", re.I)),
    # M-Pesa receipt: ten letters and digits, starting with a letter and holding at least two digits.
    ("[payment code]", re.compile(r"\b(?=(?:[A-Z]*\d){2})[A-Z][A-Z0-9]{9}\b")),
    # Phone, ID, card and account numbers: seven or more digits, also when grouped by spaces, dots or dashes.
    # Amounts such as 1,500,000 are grouped by commas and stay, and so do dates.
    (
        "[number]",
        re.compile(r"(?<!\w)(?!\d{4}-\d\d-\d\d\b)(?!\d{1,2}/\d{1,2}/\d{4}\b)\+?\(?\d(?:[ .()/-]{0,2}\d){6,}"),
    ),
)


def clean(text: str) -> str:
    """Normal form without invisible characters, which could hide digits or change the direction."""
    text = unicodedata.normalize("NFKC", text)
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c)[0] != "C")


def redact(text: str) -> str:
    text = clean(text)
    for label, pattern in _PATTERNS:
        text = pattern.sub(label, text)
    return text
