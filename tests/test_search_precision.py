"""Search precision (0.17), from a field report on a ~700-node KB.

- The phrase bonus matched raw substrings: the query "ai" earned it inside
  "email" and "detail", and the false title/path match blocked collapse.
- Nodes parked under ``deep_context/`` were searched as live entities and
  competed with their keepers; the collapse rule checked only the leaf name,
  so a parked copy could collapse its keeper's parents. A match there is now
  folded into its keeper when the keeper matches too.
- ``.kvaultignore`` was not honored.
"""

from pathlib import Path

import pytest

from kvault.core import operations as ops
from kvault.core import search


def _node(kb: Path, rel: str, body: str) -> None:
    d = kb if rel == "." else kb / rel
    d.mkdir(parents=True, exist_ok=True)
    (d / "_summary.md").write_text("---\nsource: manual\naliases: []\n---\n" + body)


def _kb(tmp_path: Path) -> Path:
    kb = tmp_path / "kb"
    (kb / ".kvault").mkdir(parents=True)
    _node(kb, ".", "# Root\n\nRoot.\n")
    _node(kb, "projects", "# Projects\n\nProject notes.\n")
    return kb


def _paths(result):
    return [r["path"] for r in result["results"]]


def test_repeated_query_terms_keep_their_score_weight(tmp_path):
    kb = _kb(tmp_path)
    _node(kb, "projects/first", "# First\n\nQuartz.")
    _node(kb, "projects/second", "# Second\n\nBasalt.")

    both = ops.search_nodes(kb, "quartz basalt")
    assert both["results"][0]["score"] == both["results"][1]["score"]
    assert _paths(ops.search_nodes(kb, "basalt QUARTZ/quartz"))[0] == "projects/first"
    assert _paths(ops.search_nodes(kb, "quartz BASALT/basalt"))[0] == "projects/second"


def test_more_query_terms_do_not_retokenize_the_same_note(tmp_path, monkeypatch):
    kb = _kb(tmp_path)
    _node(kb, "projects/minerals", "# Samples\n\nQuartz grains from the creekbed.")
    tokenize = search._tokens
    note_scans = 0

    def count_note_scans(text):
        nonlocal note_scans
        if "creekbed" in text:
            note_scans += 1
        return tokenize(text)

    monkeypatch.setattr(search, "_tokens", count_note_scans)
    result = ops.search_nodes(kb, "quartz", collapse=False)
    assert _paths(result) == ["projects/minerals"]
    single_word_scans = note_scans
    note_scans = 0
    result = ops.search_nodes(kb, "quartz basalt shale feldspar", collapse=False)
    assert _paths(result) == ["projects/minerals"]
    assert note_scans <= single_word_scans


def test_scoped_search_scores_only_eligible_nodes_with_vault_wide_weights(tmp_path, monkeypatch):
    kb = _kb(tmp_path)
    _node(kb, "projects/a", "# First\n\nQuartz.")
    _node(kb, "projects/b", "# Second\n\nQuartz.")
    _node(kb, "projects_old", "# Old projects\n\nQuartz.")

    unfiltered = ops.search_nodes(kb, "quartz", collapse=False)
    expected = [row for row in unfiltered["results"] if row["path"].startswith("projects/")]
    assert len(expected) == 2
    score_document = search._score_document
    scored_paths = []

    def record_score(doc, *args):
        scored_paths.append(doc.path)
        return score_document(doc, *args)

    monkeypatch.setattr(search, "_score_document", record_score)
    scoped = ops.search_nodes(
        kb, "quartz", kinds=["entity"], path_prefix="projects", collapse=False
    )
    assert scoped["results"] == expected
    assert sorted(scored_paths) == ["projects/a", "projects/b"]

    scored_paths.clear()
    assert ops.search_nodes(kb, "quartz", path_prefix="missing")["results"] == []
    assert scored_paths == []


def test_short_queries_match_whole_words_only(tmp_path):
    kb = _kb(tmp_path)
    _node(
        kb, "projects/email_templates", "# Email templates\n\nEmail detail for the html mailer.\n"
    )
    _node(kb, "projects/ai_strategy", "# AI strategy\n\nWhere AI helps.\n")
    result = ops.search_nodes(kb, "ai", limit=10)
    assert _paths(result)[0] == "projects/ai_strategy"
    email = [r for r in result["results"] if r["path"] == "projects/email_templates"]
    assert not email or not {"title", "path"} & set(email[0]["matched_fields"])


