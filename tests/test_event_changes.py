"""Committed source arrivals are independent of the dates inside the captured messages."""

import asyncio
import json
import subprocess

from click.testing import CliRunner
import pytest

from kvault.cli.main import cli
from kvault.core.event_changes import event_changes


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def commit(root, message):
    git(root, "add", "-A")
    git(
        root,
        "-c",
        "user.name=Example",
        "-c",
        "user.email=example@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        message,
    )
    return git(root, "rev-parse", "HEAD")


def source(root, ident, body, month="2026-11"):
    where = root / ".kvault" / "events" / month / f"{ident}.md"
    where.parent.mkdir(parents=True, exist_ok=True)
    where.write_text(f"---\nid: {ident}\nstatus: pending\ncaptured_at: '2020-01-01'\n---\n{body}")
    return where


@pytest.fixture
def history(tmp_path):
    git(tmp_path, "init", "-q")
    root = tmp_path / "vault in project [A]"
    elsewhere = tmp_path / "other-vault"
    live = source(root, "known", "Initial source.")
    expired = source(root, "outdated", "First version.")
    relocated = source(root, "moved", "Unchanged information.", "2026-10")
    source(elsewhere, "unrelated", "Account for the other organization.")
    old = commit(tmp_path, "original")
    source(elsewhere, "private", "Other scope.")
    source(root, "new", "Earlier correspondence imported today.")
    source(root, "literal[*]", "A distinct historical identifier.")
    expired.unlink()
    relocated.rename(relocated.parent.parent / "2026-11" / relocated.name)
    live.write_text(live.read_text().replace("Initial source.", "Revised source."))
    end = commit(tmp_path, "review")
    return tmp_path, root, old, end


def test_added_updated_removed_and_stable_page(history):
    repo, root, old, end = history
    page = event_changes(root, old, limit=2)
    assert page["success"] and page["complete"]
    assert page["after_commit"] == old and page["through_commit"] == end
    assert page["total_changes"] == 4 and page["next_offset"] == 2
    first = page["changes"][0]
    assert first == {
        "event_id": "known",
        "change": "updated",
        "before_blob": git(
            repo, "rev-parse", old + ":vault in project [A]/.kvault/events/2026-11/known.md"
        ),
        "after_blob": git(
            repo, "rev-parse", end + ":vault in project [A]/.kvault/events/2026-11/known.md"
        ),
    }
    source(root, "newer", "Another later arrival.")
    commit(repo, "concurrent sync")
    second = event_changes(root, old, through_commit=end, limit=2, offset=page["next_offset"])
    assert second["total_changes"] == 4 and second["next_offset"] is None
    rows = {r["event_id"]: r for r in page["changes"] + second["changes"]}
    assert {k: r["change"] for k, r in rows.items()} == {
        "known": "updated",
        "outdated": "removed",
        "new": "added",
        "literal[*]": "added",
    }
    assert rows["outdated"]["after_blob"] is None and rows["new"]["before_blob"] is None
    assert "body" not in str(rows)
    assert event_changes(root, end)["changes"][0]["event_id"] == "newer"
    same = event_changes(root, end, through_commit=end)
    assert same["success"] and not same["changes"]


def test_read_only_cli_and_mcp(history):
    _, root, old, end = history
    expected = event_changes(root, old, through_commit=end)
    cmd = [
        "--kb-root",
        str(root),
        "--json",
        "events",
        "changes",
        "--after-commit",
        old,
        "--through-commit",
        end,
    ]
    result = CliRunner().invoke(cli, cmd)
    assert result.exit_code == 0 and json.loads(result.output) == expected
    pytest.importorskip("mcp")
    from kvault.mcp.server import create_server

    srv = create_server(root)
    response = asyncio.run(
        srv.call_tool(
            "kvault_events", {"action": "changes", "after_commit": old, "through_commit": end}
        )
    )
    assert json.loads(getattr(response, "content", response)[0].text) == expected
    invalid = asyncio.run(srv.call_tool("kvault_events", {"action": "list", "after_commit": old}))
    assert (
        json.loads(getattr(invalid, "content", invalid)[0].text)["error_code"] == "validation_error"
    )


