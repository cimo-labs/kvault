"""Read the net changes in a Git-backed capture journal between two committed snapshots."""

import hashlib
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from kvault.core._changed_passages import PassageReadError, iter_changed_matches, phrase_patterns
from kvault.core.validation import ErrorCode, error_response

_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_MONTH = re.compile(r"[0-9]{4}-(?:0[1-9]|1[012])")
_DEFAULT_LIMIT = 10
_MAX_LIMIT = 50


class _HistoryError(Exception):
    pass


def _git_env() -> Dict[str, str]:
    # Repository selection comes only from the root bound by the caller.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
    return env


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "--literal-pathspecs", "-C", str(root), *args],
            env=_git_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
        )
    except OSError as exc:
        raise _HistoryError("Git is required to read committed capture changes.") from exc
    if check and result.returncode != 0:
        raise _HistoryError("The requested Git history is unavailable in this local checkout.")
    return result


def _ancestor(root: Path, older: str, newer: str) -> None:
    result = _git(root, "merge-base", "--is-ancestor", older, newer, check=False)
    if result.returncode == 1:
        raise _HistoryError("The requested snapshots do not share the required ancestor order.")
    if result.returncode:
        raise _HistoryError("The requested commits or their history are unavailable locally.")


def _head(root: Path) -> str:
    if _git(root, "rev-parse", "--is-inside-work-tree").stdout.strip() != b"true":
        raise _HistoryError("A checked-out Git-backed vault is required.")
    return _git(root, "rev-parse", "--verify", "HEAD^{commit}").stdout.decode("ascii").strip()


def event_checkpoint(root: Path) -> Dict[str, Any]:
    """Identify the committed starting point for a future review without modifying the vault."""
    try:
        return {"success": True, "commit": _head(root)}
    except _HistoryError as exc:
        return error_response(ErrorCode.WORKFLOW_ERROR, str(exc))


def _archive(
    root: Path, commit: str
) -> Tuple[Dict[str, str], Dict[str, int], Set[str], Dict[str, Path]]:
    # ls-tree paths and its pathspec are relative to root even when the vault is
    # nested inside a larger repository. Never follow paths into the filesystem.
    prefix = b".kvault/events/"
    internal = _git(root, "ls-tree", "-z", commit, "--", ".kvault").stdout
    if internal and not internal.startswith(b"040000 tree "):
        raise _HistoryError("The committed .kvault path is not a directory.")
    data = _git(root, "ls-tree", "-r", "-z", commit, "--", ".kvault/events").stdout
    records: Dict[str, str] = {}
    locations: Dict[str, Path] = {}
    skipped: Counter = Counter()
    duplicates = set()
    for entry in data.split(b"\0"):
        if not entry:
            continue
        attr, path = entry.split(b"\t", 1)
        mode, kind, oid = attr.split()
        if not path.startswith(prefix):
            raise _HistoryError("The committed capture archive is not a directory.")
        parts = path[len(prefix) :].split(b"/")
        if len(parts) == 1 and _MONTH.fullmatch(os.fsdecode(parts[0])):
            raise _HistoryError("A committed capture month is not a directory.")
        if not path.endswith(b".md"):
            continue
        if len(parts) != 2 or not _MONTH.fullmatch(os.fsdecode(parts[0])):
            skipped["unexpected_path"] += 1
            # The ordinary event reader also searches non-calendar folders one
            # level below events. A second name there makes a citation ambiguous.
            if len(parts) == 2:
                duplicates.add(os.fsdecode(parts[1][:-3]))
            continue
        try:
            ident = parts[1][:-3].decode("utf-8")
        except UnicodeDecodeError:
            ident = ""
        if not ident or ident in (".", "..") or not ident.isprintable() or "\\" in ident:
            skipped["invalid_id"] += 1
            continue
        if ident in records:
            duplicates.add(ident)
        # Flag ambiguous identities even if one copy is an inaccessible entry.
        records[ident] = oid.decode("ascii")
        locations[ident] = Path(os.fsdecode(path))
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            skipped["nonregular_entry"] += 1
            duplicates.add(ident)
    return records, dict(sorted(skipped.items())), duplicates, locations


