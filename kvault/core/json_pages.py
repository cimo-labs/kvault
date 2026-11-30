"""Revision-checked text pages bounded by their actual CLI JSON representation."""

import json
import re
from typing import Any, Dict, Optional

from kvault.core.validation import ErrorCode, error_response

DEFAULT_BYTES = 16000
MIN_BYTES = 1024
MAX_BYTES = 128000


def json_bytes(data: Dict[str, Any]) -> int:
    # output_json uses ensure_ascii=True, two-space indentation and a final newline.
    return len(json.dumps(data, indent=2, default=str)) + 1


def budget_error(max_bytes: int) -> Optional[Dict[str, Any]]:
    if type(max_bytes) is not int or not MIN_BYTES <= max_bytes <= MAX_BYTES:
        return error_response(
            ErrorCode.VALIDATION_ERROR, f"max_bytes must be between {MIN_BYTES} and {MAX_BYTES}"
        )
    return None


def page_request_error(
    offset: int, max_bytes: int, expected_sha256: Optional[str]
) -> Optional[Dict[str, Any]]:
    error = budget_error(max_bytes)
    if error:
        return error
    if type(offset) is not int or offset < 0:
        return error_response(ErrorCode.VALIDATION_ERROR, "offset must be a nonnegative integer")
    if expected_sha256 is not None and (
        not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256)
    ):
        return error_response(
            ErrorCode.VALIDATION_ERROR, "expected_sha256 must be 64 lowercase hexadecimal digits"
        )
    if offset and not expected_sha256:
        return error_response(
            ErrorCode.VALIDATION_ERROR,
            "continuing at an offset requires expected_sha256 from the first read",
        )
    return None


def text_page(
    content: str,
    digest: str,
    *,
    offset: int,
    max_bytes: int,
    expected_sha256: Optional[str],
    kind: str,
) -> Dict[str, Any]:
    if expected_sha256 is not None and expected_sha256 != digest:
        return error_response(
            ErrorCode.WORKFLOW_ERROR,
            f"The {kind} changed. Restart at offset zero with its new revision.",
            details={"reason": f"{kind}_changed", "sha256": digest},
        )
    if offset > len(content):
        return error_response(
            ErrorCode.VALIDATION_ERROR, f"offset exceeds the length of the {kind}"
        )

    def page(end: int) -> Dict[str, Any]:
        return {
            "success": True,
            "sha256": digest,
            "offset": offset,
            "next_offset": end if end < len(content) else None,
            "total_chars": len(content),
            "content": content[offset:end],
        }

    # Every source character costs at least one output byte. Measure at most
    # the requested budget, even if the document is very large.
    lo, hi = offset, min(len(content), offset + max_bytes)
    if json_bytes(page(hi)) <= max_bytes:
        return page(hi)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if json_bytes(page(mid)) <= max_bytes:
            lo = mid
        else:
            hi = mid - 1
    return page(lo)