def test_does_not_treat_uncommitted_files_as_new(history):
    _, root, old, end = history
    source(root, "newer", "Uncommitted data.")
    assert event_changes(root, end)["changes"] == []
    assert event_changes(root, old, through_commit=end)["total_changes"] == 4


def test_duplicate_ids_reported_on_both_sides(history):
    repo, root, _, old = history
    source(root, "known", "Ambiguous source.", "2026-10")
    bad = commit(repo, "collision")
    result = event_changes(root, old)
    assert (
        result["success"] and not result["complete"] and result["skipped"]["unavailable_ids"] == 1
    )
    assert not result["changes"]
    (root / ".kvault/events/2026-10/known.md").unlink()
    commit(repo, "stable again")
    assert not event_changes(root, bad)["complete"]
    assert event_changes(root, old)["complete"]


def test_nonregular_file_never_read(history):
    repo, root, _, old = history
    path = root / ".kvault/events/2026-11/pointer.md"
    path.symlink_to(repo / "other-vault")
    commit(repo, "nonregular archive entry")
    result = event_changes(root, old)
    assert not result["complete"] and result["skipped"]["after"]["nonregular_entry"] == 1
    assert not any(x["event_id"] == "pointer" for x in result["changes"])


def test_inputs_fail_without_fabricating_an_empty_archive(history, monkeypatch, tmp_path):
    repo, root, old, end = history
    for args in (
        dict(after_commit="HEAD~"),
        dict(after_commit=""),
        dict(after_commit=old, limit=True),
        dict(after_commit=old, limit=51),
        dict(after_commit=old, offset=-1),
        dict(after_commit=old, offset=1),
    ):
        assert event_changes(root, **args)["error_code"] == "validation_error"
    blob = git(repo, "rev-parse", end + ":vault in project [A]/.kvault/events/2026-11/new.md")
    for a, b in ((end, old), ("0" * 40, end), (blob, end)):
        assert event_changes(root, a, through_commit=b)["error_code"] == "workflow_error"
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nonexistent"))
    assert event_changes(root, old)["total_changes"] == 4
    empty = tmp_path / "plain"
    empty.mkdir()
    # Use an empty Git repository, with no committed capture history.
    monkeypatch.delenv("GIT_DIR")
    git(empty, "init", "-q")
    assert event_changes(empty, old)["error_code"] == "workflow_error"


@pytest.mark.parametrize("linked_level", [".kvault", ".kvault/events", ".kvault/events/2026-11"])
def test_nonregular_archive_never_implies_every_capture_was_deleted(history, linked_level):
    repo, root, _, end = history
    original = root / linked_level
    original.rename(repo / "moved-data")
    original.symlink_to(repo / "moved-data", target_is_directory=True)
    commit(repo, "unexpected archive layout")
    result = event_changes(root, end)
    assert result["error_code"] == "workflow_error" and "changes" not in result


def test_disjoint_ref_and_tags_cannot_select_other_history(history):
    repo, root, old, end = history
    git(repo, "branch", "other-history", old)
    git(repo, "switch", "-q", "other-history")
    source(root, "another", "Other branch")
    other = commit(repo, "other history")
    git(repo, "checkout", "-q", "--detach", end)
    assert event_changes(root, old, through_commit=other)["error_code"] == "workflow_error"
    # A commit hash must not be accepted as shorthand for a tag object's target.
    git(
        repo,
        "-c",
        "user.name=Example",
        "-c",
        "user.email=example@example.invalid",
        "-c",
        "tag.gpgsign=false",
        "tag",
        "-a",
        "example-release",
        "-m",
        "test tag",
        old,
    )
    tag = git(repo, "rev-parse", "refs/tags/example-release")
    assert tag != old and event_changes(root, tag)["error_code"] == "workflow_error"