def _dirty_ids(root: Path) -> Set[str]:
    # Git determines working-tree status. All returned text is read from Git blobs.
    archive = root / ".kvault" / "events"
    if archive.parent.is_symlink() or archive.is_symlink():
        raise _HistoryError("Linked capture archives cannot be used to reopen a passage.")
    if archive.is_dir():
        with os.scandir(archive) as months:
            if any(entry.is_symlink() for entry in months):
                raise _HistoryError("Linked archive entries prevent unambiguous event lookup.")
    tracked = _git(
        root,
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "--relative",
        "--name-only",
        "-z",
        "HEAD",
        "--",
        ".kvault/events",
    ).stdout
    staged = _git(
        root,
        "diff",
        "--cached",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "--relative",
        "--name-only",
        "-z",
        "HEAD",
        "--",
        ".kvault/events",
    ).stdout
    untracked = _git(root, "ls-files", "--others", "-z", "--", ".kvault/events").stdout
    # Git may deliberately skip checking these working-tree files. Their
    # committed bytes cannot attest that the locally available source agrees.
    flags = _git(root, "ls-files", "-v", "-z", "--", ".kvault/events").stdout
    unchecked = [
        entry[2:]
        for entry in flags.split(b"\0")
        if entry and (entry[:1] == b"S" or entry[:1].islower())
    ]
    ids = set()
    for path in (tracked + staged + untracked).split(b"\0") + unchecked:
        if path.endswith(b".md"):
            ids.add(os.fsdecode(path.rsplit(b"/", 1)[-1][:-3]))
    return ids


def _page(
    out: Dict[str, Any], rows: List[Dict[str, Any]], total: int, offset: int, max_bytes: int
) -> Dict[str, Any]:
    for row in rows:
        out["changes"].append(row)
        end = offset + len(out["changes"])
        out["next_offset"] = end if end < total else None
        if len(json.dumps(out, indent=2).encode()) + 1 <= max_bytes:
            continue
        if len(out["changes"]) > 1:
            out["changes"].pop()
            out["next_offset"] = end - 1
            break
        if "passage" in row:
            pointer = {k: v for k, v in row.items() if k not in ("start", "end", "passage")}
            pointer["passage_omitted"] = "byte_budget"
            out["changes"][0] = pointer
            if len(json.dumps(out, indent=2).encode()) + 1 <= max_bytes:
                break
        return error_response(
            ErrorCode.VALIDATION_ERROR,
            "Increase max_bytes to fit one capture pointer and its attribution.",
        )
    return out


