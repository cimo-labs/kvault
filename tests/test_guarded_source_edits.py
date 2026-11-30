"""Guard edits to the exact file the reader saw, including its frontmatter."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from threading import Barrier, Event

from click.testing import CliRunner
import pytest

from kvault.cli.main import cli
from kvault.core import operations as ops
from kvault.core.events import capture_event, get_event
from kvault.core.locks import KBWriteLock


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def setup_leaf(vault):
    path = "projects/ledger"
    assert ops.write_node(vault, path, "Initial terms. Independent appendix.", create=True)[
        "success"
    ]
    return path, vault / path / "_summary.md"


def replace(old, new):
    return [{"old_str": old, "new_str": new}]


def test_guard_entails_current_file_and_pending_evidence(empty_kb):
    path, file = setup_leaf(empty_kb)
    original = digest(file)
    note = capture_event(empty_kb, "The owner confirmed revised terms.", "example")["event_id"]
    file.write_bytes(file.read_bytes().replace(b"---\n", b"---\ncustom_field: value\n", 1))
    before = file.read_bytes()
    rejected = ops.write_node(
        empty_kb,
        path,
        patches=replace("Initial terms", "Revised terms"),
        event_ids=[note],
        expected_sha256=original,
    )
    assert rejected["details"]["reason"] == "summary_changed"
    assert file.read_bytes() == before and get_event(empty_kb, note)["event"]["status"] == "pending"
    ok = ops.write_node(
        empty_kb,
        path,
        patches=replace("Initial terms", "Revised terms"),
        event_ids=[note],
        expected_sha256=digest(file),
    )
    assert ok["success"] and not ok.get("partial")
    body = ops.read_node(empty_kb, path)
    assert body["content"] == "Revised terms. Independent appendix."
    assert body["meta"]["custom_field"] == "value"
    assert "journal:" + note in body["meta"]["source_refs"]
    assert get_event(empty_kb, note)["event"]["resolution"]["outcome"] == "promoted"


def test_competing_clients_on_one_revision_have_one_winner(empty_kb):
    path, file = setup_leaf(empty_kb)
    expected = digest(file)
    ready = Barrier(4)

    def edit(i):
        ready.wait(timeout=10)
        return ops.write_node(
            empty_kb,
            path,
            patches=replace("Initial terms", "Terms " + str(i)),
            expected_sha256=expected,
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(edit, range(4)))
    assert sum(row["success"] for row in results) == 1
    assert all(
        row.get("details", {}).get("reason") == "summary_changed"
        for row in results
        if not row["success"]
    )
    assert "Independent appendix." in file.read_text()


def observe_waiting_writer(monkeypatch):
    waiting = Event()
    try_acquire = KBWriteLock._try_acquire

    def observe_contention(lock):
        acquired, broke = try_acquire(lock)
        if not acquired:
            waiting.set()
        return acquired, broke

    monkeypatch.setattr(KBWriteLock, "_try_acquire", observe_contention)
    return waiting


def test_waiting_mark_preserves_a_successful_guarded_edit(empty_kb, monkeypatch):
    path, file = setup_leaf(empty_kb)
    expected = digest(file)
    mark_waiting = observe_waiting_writer(monkeypatch)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with KBWriteLock(empty_kb):
            marking = pool.submit(ops.mark_node, empty_kb, path, verify_by="2030-06-01")
            assert mark_waiting.wait(timeout=5)
            edited = ops.write_node(
                empty_kb,
                path,
                patches=replace("Initial terms", "Revised terms"),
                expected_sha256=expected,
            )
            assert edited["success"]
        marked = marking.result(timeout=5)

    assert marked["success"] and marked["decisions"]["verify_by"] == "2030-06-01"
    node = ops.read_node(empty_kb, path)
    assert node["content"] == "Revised terms. Independent appendix."
    assert str(node["meta"]["verify_by"]) == "2030-06-01"


@pytest.mark.parametrize("meta", [None, {"source": "manual:inventory"}])
def test_waiting_full_write_preserves_a_new_decision(empty_kb, monkeypatch, meta):
    path, _ = setup_leaf(empty_kb)
    waiting = observe_waiting_writer(monkeypatch)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with KBWriteLock(empty_kb):
            writing = pool.submit(ops.write_node, empty_kb, path, "Revised terms.", meta=meta)
            assert waiting.wait(timeout=5)
            assert ops.mark_node(empty_kb, path, verify_by="2030-06-01")["success"]
        assert writing.result(timeout=5)["success"]

    node = ops.read_node(empty_kb, path)
    assert node["content"] == "Revised terms."
    assert str(node["meta"].get("verify_by")) == "2030-06-01"
    assert node["meta"]["source"] == (meta or {"source": "auto:cli"})["source"]


def test_preflight_checks_all_guarded_rollups_before_writing(empty_kb):
    path, file = setup_leaf(empty_kb)
    root = empty_kb / "_summary.md"
    before = file.read_bytes(), root.read_bytes()
    rows = [
        {
            "path": path,
            "patches": replace("Initial terms", "Revised terms"),
            "expected_sha256": digest(file),
        },
        {"path": ".", "content": "The root summary.", "expected_sha256": "4" * 64},
    ]
    for bad in ("4" * 64, "invalid", None, False):
        rows[1]["expected_sha256"] = bad
        result = ops.update_summaries(empty_kb, rows)
        assert not result["success"] and (file.read_bytes(), root.read_bytes()) == before
    rows[1].update(path=path.upper(), expected_sha256=digest(file))
    assert not ops.update_summaries(empty_kb, rows)["success"]
    assert (file.read_bytes(), root.read_bytes()) == before
    rows[1].update(path=".", expected_sha256=digest(root))
    assert ops.update_summaries(empty_kb, rows)["count"] == 2
    assert "Revised terms" in file.read_text() and "The root summary." in root.read_text()


def test_guarded_cli_refuses_missing_wrong_or_new_node(empty_kb):
    path, file = setup_leaf(empty_kb)
    args = ["--json", "--kb-root", str(empty_kb), "write"]
    runner = CliRunner()
    before = file.read_bytes()
    for dest, extra in ((path, []), ("projects/new", ["--create"]), ("projects/missing", [])):
        res = runner.invoke(cli, [*args, dest, *extra, "--expected-sha256", "b" * 64], input="New")
        assert res.exit_code == 1 and not json.loads(res.output)["success"]
    assert file.read_bytes() == before and not (empty_kb / "projects" / "new").exists()


def test_guarded_revisions_work_in_stock_mcp(empty_kb):
    import asyncio
    import pytest

    pytest.importorskip("mcp.server.fastmcp")
    from kvault.mcp.server import create_server

    path, file = setup_leaf(empty_kb)
    server = create_server(empty_kb)

    def call(tool, **args):
        result = asyncio.run(server.call_tool(tool, args))
        return json.loads(result[0].text)

    page = call("kvault_read_node", path=path, source=True, max_bytes=1024)
    args = dict(
        path=path, patches=replace("Initial terms", "Revised terms"), expected_sha256=page["sha256"]
    )
    assert call("kvault_write_node", **args)["success"]
    assert call("kvault_write_node", **args)["details"]["reason"] == "summary_changed"
    assert call(
        "kvault_update_summaries",
        updates=[
            {
                "path": path,
                "patches": replace("Revised terms", "Final terms"),
                "expected_sha256": digest(file),
            }
        ],
    )["success"]