def test_match_new_evidence_preserves_exact_boundaries_attribution_and_negation(history):
    import hashlib
    from kvault.core.frontmatter import parse_frontmatter_strict

    repo, root, _, old = history
    raw = "Subject: Plating inquiry Q-71\r\n\r\nThe current Q-71 pad\r\nhas not been paid for. The drawing still needs review. Café."
    path = source(root, "matched", raw)
    source(root, "unpaid", "Q-71\nThe unpaid invoice is outstanding.")
    source(root, "other", "Q-710 pad was paid for.")
    end = commit(repo, "new sources for two orders")
    result = event_changes(root, old, match=["Q-71", "paid"], passage_chars=100)
    assert result["complete"] and result["total_changes"] == 3 and result["total_matches"] == 1
    (row,) = result["changes"]
    assert row["event_id"] == "matched" and row["state"] == "pending"
    body = parse_frontmatter_strict(path.read_text())[1]
    assert row["body_sha256"] == hashlib.sha256(body.encode()).hexdigest()
    assert body[row["start"] : row["end"]] == row["passage"] and "not been paid" in row["passage"]
    assert event_changes(root, old, match=["Café"])["total_matches"] == 1
    assert event_changes(root, old, match=["Q-71", "not been\tpaid"])["total_matches"] == 1
    args = [
        "--kb-root",
        str(root),
        "--json",
        "events",
        "changes",
        "--after-commit",
        old,
        "--through-commit",
        end,
        "--match",
        "Q-71",
        "--match",
        "paid",
        "--passage-chars",
        "100",
    ]
    cli_out = CliRunner().invoke(cli, args)
    assert cli_out.exit_code == 0 and json.loads(cli_out.output) == result
    pytest.importorskip("mcp")
    from kvault.mcp.server import create_server

    reply = asyncio.run(
        create_server(root).call_tool(
            "kvault_events",
            {
                "action": "changes",
                "after_commit": old,
                "through_commit": end,
                "match": ["Q-71", "paid"],
                "passage_chars": 100,
            },
        )
    )
    assert json.loads(getattr(reply, "content", reply)[0].text) == result


def test_match_ignores_metadata_and_suppresses_unknown_or_withdrawn_sources(history):
    repo, root, _, old = history
    good = source(root, "historic", "Flange dimensions released.")
    bad = source(root, "withdrawn", "Flange dimensions wrong.")
    end = commit(repo, "new reports")
    bad.write_text(
        bad.read_text().replace(
            "status: pending", "status: resolved\nresolution:\n  outcome: retracted"
        )
    )
    malformed = source(root, "ambiguous", "Flange dimensions retained.")
    malformed.write_text(malformed.read_text().replace("status: pending", "status: []"))
    good.write_text(
        good.read_text().replace(
            "status: pending", "status: resolved\nresolution:\n  outcome: journal_only"
        )
    )
    commit(repo, "file and correct")
    tip = event_changes(root, end, match=["flange dimensions"])
    assert not tip["complete"] and tip["total_matches"] == 0
    assert tip["matched_source_exclusions"] == dict(
        unchanged_body=1, unavailable_disposition=1, unreadable=1
    )
    past = event_changes(root, old, through_commit=end, match=["flange"])
    assert not past["complete"] and past["total_matches"] == 1
    assert past["matched_source_exclusions"] == dict(changed_since_snapshot=1)
    assert past["changes"][0]["state"] == "pending"
    assert past["changes"][0]["current_state"] == "journal_only"
    assert "Flange dimensions wrong." not in json.dumps(past)


def test_match_does_not_read_dirty_duplicate_or_later_replacement(history):
    repo, root, _, old = history
    doc = source(root, "fresh", "Port P-42 is approved.")
    commit(repo, "approval")
    duplicate = source(root, "fresh", "Another source.", "2026-09")
    out = event_changes(root, old, match=["P-42"])
    assert not out["complete"] and out["total_matches"] == 0
    duplicate.unlink()
    doc.write_text(doc.read_text().replace("approved", "superseded"))
    git(repo, "add", str(doc))
    result = event_changes(root, old, match=["approved"])
    assert result["total_matches"] == 0 and result["matched_source_exclusions"] == dict(
        changed_since_snapshot=1
    )
    assert "approved" not in json.dumps(result)