def event_changes(
    root: Path,
    after_commit: str,
    *,
    through_commit: Optional[str] = None,
    limit: int = _DEFAULT_LIMIT,
    offset: int = 0,
    match: Optional[List[str]] = None,
    passage_chars: int = 360,
    together: bool = False,
    max_bytes: int = 4000,
    expected_match_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """List capture pointers added, changed or removed between two committed vault versions.

    Pointers identify filenames and Git blobs. They assert no current source disposition.
    A complete response describes the two committed trees, including imported old sources.
    """
    try:
        patterns = phrase_patterns([] if match is None else match)
    except ValueError as exc:
        return error_response(ErrorCode.VALIDATION_ERROR, str(exc))
    if type(together) is not bool or (together and not patterns):
        return error_response(ErrorCode.VALIDATION_ERROR, "together requires a match query")
    if expected_match_sha256 is not None and (
        not patterns
        or not isinstance(expected_match_sha256, str)
        or not re.fullmatch(r"[0-9a-f]{64}", expected_match_sha256)
    ):
        return error_response(
            ErrorCode.VALIDATION_ERROR,
            "expected_match_sha256 needs a match query and its result digest",
        )
    if patterns and offset and expected_match_sha256 is None:
        return error_response(
            ErrorCode.VALIDATION_ERROR, "Continue a matched page with its expected_match_sha256"
        )
    if type(passage_chars) is not int or not 80 <= passage_chars <= 2400:
        return error_response(
            ErrorCode.VALIDATION_ERROR, "passage_chars must be between 80 and 2400"
        )
    if type(max_bytes) is not int or not 1024 <= max_bytes <= 128000:
        return error_response(
            ErrorCode.VALIDATION_ERROR, "max_bytes must be between 1024 and 128000"
        )
    for name, value in (("after_commit", after_commit), ("through_commit", through_commit)):
        if value is None and name == "through_commit":
            continue
        if not isinstance(value, str) or not _COMMIT.fullmatch(value):
            return error_response(
                ErrorCode.VALIDATION_ERROR, f"{name} must be a full Git commit ID"
            )
    if type(limit) is not int or not 1 <= limit <= _MAX_LIMIT:
        return error_response(
            ErrorCode.VALIDATION_ERROR, f"limit must be between 1 and {_MAX_LIMIT}"
        )
    if type(offset) is not int or offset < 0:
        return error_response(ErrorCode.VALIDATION_ERROR, "offset must be a nonnegative integer")
    if offset and through_commit is None:
        return error_response(
            ErrorCode.VALIDATION_ERROR, "Pass the original through_commit when continuing a page"
        )
    try:
        root = Path(root).resolve(strict=True)
        head = _head(root)
        end = through_commit or head
        if len(after_commit) != len(head) or len(end) != len(head):
            return error_response(
                ErrorCode.VALIDATION_ERROR, "Use complete commit IDs for this Git repository"
            )
        # A digest can also name a tag/tree/blob. Accept literal commits only
        # and restrict both endpoints to history reachable from this checkout.
        for revision in {after_commit, end}:
            if _git(root, "cat-file", "-t", revision).stdout.strip() != b"commit":
                raise _HistoryError("Both endpoints must identify commits in this checkout.")
        if end != head:
            _ancestor(root, end, head)
        _ancestor(root, after_commit, end)
        first_snapshot = _archive(root, after_commit)
        end_snapshot = first_snapshot if after_commit == end else _archive(root, end)
        before, before_skips, bad_before, _ = first_snapshot
        after, after_skips, bad_after, _ = end_snapshot
    except _HistoryError as exc:
        return error_response(ErrorCode.WORKFLOW_ERROR, str(exc))
    except OSError:
        return error_response(ErrorCode.WORKFLOW_ERROR, "The bound vault root is unavailable.")
    ambiguous = bad_before | bad_after
    changed = sorted(
        ident
        for ident in (before.keys() | after.keys()) - ambiguous
        if before.get(ident) != after.get(ident)
    )
    out: Dict[str, Any] = {
        "success": True,
        "after_commit": after_commit,
        "through_commit": end,
        "total_changes": len(changed),
        "changes": [],
        "next_offset": None,
        "complete": not (ambiguous or before_skips or after_skips),
        "skipped": {
            "before": before_skips,
            "after": after_skips,
            "unavailable_ids": len(ambiguous),
        },
    }
    if patterns:
        try:
            current, current_skips, bad_current, locations = (
                _archive(root, head) if head != end else end_snapshot
            )
            dirty = _dirty_ids(root)
            excluded: Counter = Counter()
            page = []
            total = 0
            # The digest binds the ordered eligible sources; retain at most the
            # requested page of passages even when reviewing a large backfill.
            seed = [after_commit, end, match, passage_chars, together]
            fingerprint = hashlib.sha256(json.dumps(seed, separators=(",", ":")).encode())
            for row in iter_changed_matches(
                root,
                _git_env(),
                before,
                after,
                current,
                locations,
                dirty | bad_current,
                changed,
                patterns,
                passage_chars,
                together,
                excluded,
            ):
                identity = [row["event_id"], row["after_blob"], row.get("current_state")]
                fingerprint.update(b"\n" + json.dumps(identity, separators=(",", ":")).encode())
                if offset <= total < offset + limit:
                    page.append(row)
                total += 1
            if (
                dirty != _dirty_ids(root)
                or head != _git(root, "rev-parse", "HEAD").stdout.decode().strip()
            ):
                raise _HistoryError("The checkout changed during review. Repeat the request.")
        except (_HistoryError, PassageReadError, OSError) as exc:
            return error_response(ErrorCode.WORKFLOW_ERROR, str(exc))
        if current_skips or bad_current:
            out["skipped"]["current"] = current_skips
            out["skipped"]["unavailable_current_ids"] = len(bad_current)
        out.update(total_matches=total, matched_source_exclusions=dict(sorted(excluded.items())))
        digest = fingerprint.hexdigest()
        if expected_match_sha256 is not None and expected_match_sha256 != digest:
            return error_response(
                ErrorCode.WORKFLOW_ERROR,
                "The matching sources changed. Restart this review at offset zero.",
            )
        out["match_sha256"] = digest
        if (
            excluded.get("unreadable")
            or excluded.get("changed_since_snapshot")
            or excluded.get("working_copy_mismatch")
            or current_skips
            or bad_current
        ):
            out["complete"] = False
        return _page(out, page, total, offset, max_bytes)
    selected = []
    for ident in changed[offset : offset + limit]:
        old, new = before.get(ident), after.get(ident)
        selected.append(
            {
                "event_id": ident,
                "change": "added" if old is None else "removed" if new is None else "updated",
                "before_blob": old,
                "after_blob": new,
            }
        )
    return _page(out, selected, len(changed), offset, max_bytes)