def test_compact_snippet_keeps_the_source_invoice_status(tmp_path):
    kb = _kb(tmp_path)
    _node(
        kb,
        "accounts",
        "# Accounts\n\nThe handoff contains one outstanding item for accounting. "
        "The unpaid invoice still requires approval. Follow-up is scheduled for next Thursday "
        "after the review committee meets to review the supporting details and attachments. "
        "Keep the original note with the ledger.",
    )
    hit = ops.search_nodes(kb, "follow-up", compact=True)["results"][0]
    assert hit["snippet"].startswith("...unpaid invoice still requires approval. Follow-up")
    assert len(hit["snippet"]) <= 120


def test_snippet_ends_before_a_partial_approval_status(tmp_path):
    kb = _kb(tmp_path)
    _node(
        kb,
        "reviews",
        "# Desk\n\nLaunch notice: release is approved-pending-review and awaits signoff.",
    )
    budget = len("# Desk Launch notice: release is approved") + 6
    hit = ops.search_nodes(kb, "launch", snippet_chars=budget)["results"][0]
    assert hit["snippet"] == "# Desk Launch notice: release is..."


@pytest.mark.parametrize(
    ("query", "opening", "evidence"),
    [
        ("paid invoice", "That unpaid invoice remains open.", "The PAID / invoice is separate."),
        ("AI decision", "Read the email with the details.", "The AI review starts tomorrow."),
    ],
)
def test_snippet_anchors_the_same_whole_tokens_as_ranking(tmp_path, query, opening, evidence):
    kb = _kb(tmp_path)
    _node(kb, "reviews", "# Desk\n\n" + opening + " Some background." * 20 + " " + evidence)
    hit = ops.search_nodes(kb, query, compact=True)["results"][0]
    assert evidence in hit["snippet"]


def test_snippet_omits_an_overlong_word_instead_of_making_a_new_label(tmp_path):
    kb = _kb(tmp_path)
    _node(kb, "approvals", "unapproved")
    for budget in range(10):
        hit = ops.search_nodes(kb, "unapproved", snippet_chars=budget)["results"][0]
        assert hit["snippet"] == "..."[:budget]


@pytest.mark.parametrize("neighbor", ["RV-314-B", "old_RV-314", "RV-314_5", "RV314-X"])
def test_direct_reference_preview_distinguishes_a_neighbor(tmp_path, neighbor):
    kb = _kb(tmp_path)
    reference = "RV314" if neighbor.startswith("RV314") else "RV-314"
    _node(
        kb,
        "reviews",
        f"# Review\n\n{neighbor} was released."
        + " Earlier notes for another item." * 14
        + f" ({reference}) remains on hold pending inspection.",
    )
    hit = ops.search_nodes(kb, reference.lower(), compact=True)["results"][0]
    assert f"({reference}) remains on hold" in hit["snippet"]
    assert neighbor not in hit["snippet"]


def test_reference_preview_keeps_the_normalized_match_when_literal_is_absent(tmp_path):
    kb = _kb(tmp_path)
    _node(kb, "reviews", "# Review\n\n" + "Earlier notes. " * 32 + "RV / 314 awaits inspection.")
    hit = ops.search_nodes(kb, "RV-314", compact=True)["results"][0]
    assert "RV / 314 awaits inspection." in hit["snippet"]


def test_direct_reference_retains_the_first_slash_separated_item(tmp_path):
    kb = _kb(tmp_path)
    _node(
        kb,
        "reviews",
        "PO20/PO30 both received on Tuesday."
        + " Older purchasing records." * 12
        + " PO20 was requested last month.",
    )
    hit = ops.search_nodes(kb, "PO20", compact=True)["results"][0]
    assert "PO20/PO30 both received" in hit["snippet"]


@pytest.mark.parametrize("other", ["0.48mm", ".48mm", "-48mm"])
def test_direct_dimension_keeps_fractional_and_signed_measurements_distinct(tmp_path, other):
    kb = _kb(tmp_path)
    _node(
        kb,
        "reviews",
        f"The shim measured {other}."
        + " Older measurement records." * 12
        + " A 48mm fixture is required.",
    )
    hit = ops.search_nodes(kb, "48mm", compact=True)["results"][0]
    assert "48mm fixture is required" in hit["snippet"]


