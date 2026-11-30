"""Match literal phrases on available capture bodies and return a verifiable source span."""

import hashlib
import re
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
import subprocess
from typing import Any, Callable, Dict, Iterator, List, Optional, Pattern, Sequence, Set, Tuple

from kvault.core import events
from kvault.core.frontmatter import FrontmatterError, parse_frontmatter_strict

# A short alert need not parse an arbitrarily large attachment. Counts disclose what was skipped.
_MAX_BLOB = 8 * 1024 * 1024
_AVAILABLE = {"pending", "promoted", "journal_only"}


class PassageReadError(RuntimeError):
    pass


@dataclass(frozen=True)
class Capture:
    state: str
    body: str
    attribution: Dict[str, str]
    source_metadata: Dict[str, Any]

    def agrees_with(self, other: "Capture") -> bool:
        """Filing or promotion can change the blob while leaving its evidence intact."""
        try:
            return self.body == other.body and self.source_metadata == other.source_metadata
        except RecursionError:
            return False


def phrase_patterns(phrases: Sequence[str]) -> List[Pattern[str]]:
    """Every requested literal phrase must match; whitespace can span wrapped lines."""
    if not isinstance(phrases, (list, tuple)) or len(phrases) > 8:
        raise ValueError("match must contain at most eight literal phrases")
    patterns = []
    for phrase in phrases:
        if not isinstance(phrase, str) or not phrase.strip() or len(phrase) > 256:
            raise ValueError("Each match phrase must contain 1 to 256 characters")
        terms = phrase.split()
        pattern = r"\s+".join(re.escape(term) for term in terms)
        # A suffix such as "-A" names a different part. A slash between two
        # whole identifiers (or whitespace around a dash) remains a delimiter.
        identifier = len(terms) == 1 and re.search(r"\d", phrase) and re.search(r"\w-\w", phrase)
        if re.match(r"\w", terms[0][0]):
            pattern = (r"(?<!\w-)(?<!\w)" if identifier else r"(?<!\w)") + pattern
        if re.match(r"\w", terms[-1][-1]):
            pattern += r"(?!\w|-\w)" if identifier else r"(?!\w)"
        patterns.append(re.compile(pattern, re.IGNORECASE))
    return patterns


