"""CLI commands for summary operations: read-summary, write-summary, update-summaries, ancestors."""

import time
from pathlib import Path
from typing import Optional

import click

from kvault.cli._helpers import (
    apply_common_options,
    apply_verbosity_options,
    common_options,
    finish_op,
    get_tier,
    output_json,
    read_stdin,
    read_stdin_json,
    record_op,
    resolve_kb_root,
    verbosity_options,
)
from kvault.cli.render import render_notes
from kvault.core import operations as ops


@click.command("read-summary")
@click.argument("path")
@common_options
@click.pass_context
def read_summary(ctx: click.Context, path: str, kb_root: Optional[Path], as_json: bool) -> None:
    """Read a summary file."""
    apply_common_options(ctx, kb_root=kb_root, as_json=as_json)
    kb_root = resolve_kb_root(ctx)
    result = ops.read_summary(kb_root, path)
    if result is None:
        if ctx.obj.get("as_json"):
            output_json({"success": False, "error": f"Summary not found: {path}"})
            ctx.exit(1)
        else:
            raise click.ClickException(f"Summary not found: {path}")
    if ctx.obj.get("as_json"):
        output_json(result)
    else:
        click.echo(f"Path: {result['path']}")
        click.echo()
        click.echo(result.get("content", ""))


@click.command("write-summary")
@click.argument("path")
@verbosity_options
@common_options
@click.pass_context
def write_summary(
    ctx: click.Context,
    path: str,
    kb_root: Optional[Path],
    as_json: bool,
    quiet: bool,
    explain: bool,
    trace: bool,
    strict: bool,
) -> None:
    """Write a single summary file from stdin (frontmatter + body)."""
    apply_common_options(ctx, kb_root=kb_root, as_json=as_json)
    apply_verbosity_options(ctx, quiet=quiet, explain=explain, trace=trace, strict=strict)
    kb_root = resolve_kb_root(ctx)
    raw = read_stdin()

    from kvault.core.frontmatter import parse_frontmatter

    meta, body = parse_frontmatter(raw)
    started = time.monotonic()
    result = ops.write_summary(kb_root, path, body if meta else raw, meta=meta if meta else None)
    record_op(kb_root, "write-summary", result, started)
    if ctx.obj.get("as_json"):
        output_json(result)
    else:
        if result.get("success"):
            # "Updated" for a path that didn't exist hid the fact that a typo'd
            # path silently forks a brand-new subtree.
            verb = "Created" if result.get("created") else "Updated"
            click.echo(f"{verb} summary: {path}")
            render_notes(result, get_tier(ctx))
        else:
            raise click.ClickException(result.get("error", "Write failed"))
    finish_op(ctx, result)


@click.command("update-summaries")
@verbosity_options
@common_options
@click.pass_context
def update_summaries(
    ctx: click.Context,
    kb_root: Optional[Path],
    as_json: bool,
    quiet: bool,
    explain: bool,
    trace: bool,
    strict: bool,
) -> None:
    """Batch-update existing summaries from a stdin JSON array.

    Expects: [{"path": "...", "content": "..."}]. An item may carry
    "patches" ([{"old_str": "...", "new_str": "..."}], each matching exactly
    once) instead of "content", and "meta" to merge onto the frontmatter.
    """
    apply_common_options(ctx, kb_root=kb_root, as_json=as_json)
    apply_verbosity_options(ctx, quiet=quiet, explain=explain, trace=trace, strict=strict)
    kb_root = resolve_kb_root(ctx)
    updates = read_stdin_json()
    if not isinstance(updates, list):
        raise click.ClickException("Expected a JSON array on stdin")
    started = time.monotonic()
    result = ops.update_summaries(kb_root, updates)
    record_op(kb_root, "update-summaries", result, started)
    if ctx.obj.get("as_json"):
        output_json(result)
        if not result.get("success") and any(
            isinstance(item, dict) and "expected_sha256" in item for item in updates
        ):
            ctx.exit(1)
    else:
        if result.get("success"):
            click.echo(
                f"Updated {result['count']} summaries: {', '.join(result.get('updated', []))}"
            )
            render_notes(result, get_tier(ctx))
        else:
            failures = "; ".join(f"{e['path']}: {e['error']}" for e in result.get("errors", []))
            detail = failures or result.get("error")
            raise click.ClickException(f"Update failed: {detail}" if detail else "Update failed")
        if result.get("errors"):
            for err in result["errors"]:
                click.echo(f"  Error: {err['path']}: {err['error']}", err=True)
    finish_op(ctx, result)


@click.command("ancestors")
@click.argument("path")
@click.option(
    "--paths-only",
    is_flag=True,
    help="Omit current_content (the full chain can exceed 100 KB); same as MCP ancestors='paths'.",
)
@common_options
@click.pass_context
def ancestors(
    ctx: click.Context, path: str, paths_only: bool, kb_root: Optional[Path], as_json: bool
) -> None:
    """Get ancestor summaries (root included) for propagation."""
    apply_common_options(ctx, kb_root=kb_root, as_json=as_json)
    kb_root = resolve_kb_root(ctx)
    result = ops.get_ancestors(kb_root, path, include_content=not paths_only)
    if ctx.obj.get("as_json"):
        output_json(result)
    else:
        if result.get("ancestors"):
            for a in result["ancestors"]:
                has_meta = "✓" if a.get("has_meta") else "✗"
                click.echo(f"  {a['path']}  (meta: {has_meta})")
        else:
            click.echo("No ancestors found.")
