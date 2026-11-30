"""Whole-reference matching for compact managed notes and journal passages."""

import re
from typing import Optional, Pattern

_LITERAL_NUMBER_OR_CODE = re.compile(r"[+.−-]?[a-z0-9]+(?:[-_.,/][a-z0-9]+)*", re.I | re.ASCII)
_REFERENCE_WORD = re.compile(r"[a-z0-9]+(?:[-_/][a-z0-9]+)*", re.I | re.ASCII)
_QUANTITY = re.compile(r"[+.−-]?\d+(?:[.,]\d+)*(?:[a-z]+)?", re.I | re.ASCII)


def reference_pattern(query: str, *, include_quantities: bool = False) -> Optional[Pattern[str]]:
    """Recognize a lookup consisting solely of one reference such as RV-314."""
    if not any(char.isdigit() for char in query):
        return None
    if include_quantities:
        if not _LITERAL_NUMBER_OR_CODE.fullmatch(query):
            return None
    elif not _REFERENCE_WORD.fullmatch(query) or not any(char.isalpha() for char in query):
        return None
    # Slash-separated codes can each name an item. A suffix or decimal
    # belongs to its neighbor: RV-314-B is not RV-314, and 0.48mm is not 48mm.
    numeric_start = query[0].isdigit() or query[0] in ".+−-"
    start = r"(?<![a-z0-9.+−-])" if numeric_start else r"(?<![a-z0-9])"
    # The comma in 1,310mm belongs to the amount. Between two part numbers
    # such as 12-A1,15-A2 it separates complete references.
    quantity = _QUANTITY.fullmatch(query) is not None
    leading_comma = r"(?<![0-9],)" if quantity else ""
    trailing_comma = r"(?!,[0-9])" if quantity and query[-1].isdigit() else ""
    return re.compile(
        start
        + leading_comma
        + r"(?<![a-z0-9][-_.])"
        + re.escape(query)
        + r"(?![a-z0-9]|[-_.][a-z0-9])"
        + trailing_comma,
        re.I | re.ASCII,
    )