def test_match_byte_budget_progress_and_invalid_arguments(history):
    repo, root, _, old = history
    for n in range(4):
        source(root, "wide" + str(n), "Field 現場 " * 185 + "approval")
    end = commit(repo, "four long notes")
    ids = []
    offset = 0
    guard = None
    while True:
        page = event_changes(
            root,
            old,
            through_commit=end,
            offset=offset,
            expected_match_sha256=guard,
            limit=4,
            match=["field"],
            passage_chars=1200,
            max_bytes=1024,
        )
        assert page["success"] and len(json.dumps(page, indent=2).encode()) + 1 <= 1024
        assert page["changes"] and page["changes"][0].get("passage_omitted") == "byte_budget"
        ids.extend(row["event_id"] for row in page["changes"])
        guard = page["match_sha256"]
        offset = page["next_offset"]
        if offset is None:
            break
    assert ids == ["wide0", "wide1", "wide2", "wide3"]
    for opts in (
        dict(match="field"),
        dict(match=[""]),
        dict(match=["f" * 257]),
        dict(match=["p"] * 9),
        dict(passage_chars=79),
        dict(max_bytes=512),
        dict(max_bytes=True),
    ):
        assert event_changes(root, old, **opts)["error_code"] == "validation_error"


def test_initial_checkpoint_and_match_cursor_when_sources_become_unavailable(history):
    from kvault.core.event_changes import event_checkpoint

    repo, root, _, old = history
    first = source(root, "first", "Matching field one.")
    source(root, "second", "Matching field two.")
    end = commit(repo, "field messages")
    assert event_checkpoint(root) == {"success": True, "commit": end}
    chk = CliRunner().invoke(cli, ["--kb-root", str(root), "--json", "events", "checkpoint"])
    assert chk.exit_code == 0 and json.loads(chk.output)["commit"] == end
    page = event_changes(root, old, limit=1, match=["Matching field"])
    assert page["next_offset"] == 1 and len(page["match_sha256"]) == 64
    opts = dict(through_commit=end, limit=1, offset=1, match=["Matching field"])
    assert event_changes(root, old, **opts)["error_code"] == "validation_error"
    assert (
        event_changes(root, old, expected_match_sha256=page["match_sha256"], **opts)["changes"][0][
            "event_id"
        ]
        == "second"
    )
    first.write_text(first.read_text().replace("Matching field", "Different condition"))
    changed = event_changes(root, old, expected_match_sha256=page["match_sha256"], **opts)
    assert changed["error_code"] == "workflow_error"
    again = event_changes(root, old, through_commit=end, limit=1, match=["Matching field"])
    assert again["changes"][0]["event_id"] == "second" and not again["complete"]


def test_part_suffixes_corrected_attribution_and_long_phrase(history):
    repo, root, _, old = history
    exact = source(root, "part", "Q-71/Q-72 released only for simulation.")
    source(root, "variant", "Q-71-B was physically released.")
    source(root, "parent", "ACME-Q-71 released with an alternate.")
    source(root, "long", "W" * 140)
    commit(repo, "identifiers and a long literal")
    result = event_changes(root, old, match=["Q-71"])
    assert [r["event_id"] for r in result["changes"]] == ["part"]
    res = event_changes(root, old, match=["W" * 140], passage_chars=80)
    row = res["changes"][0]
    assert row["passage_omitted"] == "match_exceeds_passage_width" and "passage" not in row
    before = git(repo, "rev-parse", "HEAD")
    exact.write_text(
        exact.read_text().replace("status: pending", "status: pending\nsource: corrected")
    )
    commit(repo, "correct source attribution")
    correction = event_changes(root, before, match=["Q-71"])
    assert correction["changes"][0]["source"] == "corrected"