def test_reference_in_a_longer_question_keeps_the_query_preview(tmp_path):
    kb = _kb(tmp_path)
    _node(
        kb,
        "reviews",
        "# Conditions\nThe warranty excludes plating."
        + " Other information on finishes." * 12
        + " Legacy QP-134 costs $140.",
    )
    hit = ops.search_nodes(kb, "Does the warranty include plating, as on QP-134?", compact=True)[
        "results"
    ][0]
    assert "The warranty excludes plating" in hit["snippet"]


def test_parked_copies_are_background(tmp_path):
    kb = _kb(tmp_path)
    _node(kb, "projects/keeper", "# Keeper\n\nThe zebra protocol owner.\n")
    _node(kb, "projects/keeper/deep_context/old_twin", "# Old twin\n\nThe zebra protocol owner.\n")
    result = ops.search_nodes(kb, "zebra protocol", limit=10)
    assert _paths(result) == ["projects/keeper"]
    note = next(n for n in result["notes"] if (n.get("detail") or {}).get("kind") == "background")
    assert note["detail"]["hidden"] == 1
    assert note["detail"]["paths"] == ["projects/keeper/deep_context/old_twin"]
    assert "projects/keeper/deep_context/old_twin" in note["text"]
    every = ops.search_nodes(kb, "zebra protocol", limit=10, include_background=True)
    assert "projects/keeper/deep_context/old_twin" in _paths(every)


def test_a_fact_only_in_long_form_notes_is_still_found(tmp_path):
    """deep_context/ also holds an entity's long-form notes: a match there whose
    keeper does not match is returned, not hidden."""
    kb = _kb(tmp_path)
    _node(kb, "projects/keeper", "# Keeper\n\nThe current state.\n")
    _node(kb, "projects/keeper/deep_context/notes", "# Notes\n\nThe quokka migration plan.\n")
    result = ops.search_nodes(kb, "quokka migration", limit=10)
    assert _paths(result) == ["projects/keeper/deep_context/notes"]
    assert not [n for n in result.get("notes", []) if (n.get("detail") or {}).get("kind")]


def test_a_strong_notes_match_beats_a_weak_keeper_match(tmp_path):
    """Folding needs the keeper to score at least half as much: a keeper that
    shares one word with the query does not hide the notes that hold the fact."""
    kb = _kb(tmp_path)
    _node(kb, "projects/keeper", "# Keeper\n\nThe migration is done.\n")
    _node(
        kb,
        "projects/keeper/deep_context/notes",
        "# Notes\n\nThe quokka migration plan: quokka cutover, quokka rollback.\n",
    )
    result = ops.search_nodes(kb, "quokka migration", limit=10)
    assert "projects/keeper/deep_context/notes" in _paths(result)


def test_a_parked_copy_never_collapses_its_keepers_parents(tmp_path):
    kb = _kb(tmp_path)
    _node(kb, "projects", "# Projects\n\nOwners of the zebra protocol live here.\n")
    _node(kb, "projects/keeper", "# Keeper\n\nAn unrelated node.\n")
    _node(
        kb,
        "projects/keeper/deep_context/old_twin",
        "# Old twin\n\nThe zebra protocol, the zebra protocol, the zebra protocol owners.\n",
    )
    result = ops.search_nodes(kb, "zebra protocol", limit=10, include_background=True)
    assert "projects" in _paths(result) and result["collapsed"] == 0


def test_ignored_paths_are_not_searched(tmp_path):
    kb = _kb(tmp_path)
    (kb / ".kvaultignore").write_text("vendor/\n")
    _node(kb, "vendor/lib", "# Lib\n\nThe zebra protocol shim.\n")
    _node(kb, "projects/zebra", "# Zebra\n\nThe zebra protocol.\n")
    assert _paths(ops.search_nodes(kb, "zebra protocol", limit=10)) == ["projects/zebra"]


def test_a_fold_never_drops_the_best_match_off_the_page(tmp_path):
    """Folding into a keeper that falls outside the returned page would lose
    the best match; such a match is restored."""
    kb = _kb(tmp_path)
    _node(kb, "people", "# People\n\nPeople.\n")
    _node(kb, "people/alice", "# Alice\n\nAlice keeps quokka notes.\n")
    _node(
        kb,
        "people/alice/deep_context",
        "# Notes\n\nquokka migration quokka migration quokka migration plan.\n",
    )
    for i in range(5):
        _node(kb, f"projects/p{i}", f"# P{i}\n\nquokka migration plan, quokka migration.\n")
    page = _paths(ops.search_nodes(kb, "quokka migration", limit=5))
    assert "people/alice" not in page  # the keeper ranks below the page
    assert "people/alice/deep_context" in page
