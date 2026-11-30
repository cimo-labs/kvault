"""Bound JSON transport for the exact revision a vault editor works on."""

import asyncio
import hashlib
import json

import pytest
from click.testing import CliRunner

from kvault.cli.main import cli
from kvault.core import operations as ops


def test_raw_pages_reassemble_frontmatter_crlf_and_astral_characters(empty_kb):
    summary = empty_kb / "_summary.md"
    raw = (
        "---\r\nname: Full ledger\r\nalias: " + "星" * 2000 + "\r\n---\r\n" + '🌲"\\\t\n' * 650
    ).encode()
    summary.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    offset, parts = 0, []
    while offset is not None:
        args = [
            "--kb-root",
            str(empty_kb),
            "source",
            ".",
            "--offset",
            str(offset),
            "--max-bytes",
            "1024",
        ]
        if offset:
            args.extend(["--expected-sha256", digest])
        call = CliRunner().invoke(cli, args, catch_exceptions=False)
        assert call.exit_code == 0 and len(call.output.encode()) <= 1024
        page = json.loads(call.output)
        assert page["sha256"] == digest and page["offset"] == offset
        assert page["content"] and page["total_chars"] == len(raw.decode())
        parts.append(page["content"])
        offset = page["next_offset"]
        assert offset is None or offset == sum(map(len, parts))
    assert "".join(parts).encode() == raw
    assert (
        ops.read_source_page(empty_kb, ".", offset=len(raw.decode()), expected_sha256=digest)[
            "content"
        ]
        == ""
    )
    summary.write_bytes(raw.replace(b"Full ledger", b"Second ledger"))
    refused = ops.read_source_page(empty_kb, ".", offset=100, expected_sha256=digest)
    assert refused["details"]["reason"] == "summary_changed" and "content" not in refused


def test_invalid_source_requests_and_missing_or_linked_document(empty_kb):
    for kwargs in ({"offset": 1}, {"offset": -1}, {"max_bytes": 100}, {"expected_sha256": "bad"}):
        assert ops.read_source_page(empty_kb, ".", **kwargs)["error_code"] == "validation_error"
    assert not ops.read_source_page(empty_kb, "../")["success"]
    assert ops.read_source_page(empty_kb, "no_such_place")["error_code"] == "not_found"
    link = empty_kb / "people" / "mirror"
    link.symlink_to(empty_kb / "projects")
    assert not ops.read_source_page(empty_kb, "people/mirror")["success"]
    (empty_kb / "people" / "_summary.md").write_bytes(b"\xff")
    assert not ops.read_source_page(empty_kb, "people")["success"]


def test_compact_write_keeps_paths_and_decision_status(empty_kb):
    base = ["--kb-root", str(empty_kb), "write", "projects/registry", "--compact"]
    runner = CliRunner()
    created = runner.invoke(cli, [*base, "--create"], input="# Lens\n", catch_exceptions=False)
    body = json.loads(created.output)
    assert created.exit_code == 0 and body["success"] and "ancestors" not in body
    assert body["ancestor_paths"] == ["projects", "."]
    stale = runner.invoke(cli, [*base, "--expected-sha256", "1" * 64], input="Stale.")
    assert (
        stale.exit_code == 1 and json.loads(stale.output)["details"]["reason"] == "summary_changed"
    )


def test_mcp_source_matches_cli_and_refuses_mixed_modes(empty_kb):
    pytest.importorskip("mcp.server.fastmcp")
    from kvault.mcp.server import create_server

    server = create_server(empty_kb)

    def call(**args):
        response = asyncio.run(server.call_tool("kvault_read_node", {"path": ".", **args}))
        return json.loads(response[0].text)

    assert call(source=True, max_bytes=1024) == ops.read_source_page(empty_kb, ".", max_bytes=1024)
    assert not call(source=True, parents="all")["success"]
    assert not call(expected_sha256="1" * 64)["success"]
    conflict = call(source=True, expected_sha256="1" * 64)
    assert conflict["details"]["reason"] == "summary_changed"