@pytest.mark.parametrize("mask", ["--assume-unchanged", "--skip-worktree", "staged-only"])
def test_local_source_git_does_not_compare_is_withheld(history, mask):
    repo, root, _, old = history
    where = source(root, "inspect", "An inspection was approved.")
    commit(repo, "record")
    original = where.read_bytes()
    if mask == "staged-only":
        where.write_text(where.read_text().replace("approved", "withdrawn"))
        git(repo, "add", str(where))
        where.write_bytes(original)
    else:
        git(repo, "update-index", mask, "--", str(where))
        where.write_text(where.read_text().replace("approved", "withdrawn"))
    page = event_changes(root, old, match=["approved"])
    assert page["matched_source_exclusions"]["changed_since_snapshot"] == 1
    assert page["total_matches"] == 0 and not page["complete"]


def test_checkpoint_and_pages_emit_one_json_document_on_all_tiers(history):
    _, root, old, end = history
    for tier in ([], ["-q"], ["--explain"], ["--trace"]):
        for args, key in (
            (["events", "checkpoint"], "commit"),
            (["events", "changes", "--after-commit", old], "through_commit"),
        ):
            res = CliRunner().invoke(cli, ["--kb-root", str(root), "--json", *tier, *args])
            assert res.exit_code == 0 and json.loads(res.output)[key] == end


def test_historical_passage_withholds_modified_source_identity(history):
    repo, root, _, old = history
    first = source(root, "change-origin", "Firsthand measurement of Q-71.")
    first.write_text(
        first.read_text().replace("status: pending", "status: pending\nsource_ref: earlier-origin")
    )
    second = source(root, "change-text", "Firsthand measurement of Q-71.")
    third = source(root, "long-label", "Firsthand measurement of Q-71.")
    third.write_text(
        third.read_text().replace("status: pending", "status: pending\nsource: " + "X" * 170 + "A")
    )
    historical = commit(repo, "first version")
    first.write_text(first.read_text().replace("earlier-origin", "later-origin"))
    second.write_text(second.read_text().replace("Firsthand", "Estimated"))
    third.write_text(third.read_text().replace("XA\n", "XB\n"))
    commit(repo, "correct text and two source identities")
    for query in (["Q-71"], ["Firsthand"]):
        page = event_changes(root, old, through_commit=historical, match=query)
        assert not page["complete"] and page["total_matches"] == 0
        assert page["matched_source_exclusions"] == {"changed_since_snapshot": 3}
    corrected = event_changes(root, historical, match=["Q-71"])
    assert {r["event_id"] for r in corrected["changes"]} == {
        "change-origin",
        "change-text",
        "long-label",
    }


def test_literal_fields_together_require_visible_support_and_validate_continuation(history):
    repo, root, _, old = history
    source(root, "near", "Order 71042 has not shipped. The buyer asked for a date.")
    source(
        root,
        "far",
        "Order 71042 is under review.\n\n" + "Separate passage. " * 30 + "Order 95307 shipped.",
    )
    source(root, "suffix", "71042-A shipped, and 171042 shipped.")
    source(
        root,
        "long",
        "Order 71042 first appears here. " + "Items shipped. " * 43 + "Today's 71042 lot shipped.",
    )
    end = commit(repo, "new status evidence")
    opts = dict(match=["71042", "shipped"], passage_chars=100, max_bytes=12000)
    page = event_changes(root, old, **opts)
    rows = {r["event_id"]: r for r in page["changes"]}
    assert set(rows) == {"far", "near", "long"}
    assert rows["far"]["match_outside_passage"] == [0]
    assert all(t in rows["long"]["passage"] for t in ["71042", "shipped"])
    strict = event_changes(root, old, together=True, **opts)
    assert {r["event_id"] for r in strict["changes"]} == {"near", "long"}
    assert strict["matched_source_exclusions"] == {"outside_passage": 1} and strict["complete"]
    assert "not shipped" in next(r["passage"] for r in strict["changes"] if r["event_id"] == "near")
    assert strict["match_sha256"] != page["match_sha256"]
    guarded = event_changes(
        root,
        old,
        through_commit=end,
        offset=1,
        together=True,
        expected_match_sha256=page["match_sha256"],
        **opts,
    )
    assert guarded["error_code"] == "workflow_error"
    assert event_changes(root, old, together=True)["error_code"] == "validation_error"
    args = [
        "--kb-root",
        str(root),
        "--json",
        "events",
        "changes",
        "--after-commit",
        old,
        "--match",
        "71042",
        "--match",
        "shipped",
        "--together",
        "--passage-chars",
        "100",
        "--max-bytes",
        "12000",
    ]
    out = CliRunner().invoke(cli, args)
    assert out.exit_code == 0 and json.loads(out.output) == strict
    pytest.importorskip("mcp")
    from kvault.mcp.server import create_server

    reply = asyncio.run(
        create_server(root).call_tool(
            "kvault_events", {"action": "changes", "after_commit": old, "together": True, **opts}
        )
    )
    assert json.loads(getattr(reply, "content", reply)[0].text) == strict


