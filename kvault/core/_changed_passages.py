"""Match literal phrases on available capture bodies and return a verifiable source span."""

import hashlib
from heapq import merge
import re
from collections import Counter
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import date, datetime
import os
from pathlib import Path
import stat
import subprocess
from typing import Any, Callable, Dict, Iterator, List, Optional, Pattern, Sequence, Set, Tuple

from kvault.core import events
from kvault.core.literal_reference import reference_pattern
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
        pieces = []
        for i, term in enumerate(terms):
            reference = reference_pattern(term, include_quantities=True)
            if reference is not None:
                # Each reference keeps its own boundaries within a longer literal, too.
                pieces.append("(?a:" + reference.pattern + ")")
                continue
            literal = re.escape(term)
            if i == 0 and re.match(r"\w", term[0]):
                literal = r"(?<!\w)" + literal
            if i == len(terms) - 1 and re.match(r"\w", term[-1]):
                literal += r"(?!\w)"
            pieces.append(literal)
        pattern = r"\s+".join(pieces)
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


_HEADER = re.compile(
    r"(?im)^(?:sender|from|to|cc|bcc|subject|sent|received|date(?:/time)?|source|message[- ]id)\s*:"
)


def _occurrences(body: str, pattern: Pattern[str], index: int) -> Iterator[Tuple[int, int, int]]:
    pos, previous_end = 0, -1
    while True:
        hit = pattern.search(body, pos)
        if hit is None:
            return
        pos = hit.start() + 1  # Overlapping repetitions can form the only fitting phrase.
        if hit.end() <= previous_end:
            continue
        start, end = hit.span()
        # Never clip a source token at a matched substring. "not-approved" and
        # "approved-pending-review" must keep their qualifications in the quote.
        while start > 0 and not body[start - 1].isspace():
            start -= 1
        while end < len(body) and not body[end].isspace():
            end += 1
        previous_end = end
        yield end, start, index


def _passage(
    body: str, patterns: List[Pattern[str]], width: int
) -> Optional[Tuple[int, int, List[int]]]:
    """Find a bounded span with the most requested phrases, tracking only one hit per phrase."""
    if not all(pattern.search(body) for pattern in patterns):
        return None
    latest: Dict[int, int] = {}
    best = None
    streams = [_occurrences(body, pattern, i) for i, pattern in enumerate(patterns)]
    for end, start, index in merge(*streams):
        latest[index] = start
        # At this right edge the most recent occurrence of each phrase needs the least space.
        fitting = [at for at in latest.values() if at >= end - width]
        if not fitting:
            continue
        count = len(fitting)
        if best and (
            count < best[0][0] or (count == best[0][0] and best[0][1] and index <= best[0][2])
        ):
            continue
        first = min(fitting)
        left = max(0, end - width, min(first - width // 4, len(body) - width))
        right = min(len(body), left + width)
        while 0 < left < first and not body[left - 1].isspace():
            left += 1
        while end < right < len(body) and not body[right].isspace():
            right -= 1
        line_start = body.rfind("\n", 0, start) + 1
        in_header = _HEADER.match(body, line_start, start + 1) is not None
        score = (count, not in_header, index, -left)
        if best is None or score > best[0]:
            best = (score, left, right)
            if count == len(patterns) and not in_header and index == len(patterns) - 1:
                break
    if best is None:
        return 0, 0, list(range(len(patterns)))
    _, left, right = best
    missing = []
    for i, pattern in enumerate(patterns):
        # Search the whole body, so the display boundary cannot create a literal match.
        hit = pattern.search(body, left)
        if hit is None or hit.end() > right:
            missing.append(i)
    return left, right, missing


def _working_bytes(root: Path, relative: Path, filenames: Dict[Path, Set[str]]) -> Optional[bytes]:
    """Check the body that the ordinary event reader can open, including checkout conversions."""
    try:
        with ExitStack() as stack:
            if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
                dirs = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                parent = os.open(root, dirs)
                stack.callback(os.close, parent)
                for part in relative.parts[:-1]:
                    parent = os.open(part, dirs, dir_fd=parent)
                    stack.callback(os.close, parent)
                if relative.parent not in filenames:
                    filenames[relative.parent] = set(os.listdir(parent))
                if relative.name not in filenames[relative.parent]:
                    return None
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                handle = stack.enter_context(
                    os.fdopen(os.open(relative.name, flags, dir_fd=parent), "rb")
                )
            else:
                path = root
                for part in relative.parts:
                    path /= part
                    if path.is_symlink():
                        return None
                if relative.parent not in filenames:
                    filenames[relative.parent] = set(os.listdir(path.parent))
                if relative.name not in filenames[relative.parent] or not path.is_file():
                    return None
                handle = stack.enter_context(path.open("rb"))
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_BLOB:
                return None
            data = handle.read(_MAX_BLOB + 1)
            return data if len(data) <= _MAX_BLOB else None
    except (OSError, ValueError):
        return None


def iter_changed_matches(
    root: Path,
    environment: Dict[str, str],
    before: Dict[str, str],
    after: Dict[str, str],
    current: Dict[str, str],
    locations: Dict[str, Path],
    dirty: Set[str],
    changed: List[str],
    patterns: List[Pattern[str]],
    width: int,
    together: bool,
    skipped: Counter,
) -> Iterator[Dict[str, Any]]:
    # The public event reader resolves an exact filename stem. A case- or Unicode-
    # normalizing filesystem can open a spelling it would never enumerate.
    filenames: Dict[Path, Set[str]] = {}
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
            snapshot_bytes = read(oid)
            record = _capture(snapshot_bytes, ident)
            if record is None:
                skipped["unreadable"] += 1
                continue
            if record.state not in _AVAILABLE:
                skipped["unavailable_disposition"] += 1
                continue
            current_bytes = snapshot_bytes if current_oid == oid else read(current_oid)
            present = record if current_oid == oid else _capture(current_bytes, ident)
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
            start, end, missing = span
            if together and missing:
                skipped["outside_passage"] += 1
                continue
            working_bytes = _working_bytes(root, locations[ident], filenames)
            if working_bytes != current_bytes:
                working = _capture(working_bytes, ident)
                if (
                    working is None
                    or working.state != present.state
                    or not present.agrees_with(working)
                ):
                    skipped["working_copy_mismatch"] += 1
                    continue
            item: Dict[str, Any] = {
                "event_id": ident,
                "change": "updated" if old_oid else "added",
                "before_blob": old_oid,
                "after_blob": oid,
                "state": record.state,
                **record.attribution,
                "body_sha256": hashlib.sha256(record.body.encode()).hexdigest(),
                "body_chars": len(record.body),
            }
            if present.state != record.state:
                item["current_state"] = present.state
            if missing:
                item["match_outside_passage"] = missing
            if end > start:
                item.update(start=start, end=end, passage=record.body[start:end])
            else:
                item["passage_omitted"] = "match_exceeds_passage_width"
            yield item