@contextmanager
def read_blobs(root: Path, env: Dict[str, str]) -> Iterator[Callable[[str], Optional[bytes]]]:
    """One local Git process, with bounded memory even for an oversized candidate."""

    try:
        proc = subprocess.Popen(
            ["git", "--no-replace-objects", "-C", str(root), "cat-file", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        )
    except OSError as exc:
        raise PassageReadError("Git is required to open committed captures.") from exc
    assert proc.stdin is not None and proc.stdout is not None
    writer, reader = proc.stdin, proc.stdout

    def read(oid: str) -> Optional[bytes]:
        writer.write(oid.encode("ascii") + b"\n")
        writer.flush()
        header = reader.readline().split()
        if len(header) == 2 and header[1] == b"missing":
            return None
        if len(header) != 3 or header[:2] != [oid.encode("ascii"), b"blob"]:
            raise PassageReadError("Git could not verify a required capture blob.")
        size = int(header[2])
        raw = None
        if size <= _MAX_BLOB:
            raw = reader.read(size)
            if len(raw) != size:
                raise PassageReadError("Git returned an incomplete capture.")
        else:
            while size:
                chunk = reader.read(min(1024 * 1024, size))
                if not chunk:
                    raise PassageReadError("Git returned an incomplete capture.")
                size -= len(chunk)
        if reader.read(1) != b"\n":
            raise PassageReadError("Git returned an incomplete capture.")
        return raw

    try:
        yield read
    finally:
        try:
            writer.close()
        finally:
            reader.close()
            proc.wait()


def _capture(raw: Optional[bytes], ident: str) -> Optional[Capture]:
    if raw is None:
        return None
    try:
        text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        meta, body = parse_frontmatter_strict(text)
    except (UnicodeError, FrontmatterError, RecursionError, TypeError, ValueError):
        return None
    if meta.get("id") != ident:
        return None
    state = meta.get("status")
    resolution = meta.get("resolution")
    if state == "resolved" and isinstance(resolution, dict):
        state = resolution.get("outcome")
        if not isinstance(state, str) or state not in events.ALL_OUTCOMES:
            return None
    elif state != "pending" or resolution:
        return None
    info = {}
    for key in ("source", "captured_at", "occurred_at", "sensitivity"):
        value = meta.get(key)
        if value is not None and not isinstance(value, (str, date)):
            return None
        if isinstance(value, (date, datetime)):
            value = value.isoformat()
        if isinstance(value, str) and value:
            info[key] = value if len(value) <= 160 else value[:159] + "…"
    source_metadata = {k: v for k, v in meta.items() if k not in ("status", "resolution")}
    return Capture(state, body, info, source_metadata)


def _passage(body: str, patterns: List[Pattern[str]], width: int) -> Optional[Tuple[int, int]]:
    # Favor a short span containing multiple requested phrases, including a phrase
    # from the authored body when the first occurrence is an email subject/header.
    spans = []
    for i, pattern in enumerate(patterns):
        found = False
        for j, hit in enumerate(pattern.finditer(body)):
            found = True
            spans.append((hit.start(), hit.end(), i))
            if j == 31:
                break
        if not found:
            return None
    best = None
    for start, stop, term in spans:
        if stop - start > width:
            continue
        left = max(0, min(start - width // 4, len(body) - width))
        left = max(left, stop - width)
        right = min(len(body), left + width)
        while 0 < left < start and not body[left - 1].isspace():
            left += 1
        while stop < right < len(body) and not body[right].isspace():
            right -= 1
        covered = {k for a, b, k in spans if left <= a and b <= right}
        line_start = body.rfind("\n", 0, start) + 1
        header = re.match(
            r"(?i)(?:sender|from|to|cc|bcc|subject|sent|received|date(?:/time)?|source|message[- ]id)\s*:",
            body[line_start : start + 1],
        )
        # Later arguments can identify the desired field after an ID or a name.
        score = (len(covered), not bool(header), term, -left)
        if best is None or score > best[0]:
            best = (score, left, right)
    if best:
        return best[1], best[2]
    return (0, 0)


def changed_matches(
    root: Path,
    environment: Dict[str, str],
    before: Dict[str, str],
    after: Dict[str, str],
    current: Dict[str, str],
    dirty: Set[str],
    changed: List[str],
    patterns: List[Pattern[str]],
    width: int,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    hits = []
    skipped: Counter = Counter()
    with read_blobs(root, environment) as read:
        for ident in changed:
            oid = after.get(ident)
            if oid is None:
                skipped["removed"] += 1
                continue
            current_oid = current.get(ident)
            if ident in dirty or current_oid is None:
                skipped["changed_since_snapshot"] += 1
                continue
            record = _capture(read(oid), ident)
            if record is None:
                skipped["unreadable"] += 1
                continue
            if record.state not in _AVAILABLE:
                skipped["unavailable_disposition"] += 1
                continue
            present = record if current_oid == oid else _capture(read(current_oid), ident)
            if (
                present is None
                or present.state not in _AVAILABLE
                or not record.agrees_with(present)
            ):
                skipped["changed_since_snapshot"] += 1
                continue
            span = _passage(record.body, patterns, width)
            if span is None:
                continue
            old_oid = before.get(ident)
            if old_oid:
                old = _capture(read(old_oid), ident)
                if old and old.state in _AVAILABLE and old.agrees_with(record):
                    skipped["unchanged_body"] += 1
                    continue
            start, end = span
            item: Dict[str, Any] = {
                "event_id": ident,
                "change": "updated" if old_oid else "added",
                "before_blob": old_oid,
                "after_blob": oid,
                "state": record.state,
                **record.attribution,
                "body_sha256": hashlib.sha256(record.body.encode()).hexdigest(),
            }
            if present.state != record.state:
                item["current_state"] = present.state
            if end > start:
                item.update(start=start, end=end, passage=record.body[start:end])
            else:
                item["passage_omitted"] = "match_exceeds_passage_width"
            hits.append(item)
    return hits, dict(sorted(skipped.items()))