def test_reference_matching_retains_sign_decimal_and_identifier_suffix(history):
    repo, root, _, old = history
    source(root, "nominal", "Expected 48mm, Q-71/Q-72; quantity 310.")
    source(root, "decimal", "Expected 0.48mm and a quantity of 310.7.")
    source(root, "sign", "Adjustment was -48mm, quantity -310.")
    source(root, "suffix-ed", "Different Q-71.X and Q-71_B. Quantity 2310.")
    commit(repo, "similar identifiers and quantities")
    for term in ("48mm", "310", "Q-71", "Q-72"):
        page = event_changes(root, old, match=[term])
        assert [r["event_id"] for r in page["changes"]] == ["nominal"]
    for term, ident in (("0.48mm", "decimal"), ("-48mm", "sign"), ("Q-71.X", "suffix-ed")):
        assert [r["event_id"] for r in event_changes(root, old, match=[term])["changes"]] == [ident]


def test_selected_passage_contains_all_terms_whenever_a_contiguous_window_can_fit():
    import random
    from kvault.core._changed_passages import _passage, phrase_patterns

    rng = random.Random(9384)
    patterns = phrase_patterns(["Q-7", "a b", "check"])
    for _ in range(150):
        text = " ".join(
            rng.choice(("info", "Q-7", "check", "a b", "a\nb", "other text")) for _ in range(21)
        )
        width = rng.randrange(8, 52)
        spans = [[m.span() for m in p.finditer(text)] for p in patterns]
        window = _passage(text, patterns, width)
        if not all(spans):
            assert window is None
            continue
        assert window is not None
        left, right, missing = window
        assert right - left <= width
        for i, hits in enumerate(spans):
            visible = any(left <= a and b <= right for a, b in hits)
            assert visible == (i not in missing)
        every_phrase_fits = any(
            all(any(edge <= a and b <= edge + width for a, b in hits) for hits in spans)
            for edge in range(len(text))
        )
        assert every_phrase_fits == (not missing)


def test_nearby_two_orders_are_returned_as_the_original_comparison(history):
    repo, root, _, old = history
    comparison = "Order 71042 is waiting. Only order 95307 shipped."
    source(root, "comparison", comparison)
    commit(repo, "separate order fulfillment")
    result = event_changes(root, old, match=["71042", "shipped"], together=True)
    assert result["total_matches"] == 1 and result["changes"][0]["passage"] == comparison


