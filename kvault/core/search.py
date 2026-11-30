"""Structured lexical search for kvault nodes.

The default backend is intentionally stateless and file-native: scan visible
``_summary.md`` files, score fielded lexical matches, and return node hits.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Pattern, Sequence, Set, Tuple

from kvault.core import notes as nt
from kvault.core import structure as st
from kvault.core.conventions import is_background_child
from kvault.core.frontmatter import parse_frontmatter

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_REFERENCE_WORD = re.compile(r"[a-z0-9]+(?:[-_/][a-z0-9]+)*", re.I | re.ASCII)
_H_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*$", re.MULTILINE)
_SNIPPET_MAX_CHARS = 440
#: Snippet length in compact results: one line, enough to recognise the hit.
COMPACT_SNIPPET_CHARS = 120
#: Characters of each loose Markdown file read to test the query.
_LOOSE_READ_CHARS = 1_000_000
KINDS = ("root", "category", "entity")
#: Fields whose match on an ancestor is usually a propagated copy of a
#: descendant's fact. A match on path/title/aliases anchors the node itself.
_PROPAGATED_FIELDS = frozenset({"body", "headings"})
#: An ancestor is collapsed only when a kept strict descendant carries at
#: least this share of its score — a 1-point child must not evict a rollup
#: that genuinely holds the fact.
_COLLAPSE_SCORE_RATIO = 0.5


@dataclass(frozen=True)
class SearchDocument:
    """A searchable kvault node summary."""

    path: str
    kind: str
    title: str
    aliases: List[str]
    headings: List[str]
    content: str
    summary_path: str
    last_updated: str
    #: Under a background child such as ``deep_context/`` (parked or supporting
    #: material): folded into the node that keeps it when that node matches
    #: about as well.
    background: bool = False


@dataclass(frozen=True)
class SearchResult:
    """A ranked search hit."""

    path: str
    kind: str
    title: str
    score: float
    matched_fields: List[str]
    snippet: str
    summary_path: str
    last_updated: str
    content: Optional[str] = None
    content_truncated: Optional[bool] = None
    content_omitted_reason: Optional[str] = None

    def to_dict(self, compact: bool = False) -> Dict[str, Any]:
        data: Dict[str, Any]
        if compact:
            # About a quarter of the full shape: what an agent needs to pick
            # the hit worth reading (0.16; a 10-hit full result is ~9 KB).
            data = {
                "path": self.path,
                "title": self.title,
                "kind": self.kind,
                "last_updated": self.last_updated,
                "snippet": self.snippet,
            }
        else:
            data = {
                "path": self.path,
                "kind": self.kind,
                "title": self.title,
                "score": self.score,
                "matched_fields": self.matched_fields,
                "snippet": self.snippet,
                "summary_path": self.summary_path,
                "last_updated": self.last_updated,
            }
        if self.content is not None:
            data["content"] = self.content
            data["content_truncated"] = bool(self.content_truncated)
            # Without this, content="" + content_truncated=True is emitted both
            # for "the shared budget ran out before this result" and "cut at the
            # per-result cap" — and a caller cannot tell either from an empty
            # node. That ambiguity made content_truncated uninterpretable.
            if self.content_omitted_reason:
                data["content_omitted_reason"] = self.content_omitted_reason
        return data


def _keeper(path: str) -> str:
    """The node that keeps a background path: everything before its first
    background segment (``a/deep_context/b`` -> ``a``)."""
    parts = path.split("/")
    for index, part in enumerate(parts):
        if is_background_child(part):
            return "/".join(parts[:index]) or "."
    return path


def search_nodes(
    kg_root: Path,
    query: str,
    limit: int = 10,
    include_content: bool = False,
    content_max_chars: int = 6000,
    total_max_chars: int = 20000,
    collapse: bool = True,
    kinds: Optional[Sequence[str]] = None,
    path_prefix: Optional[str] = None,
    compact: bool = False,
    snippet_chars: Optional[int] = None,
    include_background: bool = False,
) -> Dict[str, Any]:
    """Search visible kvault nodes and return ranked results.

    Nodes under ``deep_context/`` (a duplicate parked under its keeper, or
    the keeper's long-form notes) are background (0.17). A background match
    is folded into its keeper when the keeper scores at least half as much
    (the collapse rule's ratio) and is on the returned page, and the note
    lists it; a stronger one is returned, since a fact may live only in the
    notes. Of 25 queries taken from notes text on a real KB whose notes node
    was in the top five, folding whenever the keeper matched at all kept 7
    there; this rule keeps 21, and for the other 4 the keeper is shown and
    the note names the notes node. ``include_background`` returns every
    match. Before, a parked copy
    competed with its keeper and could collapse the keeper's parents out of
    the results. Paths in ``.kvaultignore`` are never searched.

    ``compact`` returns ``path``, ``title``, ``kind``, ``last_updated`` and a
    one-line snippet per hit (``COMPACT_SNIPPET_CHARS`` unless
    ``snippet_chars`` says otherwise). ``last_updated`` is the node's
    frontmatter ``updated`` date, falling back to ``created`` and then the
    file time (on a git clone the file time is the clone date).

    The result reports its own blind spots: ``total_matched`` vs ``count``
    when ``limit`` cut the list, a ``truncated`` note when the shared content
    budget ran out, a ``truncated`` note naming collapsed ancestors, and a
    ``skipped`` note for files that could not be read.

    ``collapse`` (default on) drops a root/category hit that only repeats a
    descendant's fact: its matched fields are body/headings only, and a kept
    strict descendant — not a background child such as ``deep_context/`` —
    scores at least half as much. Anchored matches (path/title/aliases) are
    never collapsed. ``kinds`` and ``path_prefix`` restrict individual
    document scoring. IDF stays corpus-wide.
    """
    query = query.strip()
    if not query:
        return {"query": query, "count": 0, "total_matched": 0, "results": []}
    snippet_max = (
        max(0, snippet_chars)
        if snippet_chars is not None
        else (COMPACT_SNIPPET_CHARS if compact else _SNIPPET_MAX_CHARS)
    )

    documents, unreadable = _scan_documents(kg_root)
    hidden_background = 0
    query_tokens = _tokens(query)
    if not query_tokens:
        return {"query": query, "count": 0, "total_matched": 0, "results": []}
    reference = _reference_pattern(query)

    wanted_kinds = {k.strip().lower() for k in kinds or () if k and k.strip()}
    prefix = _normalize_prefix(path_prefix)
    candidates = documents
    if wanted_kinds:
        candidates = [doc for doc in candidates if doc.kind in wanted_kinds]
    if prefix is not None and prefix != ".":
        candidates = [doc for doc in candidates if _under_prefix(doc.path, prefix)]

    # Keep scores comparable across scopes. Only eligible nodes need an individual score.
    idf = _idf(documents, query_tokens) if candidates else {}
    scored: List[Tuple[float, SearchDocument, Set[str]]] = []
    for doc in candidates:
        score, matched_fields = _score_document(doc, query, query_tokens, idf)
        if score > 0:
            scored.append((score, doc, matched_fields))

    collapsed_by: Dict[str, str] = {}
    if collapse:
        scored, collapsed_by = _collapse_ancestors(scored, page_size=limit)
    collapsed_paths = sorted(collapsed_by, key=_depth)

    # Deeper (more specific) first on equal score; root is depth 0.
    scored.sort(key=lambda item: (-item[0], -_depth(item[1].path), item[1].path))
    folded: List[Tuple[float, str]] = []
    if not include_background:
        scored, folded = _fold_background(scored, page_size=limit)
        hidden_background = len(folded)
    total_matched = len(scored)
    results: List[SearchResult] = []
    remaining_total = max(0, total_max_chars)
    budget_exhausted = False
    for score, doc, matched_fields in scored[: max(limit, 0)]:
        content: Optional[str] = None
        truncated: Optional[bool] = None
        omitted_reason: Optional[str] = None
        if include_content:
            budget_bound = remaining_total < max(0, content_max_chars)
            cap = min(max(0, content_max_chars), remaining_total)
            content, truncated = _truncate(doc.content, cap)
            remaining_total -= len(content)
            if not doc.content:
                omitted_reason = "empty_node"
            elif truncated:
                omitted_reason = "total_budget_exhausted" if budget_bound else "content_max_chars"
                if budget_bound:
                    budget_exhausted = True
        results.append(
            SearchResult(
                path=doc.path,
                kind=doc.kind,
                title=doc.title,
                score=round(score, 3),
                matched_fields=sorted(matched_fields),
                snippet=_snippet(doc, query_tokens, reference, max_chars=snippet_max),
                summary_path=doc.summary_path,
                last_updated=doc.last_updated,
                content=content,
                content_truncated=truncated,
                content_omitted_reason=omitted_reason,
            )
        )

    notes: List[Dict[str, Any]] = []
    if unreadable:
        shown = ", ".join(e["path"] for e in unreadable[:3])
        more = f" (+{len(unreadable) - 3} more)" if len(unreadable) > 3 else ""
        notes.append(
            nt.note(
                "skipped",
                f"{len(unreadable)} summary file(s) could not be read and were "
                f"excluded from the search: {shown}{more}",
                detail={"files": unreadable[:10]},
                why="an unreadable or undecodable file is excluded rather than aborting the search",
                next_step="repair or re-encode the listed files (UTF-8), then re-run",
            )
        )
    try:
        loose = _loose_markdown(kg_root, query_tokens, prefix)
    except (OSError, RuntimeError):
        loose = None  # the blind-spot report is best effort; it never fails a search
    if loose is not None:
        count, matching = loose
        text = f"{count} Markdown file(s) outside the node layout are not searched"
        if matching:
            text += f"; {len(matching)} contain the query: " + ", ".join(matching[:3])
            if len(matching) > 3:
                text += f" (+{len(matching) - 3} more)"
        notes.append(
            nt.note(
                "truncated",
                text,
                detail={"kind": "not_indexed", "loose_markdown": count, "matching": matching[:5]},
                why="search indexes node summaries; a loose file is invisible to it and to tree",
                next_step="read a matching file with kvault read-summary <file> (MCP "
                "kvault_read_summary); kvault plan adopts legacy node files as nodes",
            )
        )
    if hidden_background:
        folded_paths = [path for _, path in sorted(folded, reverse=True)[:3]]
        more = (
            f" (+{hidden_background - len(folded_paths)} more)"
            if hidden_background > len(folded_paths)
            else ""
        )
        notes.append(
            nt.note(
                "truncated",
                f"{hidden_background} match(es) under deep_context/ folded into the node "
                f"that keeps them, which matched about as well: {', '.join(folded_paths)}{more}",
                detail={"kind": "background", "hidden": hidden_background, "paths": folded_paths},
                next_step="read one of these paths, or re-run with include_background "
                "(CLI --include-background) to list them all",
            )
        )
    if total_matched > len(results):
        notes.append(
            nt.note(
                "truncated",
                f"showing {len(results)} of {total_matched} matches",
                detail={"total_matched": total_matched, "limit": limit},
                next_step=f'kvault search "{query}" --limit {total_matched}',
            )
        )
    if budget_exhausted:
        notes.append(
            nt.note(
                "truncated",
                "shared content budget exhausted — later results carry partial or no content",
                detail={"total_max_chars": total_max_chars},
                next_step="re-run with --max-total-chars raised, or a smaller --limit",
            )
        )
    if collapsed_paths:
        shown = ", ".join(collapsed_paths[:3])
        more = f" (+{len(collapsed_paths) - 3} more)" if len(collapsed_paths) > 3 else ""
        # Compact results carry the count only: the path lists were ~2 KB of a
        # 5 KB compact result, and the note text already names the first three.
        collapse_detail: Dict[str, Any] = {"collapsed": len(collapsed_paths)}
        if not compact:
            collapse_detail["collapsed_paths"] = collapsed_paths[:10]
            collapse_detail["collapsed_by"] = {p: collapsed_by[p] for p in collapsed_paths[:10]}
        notes.append(
            nt.note(
                "truncated",
                f"collapsed {len(collapsed_paths)} ancestor hit(s) that only repeat a "
                f"descendant's match: {shown}{more}",
                detail=collapse_detail,
                why="a propagated fact appears in every ancestor summary; the deepest node is canonical",
                next_step=f'kvault search "{query}" --no-collapse',
            )
        )

    if compact:
        # A compact result is read inline by agents whose clients spill output
        # above ~4 KB: a note keeps its code, its text and what to do next;
        # why, level and the structured detail (the text carries it) come
        # only with compact=false (0.17).
        notes = [
            {k: v for k, v in entry.items() if k in ("code", "text", "next")} for entry in notes
        ]
    out: Dict[str, Any] = {
        "query": query,
        "did": f"matched {total_matched} node(s), returning {len(results)}",
        "count": len(results),
        "total_matched": total_matched,
        "limit": limit,
        "collapsed": len(collapsed_paths),
    }
    if collapsed_paths and not compact:
        out["collapsed_paths"] = collapsed_paths[:10]
        out["collapsed_by"] = {p: collapsed_by[p] for p in collapsed_paths[:10]}
    if wanted_kinds:
        out["kinds"] = sorted(wanted_kinds)
    if prefix is not None:
        out["path_prefix"] = prefix
    if compact:
        out["compact"] = True
    if notes:
        out["notes"] = notes
    if include_content:
        out["budget"] = {
            "content_max_chars": content_max_chars,
            "total_max_chars": total_max_chars,
            "content_chars_returned": max(0, total_max_chars) - remaining_total,
            "exhausted": budget_exhausted,
        }
    # Bulk payload last: over MCP, key order is reading order.
    out["results"] = [result.to_dict(compact=compact) for result in results]
    return out


def _loose_markdown(
    kg_root: Path, query_tokens: Sequence[str], prefix: Optional[str]
) -> Optional[Tuple[int, List[str]]]:
    """``(count, matching)`` for Markdown files search cannot see, or None if none.

    The files LOOSE: reports (``_``-prefixed internals and ignored paths
    excluded), restricted to *prefix*; *matching* are those containing every
    query token. On a real 1,000-node KB, 43 such files were invisible to
    every search, with nothing saying so.
    """
    root = Path(kg_root)
    files = [
        f
        for f in st.loose_files(root, st.load_ignore(root))
        if f.endswith(".md")
        and not f.rsplit("/", 1)[-1].startswith("_")
        and (prefix is None or _under_prefix(f, prefix))
    ]
    if not files:
        return None
    wanted = set(query_tokens)
    matching: List[str] = []
    for f in files:
        if not st.inside_root(root / f, root):
            continue  # a symlink out of the KB: counted, never read
        try:
            with open(root / f, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read(_LOOSE_READ_CHARS)  # a 33 MB file must not slow every search
        except OSError:
            continue
        if wanted <= set(_tokens(text)):
            matching.append(f)
    return len(files), matching


def _depth(path: str) -> int:
    return 0 if path == "." else path.count("/") + 1


def _normalize_prefix(path_prefix: Optional[str]) -> Optional[str]:
    if path_prefix is None:
        return None
    prefix = path_prefix.strip().strip("/")
    return "." if prefix in ("", ".") else prefix


def _under_prefix(path: str, prefix: str) -> bool:
    if prefix == ".":
        return True
    return path == prefix or path.startswith(prefix + "/")


def _is_strict_descendant(candidate: str, ancestor: str) -> bool:
    if candidate == ancestor:
        return False
    return ancestor == "." or candidate.startswith(ancestor + "/")


_Scored = Tuple[float, SearchDocument, Set[str]]


def _sort_key(item: _Scored) -> Tuple[float, int, str]:
    return (-item[0], -_depth(item[1].path), item[1].path)


def _justifier(item: _Scored, pool: List[_Scored]) -> Optional[str]:
    """Path of the best kept strict descendant that justifies collapsing *item*."""
    score, doc, matched = item
    if doc.kind not in ("root", "category") or not matched or not matched <= _PROPAGATED_FIELDS:
        return None
    candidates = [
        (other_score, other.path)
        for other_score, other, _ in pool
        if _is_strict_descendant(other.path, doc.path)
        and not any(is_background_child(part) for part in other.path.split("/"))
        and other_score >= _COLLAPSE_SCORE_RATIO * score
    ]
    if not candidates:
        return None
    return max(candidates)[1]


def _fold_background(
    scored: List[_Scored], page_size: int = 0
) -> Tuple[List[_Scored], List[Tuple[float, str]]]:
    """Fold background matches into keepers that match about as well (0.17).

    *scored* is ranked. A match under ``deep_context/`` is folded when its
    keeper scored at least ``_COLLAPSE_SCORE_RATIO`` as much and, with
    ``page_size`` > 0, lands on the returned page: folding into a keeper the
    caller never sees would drop the best match from the result. Such
    matches are restored (to a fixed point; the folded set only shrinks).
    Returns the kept list, still ranked, and the folded ``(score, path)``.
    """
    best = {item[1].path: item[0] for item in scored}
    folded = {
        item[1].path
        for item in scored
        if item[1].background
        and _keeper(item[1].path) in best
        and best[_keeper(item[1].path)] >= _COLLAPSE_SCORE_RATIO * item[0]
    }
    while page_size > 0 and folded:
        page = [item[1].path for item in scored if item[1].path not in folded][:page_size]
        restore = {path for path in folded if _keeper(path) not in page}
        if not restore:
            break
        folded -= restore
    kept = [item for item in scored if item[1].path not in folded]
    return kept, sorted(((best[path], path) for path in folded), reverse=True)


def _collapse_ancestors(
    scored: List[_Scored], page_size: int = 0
) -> Tuple[List[_Scored], Dict[str, str]]:
    """Drop ancestor hits that only echo a kept descendant's match.

    Processed deepest-first so a descendant's own fate is settled before it
    is allowed to justify collapsing an ancestor. When ``page_size`` > 0 the
    justifying descendant must itself land inside the returned page:
    evicting a rollup for a node the caller never sees would lose the fact
    from the result entirely, so such ancestors are reinstated (iterated to
    a fixed point; the reinstated set only grows, so this terminates).
    """
    kept: List[_Scored] = []
    collapsed: Dict[str, str] = {}
    for item in sorted(scored, key=lambda it: -_depth(it[1].path)):
        justifier = _justifier(item, kept)
        if justifier is not None:
            collapsed[item[1].path] = justifier
            continue
        kept.append(item)
    if page_size > 0:
        by_path = {it[1].path: it for it in scored}
        while True:
            page = {it[1].path for it in sorted(kept, key=_sort_key)[:page_size]}
            page_pool = [it for it in kept if it[1].path in page]
            reinstate = [path for path in collapsed if _justifier(by_path[path], page_pool) is None]
            if not reinstate:
                break
            for path in reinstate:
                kept.append(by_path[path])
                del collapsed[path]
    return kept, collapsed


def scan_search_documents(kg_root: Path) -> List[SearchDocument]:
    """Return searchable documents for every visible ``_summary.md`` node."""
    return _scan_documents(kg_root)[0]


def _scan_documents(kg_root: Path) -> Tuple[List[SearchDocument], List[Dict[str, str]]]:
    """Scan visible nodes, reporting unreadable files instead of hiding them.

    ``UnicodeDecodeError`` is caught explicitly: it is a ``ValueError``, not an
    ``OSError``, so one non-UTF-8 ``_summary.md`` used to crash the entire
    search with a traceback.
    """
    kg_root = Path(kg_root)
    documents: List[SearchDocument] = []
    unreadable: List[Dict[str, str]] = []
    ignore = st.load_ignore(kg_root)
    for summary_path in sorted(kg_root.rglob("_summary.md")):
        try:
            rel_summary = summary_path.relative_to(kg_root)
        except ValueError:
            continue
        if _is_hidden(rel_summary.parts):
            continue

        node_path = (
            "." if summary_path.parent == kg_root else str(summary_path.parent.relative_to(kg_root))
        )
        if node_path != "." and st.is_ignored(node_path, ignore):
            continue
        if not st.inside_root(summary_path, kg_root):
            # a _summary.md symlinked out of the KB is never read
            unreadable.append({"path": str(rel_summary), "error": "outside_kb"})
            continue
        try:
            raw = summary_path.read_text()
        except (OSError, UnicodeDecodeError) as exc:
            unreadable.append({"path": str(rel_summary), "error": type(exc).__name__})
            continue
        meta, body = parse_frontmatter(raw)
        content = body if meta else raw
        title = _title(node_path, meta, content)
        documents.append(
            SearchDocument(
                path=node_path,
                kind=_kind(kg_root, node_path),
                title=title,
                aliases=[str(alias) for alias in meta.get("aliases", []) if alias is not None],
                headings=_headings(content),
                content=content,
                summary_path=str(rel_summary),
                last_updated=_meta_date(meta) or _mtime_date(summary_path),
                background=any(is_background_child(part) for part in node_path.split("/")),
            )
        )
    return documents, unreadable


def _score_document(
    doc: SearchDocument,
    query: str,
    query_tokens: Sequence[str],
    idf: Dict[str, float],
) -> Tuple[float, Set[str]]:
    query_norm = _normalize_text(query)
    path_norm = _normalize_text(doc.path.replace("/", " ").replace("_", " "))
    title_norm = _normalize_text(doc.title)
    aliases_norm = _normalize_text(" ".join(doc.aliases))
    headings_norm = _normalize_text(" ".join(doc.headings))
    body_norm = _normalize_text(doc.content)

    score = 0.0
    matched_fields: Set[str] = set()

    score += _phrase_score(query_norm, path_norm, "path", matched_fields, exact=80.0, contains=45.0)
    score += _phrase_score(
        query_norm, title_norm, "title", matched_fields, exact=75.0, contains=40.0
    )
    score += _phrase_score(
        query_norm, aliases_norm, "aliases", matched_fields, exact=70.0, contains=36.0
    )
    score += _phrase_score(
        query_norm, headings_norm, "headings", matched_fields, exact=32.0, contains=24.0
    )
    score += _phrase_score(query_norm, body_norm, "body", matched_fields, exact=0.0, contains=18.0)

    fields = {
        "path": (path_norm, 8.0),
        "title": (title_norm, 6.0),
        "aliases": (aliases_norm, 6.0),
        "headings": (headings_norm, 4.0),
        "body": (body_norm, 1.0),
    }
    # Normalization already separates the original tokens with single spaces.
    # Count only the words this query needs, once per field.
    wanted = set(query_tokens)
    field_counts = [
        (field_name, weight, Counter(word for word in field_text.split() if word in wanted))
        for field_name, (field_text, weight) in fields.items()
    ]
    for token in query_tokens:
        token_idf = idf.get(token, 1.0)
        for field_name, weight, counts in field_counts:
            count = counts[token]
            if count:
                matched_fields.add(field_name)
                score += token_idf * weight * (count / (count + 1.2))

    return score, matched_fields


def _phrase_score(
    query: str,
    field_text: str,
    field_name: str,
    matched_fields: Set[str],
    exact: float,
    contains: float,
) -> float:
    if not query or not field_text:
        return 0.0
    if query == field_text and exact:
        matched_fields.add(field_name)
        return exact
    # Whole tokens only (0.17): "ai" used to match inside "email" and "detail",
    # earning the phrase bonus and blocking ancestor collapse.
    if f" {query} " in f" {field_text} ":
        matched_fields.add(field_name)
        return contains
    return 0.0


def _idf(documents: Sequence[SearchDocument], query_tokens: Sequence[str]) -> Dict[str, float]:
    n = max(len(documents), 1)
    wanted = set(query_tokens)
    frequencies: Counter[str] = Counter()
    for doc in documents:
        corpus = " ".join(
            [doc.path, doc.title, " ".join(doc.aliases), " ".join(doc.headings), doc.content]
        )
        frequencies.update(wanted.intersection(_tokens(corpus)))
    return {token: math.log((n + 1) / (frequencies[token] + 1)) + 1.0 for token in wanted}


def _reference_pattern(query: str) -> Optional[Pattern[str]]:
    """Recognize a lookup consisting solely of one reference such as RV-314."""
    if not (
        _REFERENCE_WORD.fullmatch(query)
        and any(char.isalpha() for char in query)
        and any(char.isdigit() for char in query)
    ):
        return None
    # Slash-separated codes can each name an item. A suffix or decimal
    # belongs to its neighbor: RV-314-B is not RV-314, and 0.48mm is not 48mm.
    start = r"(?<![a-z0-9.+-])" if query[0].isdigit() else r"(?<![a-z0-9])"
    return re.compile(
        start + r"(?<![a-z0-9][-_.])" + re.escape(query) + r"(?![a-z0-9]|[-_.][a-z0-9])",
        re.I | re.ASCII,
    )


def _snippet(
    doc: SearchDocument,
    query_tokens: Sequence[str],
    reference: Optional[Pattern[str]],
    max_chars: int = _SNIPPET_MAX_CHARS,
) -> str:
    if max_chars <= 0:
        return ""
    text = re.sub(r"\s+", " ", doc.content.strip() or doc.title).strip()
    if len(text) <= max_chars:
        return text
    marker = "..."
    if max_chars <= len(marker):
        return marker[:max_chars]

    # Match the same ASCII tokens and intervening punctuation as the scorer.
    # A raw substring would anchor "paid invoice" inside "unpaid invoice".
    def match_tokens(pattern: str) -> Optional[re.Match[str]]:
        return re.search(r"(?<![a-z0-9])(?:" + pattern + r")(?![a-z0-9])", text, re.I | re.ASCII)

    match = reference.search(text) if reference is not None else None
    if match is None:
        match = match_tokens(r"[^a-z0-9]+".join(query_tokens))
    if match is None and len(query_tokens) > 1:
        match = match_tokens("|".join(query_tokens))
    first, last = match.span() if match else (0, 0)
    if match:
        # Keep punctuation attached to the final matching word in the budget.
        after_word = text.find(" ", last)
        last = len(text) if after_word < 0 else after_word

    # Start around a third of a window before the match. Keep whole source
    # words, including a hyphen or sign attached to them, at both cut edges.
    width = max(1, max_chars - 2 * len(marker))
    preferred = max(0, min(first - width // 3, len(text) - width))
    start = text.rfind(" ", 0, preferred + 1) + 1
    # A long preceding word or phrase may otherwise push the match offscreen.
    earliest = max(0, min(first, last - width))
    if start < earliest:
        boundary = text.find(" ", earliest - 1, first)
        if boundary >= 0:
            start = boundary + 1
    prefix = marker if start else ""
    end = start + max_chars - len(prefix)
    if end >= len(text):
        return prefix + text[start:]
    end -= len(marker)
    end = text.rfind(" ", start, end + 1)
    if end <= start:
        return marker
    return prefix + text[start:end] + marker


def _truncate(text: str, max_chars: int) -> Tuple[str, bool]:
    if max_chars <= 0:
        return "", bool(text)
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


def _tokens(value: str) -> List[str]:
    return _TOKEN_RE.findall(value.lower())


def _normalize_text(value: str) -> str:
    return " ".join(_tokens(value))


def _headings(markdown: str) -> List[str]:
    return [match.group(1).strip() for match in _H_RE.finditer(markdown)]


def _title(path: str, meta: Dict[str, Any], content: str) -> str:
    for key in ("name", "title", "topic"):
        value = meta.get(key)
        if value:
            return str(value)
    headings = _headings(content)
    if headings:
        return headings[0]
    if path == ".":
        return "Root"
    return path.split("/")[-1].replace("_", " ").title()


def _kind(kg_root: Path, path: str) -> str:
    if path == ".":
        return "root"
    parts = Path(path).parts
    node_dir = kg_root / path
    # A background child (deep_context/) is supporting material, not a node
    # of its own: an entity that keeps one is still an entity.
    has_child_nodes = any(
        child.is_dir()
        and not child.name.startswith(".")
        and not is_background_child(child.name)
        and (child / "_summary.md").exists()
        for child in _safe_iterdir(node_dir)
    )
    if len(parts) < 2 or has_child_nodes:
        return "category"
    return "entity"


def _safe_iterdir(path: Path) -> Iterable[Path]:
    try:
        return list(path.iterdir())
    except OSError:
        return []


def _is_hidden(parts: Sequence[str]) -> bool:
    return any(part.startswith(".") for part in parts)


def _meta_date(meta: Dict[str, Any]) -> str:
    """Frontmatter ``updated`` (else ``created``) as YYYY-MM-DD, or ""."""
    for key in ("updated", "created"):
        value = meta.get(key) if meta else None
        if value:
            text = str(value).strip().strip("'\"")[:10]
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
                return text
    return ""


def _mtime_date(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return ""


__all__ = [
    "KINDS",
    "COMPACT_SNIPPET_CHARS",
    "SearchDocument",
    "SearchResult",
    "scan_search_documents",
    "search_nodes",
]