def test_literal_ranges_retain_compound_status_and_full_phrase_reference(history):
    repo, root, _, old = history
    source(root, "wrong", "Order Q-71-B shipped. Matched 1,310 items and 310,000 units.")
    source(root, "real", "Order Q-71,Q-72 is local. Waiting on 310; initial status only.")
    source(root, "qualifier", "Q-71 " + ("a " * 32) + "approved-pending-review")
    source(root, "prefix", "not-approved " + ("a " * 33) + " Q-71")
    source(root, "codes", "Available item numbers 12-A1,15-A2. Length 1,310mm.")
    commit(repo, "a distinct part, quantities and qualified status tokens")
    assert not event_changes(root, old, match=["Order Q-71", "shipped"], together=True)["changes"]
    for term in ("order Q-72",):
        assert not event_changes(root, old, match=[term])["changes"]
    for term in ("310", "Q-72"):
        assert [r["event_id"] for r in event_changes(root, old, match=[term])["changes"]] == [
            "real"
        ]
    for term in ("12-A1", "15-A2"):
        assert [r["event_id"] for r in event_changes(root, old, match=[term])["changes"]] == [
            "codes"
        ]
    assert not event_changes(root, old, match=["310mm"])["changes"]
    for row in event_changes(root, old, match=["Q-71", "approved"], passage_chars=80)["changes"]:
        if "approved" in row["passage"]:
            assert "approved-pending-review" in row["passage"] or "not-approved" in row["passage"]


def test_unexpected_event_folder_cannot_shadow_ordinary_reopen(history):
    repo, root, _, old = history
    source(root, "reuse", "Case X-71. Final scope.")
    source(root, "reuse", "Earlier unrelated note.", "2000-archive")
    commit(repo, "same leaf in a legacy archive layout")
    out = event_changes(root, old, match=["X-71"])
    assert not out["complete"] and not out["changes"] and out["skipped"]["unavailable_ids"] >= 1


def test_worktree_content_conversion_cannot_issue_an_unreopenable_quote(history):
    repo, root, _, old = history
    (repo / ".gitattributes").write_text("*.md ident\n")
    path = source(root, "ident", "Version $Id$ cites part Q-71.")
    commit(repo, "stock Git ident expansion")
    path.unlink()
    git(repo, "checkout", "--", str(path))
    assert "$Id:" in path.read_text()
    out = event_changes(root, old, match=["Q-71"])
    assert not out["complete"] and out["changes"] == []
    assert out["matched_source_exclusions"]["working_copy_mismatch"] == 1


def test_changes_rejects_list_filters_and_maintains_pending_default(history):
    pytest.importorskip("mcp")
    from kvault.mcp.server import create_server

    _, root, old, _ = history
    server = create_server(root)

    def call(**args):
        reply = asyncio.run(server.call_tool("kvault_events", args))
        return json.loads(getattr(reply, "content", reply)[0].text)

    for extra in (
        dict(status="pending"),
        dict(status="resolved"),
        dict(status=None),
        dict(event_id="new"),
        dict(since="2026-11-01"),
        dict(outcome="journal_only"),
    ):
        assert call(action="changes", after_commit=old, **extra)["error_code"] == "validation_error"
    assert call(action="checkpoint", limit=22)["error_code"] == "validation_error"
    assert call(action="list") == call(action="list", status="pending")
    assert call(action="list", status=None)["success"]


def test_unavailable_current_entries_explain_incomplete_review(history):
    repo, root, old, end = history
    source(root, "odd", "Unrelated older capture in a legacy folder.", "archive")
    commit(repo, "new folder after requested range")
    res = event_changes(root, old, through_commit=end, match=["Revised"])
    assert not res["complete"] and res["skipped"]["current"] == {"unexpected_path": 1}
    assert res["skipped"]["unavailable_current_ids"]


def test_sha256_repository_rejects_abbreviated_endpoint(tmp_path):
    result = subprocess.run(
        ["git", "init", "--object-format=sha256", "-q", str(tmp_path)], capture_output=True
    )
    if result.returncode:
        pytest.skip("local Git does not support SHA-256 repositories")
    root = tmp_path
    source(root, "one", "Before.")
    first = commit(root, "before")
    source(root, "two", "New.")
    end = commit(root, "after")
    assert len(end) == 64 and event_changes(root, first, through_commit=end)["total_changes"] == 1
    assert event_changes(root, first[:40], through_commit=end)["error_code"] == "validation_error"
    assert event_changes(root, first, through_commit=end[:40])["error_code"] == "validation_error"
