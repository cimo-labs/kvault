# Knowledge Base — Operating Rules

> Instructions for AI coding agents that can read files or run shell commands.

## RULES (read these first, every session)

1. **PROPAGATE ALL ANCESTORS.** After any node write, update EVERY `_summary.md` from parent to root.
   If the node is at `people/contacts/professional/education/stella/`, update ALL FIVE:
   - `people/contacts/professional/education/_summary.md`
   - `people/contacts/professional/_summary.md`
   - `people/contacts/_summary.md`
   - `people/_summary.md`
   - `_summary.md` (root)

2. **FIX INTEGRITY WARNINGS FIRST.** If `kvault check` reports `[KB]` issues (or a pre-prompt hook
   surfaces them), fix every PROPAGATE and LOG warning before doing anything else. If it reports
   `SUMMARY:` warnings, improve those parent rollups when touching that area; they are warn-only.

3. **JOURNAL EVERY SESSION.** If you modified any node today, `journal/YYYY-MM/log.md`
   must have an entry for today before the session ends. (Auto-logged if you pass `--reasoning` to `kvault write`.)

4. **FRONTMATTER REQUIRED.** Every node needs `source` and `aliases` in YAML frontmatter.
   `created` and `updated` are set automatically by kvault. When you record a fact that goes
   stale (pending, in review, awaiting a reply, deployed to staging), also set when to re-check
   it: `kvault mark <path> --verify-by +14d`; `kvault check` reports `STALE:` once it passes.
   When the fact is settled, `kvault mark <path> --verify-by none`.

5. **CHECK BEFORE WRITE.** Always browse the tree and read parent summaries before creating new nodes.
   Use `kvault search` and native tools such as `rg` before creating. Never create duplicates.
   kvault refuses a create that has the same words as a sibling (`--allow-similar` only after
   reading both) or that adds a root category (`--new-root` only with the owner's say-so), and
   reports near-duplicates and over-full parents as `structure` notes — act on them.
   Create nodes only with `kvault write --create`: a `_summary.md` written with a file tool
   skips those guards and never reaches the ops log. When the owner corrects a structure
   call, fix it and record the decision with `kvault mark` so it is not re-proposed.

6. **PARENT SUMMARIES ARE ROLLUPS.** Every parent `_summary.md` must be a comprehensive current-state
   summary of all descendant summaries. Do not replace parent summaries with placeholders such as
   "see child files for details."

---

## About the Owner

**This knowledge base belongs to {{OWNER_NAME}}.**

Customize this section with your details.

---

## Structure

```
./
├── _summary.md              # Root: executive view
├── people/
│   ├── family/
│   ├── friends/
│   └── contacts/
├── projects/
├── accomplishments/
├── journal/YYYY-MM/log.md
└── .kvault/
    ├── .gitignore           # Written by init — keeps runtime state out of git
    └── logs.db              # Ops log — every mutating command appends a row
```

---

## Writing to the Knowledge Base (2-call workflow)

### 1. NAVIGATE — Find what exists and decide
Browse the tree and read parent summaries. Use native text search for exact phrases and kvault CLI
for structured node discovery:
```bash
kvault tree                                # Annotated outline of every node — orient here first
kvault tree people --depth 2 --gist        # Zoom into a branch with one-line gists
kvault status --json                       # Health, entity count, compact hierarchy
rg -n "search phrase" .                    # Raw filesystem search
kvault search "search phrase" --compact --json  # Structured node search, one line per hit
                                           # (deep_context/ matches folded into their node: --include-background)
kvault read <path> --json                  # The node; --parents gist adds where it sits
kvault read <a> <b> <c> --json             # Several nodes in one call, one shared budget (--max-total-chars)
kvault list [path] --json                  # List child nodes
```

Then decide:

| Situation | Action |
|-----------|--------|
| Node exists, info is relevant | **UPDATE** existing |
| Doesn't exist, is significant | **CREATE** new |
| Doesn't exist, is trivial | **LOG** in journal only |

### 2. WRITE — Create/update (Call 1)
```bash
kvault write <path> --create --reasoning "why" --json <<'EOF'
---
source: meeting_2026-02-25
aliases: [Alice Smith, alice@acme.com]
---

# Alice Smith

Context and notes here.
EOF
```
Output: `{"success": true, "changed": true, "did": "created ...", "notes": [...],
"propagation_required": true, "ancestor_paths": [...], "ancestors": [{path, current_content, has_meta}, ...], "journal_logged": true}`
A no-op write reports `changed: false` with an `unchanged` note — the file is not rewritten.
`ancestors` still lists the chain, so propagate whenever `propagation_required` is true.

### 3. PROPAGATE — Batch-update ancestors (Call 2)
Read the `ancestors` array from Call 1's output. For each ancestor, compose an updated summary
incorporating the new node, then batch-update:
```bash
kvault update-summaries --json <<'EOF'
[
  {"path": "people/friends", "content": "# Friends\n\nUpdated..."},
  {"path": "people", "content": "# People\n\nUpdated..."},
  {"path": ".", "content": "# Root\n\nUpdated..."}
]
EOF
```
`update-summaries` rewrites summaries that already exist. Send the body only; an item's `meta`
merges onto the existing frontmatter (`null` deletes a key). To change a few lines of a long
rollup, send `patches` instead of `content`:
`{"path": "people", "patches": [{"old_str": "exact current text", "new_str": "replacement"}]}`.
Each `old_str` must match the body exactly once and patches apply in order; a miss leaves that
summary unwritten (reported in `errors`; the rest of the batch still writes). `kvault write
<path> --patches` does the same for one node.

For a long node, `kvault source <path> --json` returns the original Markdown in pages. Continue
with `--offset` set to the returned `next_offset` and `--expected-sha256` set to the first
page's `sha256`. Stop when `next_offset` is null. To apply an edit to that revision, pass
the same digest to `kvault write <path> --patches --expected-sha256 <digest>`.
A stale digest means the node changed. Read the new revision before revising the edit.

Add `--compact` to a write when the ancestor chain is too large for one response. Open each
returned `ancestor_paths` entry that needs a rollup, including `.` for the root. Pass
each ancestor's own source digest as its `expected_sha256` in `update-summaries`.

### Reading the output — notes

Every result carries `did` (one line of what happened) and `notes` — the decisions kvault made
(`{code, text, level, detail?, why?, next?}`; compact search results keep `code`, `text` and
`next`). Three codes require action:

| Code | Meaning | Your move |
|------|---------|-----------|
| `partial` | Part succeeded, part did not | Repair manually — never ignore; shown even at `-q` |
| `skipped` | Something unreadable was excluded; operation continued | Inspect the named file |
| `removed` | Something was destroyed, with a count | Verify the count matches intent |

The rest are informational: `autofilled`, `unchanged`, `created`, `truncated`, `guessed`, `waited`,
`structure` (a near-duplicate name or an over-full parent; act on it), `propagate` (stale
ancestors — the PROPAGATE step above already handles it — or, after a move or delete, other
nodes that still point at the old path, listed in `referrer_paths`).
Tiers: `-q` trims output (`partial` still shows), `--explain` adds why + the exact next command;
`--strict` exits 3 on `partial`/`skipped`/broken-lock notes. Set `KVAULT_SESSION=<task-id>` so the
ops log groups one task's commands — review with `kvault log tail`.

MCP results are sized for clients that inline about 4 KB of tool output, and a result cut to fit
says so in a `truncated` note: `kvault_tree` shows the deepest outline that fits `max_chars`;
`kvault_search` returns 8 compact hits under the same budget, `parents="gist"` adds where each
hit sits (path, title, one line per ancestor), and a match under `deep_context/` is folded into
its node when that node matches about as well and is in the results (`include_background=true`
lists them); `kvault_read_nodes` reads the hits you pick in one call under a 3,500-character
budget (`total_max_chars`); writes, moves and deletes return ancestor paths, not documents;
`kvault_check` with `codes=[...]` and `max_findings=0` returns one code's full list. Avoid
`parents="all"` on search: it attaches every ancestor's full document to each hit until
`total_max_chars` runs out, usually after one or two hits. Unknown arguments are refused, so a
misspelled one fails loudly instead of running with defaults.

MCP clients should use strict parent-summary tools when available:

0. Orient first with `kvault_tree` (annotated outline with counts, recency, and explicit
   truncation markers — far cheaper than recursive `kvault_list_nodes`).
1. Capture the source evidence with `kvault_capture` before writing from it. Promote the event
   with `event_ids` on the write, or close it with `kvault_events(action="resolve")`.
2. Call `kvault_write_node` with Markdown body content and metadata in `meta`, or with
   `patches` (`[{old_str, new_str}]`, each matching once) to change part of an existing node.
3. For each returned ancestor, closest-first, call `kvault_prepare_summary_update`.
4. Compose the parent summary from the returned parent and immediate child summaries.
5. Call `kvault_write_parent_summary` with the new content and returned `children_digest`.
   For a small change to a long rollup, `kvault_update_summaries` with `patches` sends only
   what changes.
6. If `workflow_error` reports a stale digest, prepare that parent again and rewrite from the
   current direct children.
7. If a `hierarchy_hint` is returned, split the hierarchy when there is an obvious grouping;
   otherwise still keep the parent summary comprehensive.
8. Call `kvault_validate_kb` after larger edits.

---

## Periodic Maintenance

Start KB sessions with an orientation pass: `kvault tree`. The annotated outline shows child
counts, descendant totals, and most-recent activity (`~date`) per branch. Act on what it shows:

| Signal | Action |
|--------|--------|
| Branch with >10 children (`[N children, ...]`, `BRANCH:` from `kvault check`) | `kvault plan <path>` → run the `cluster` item's `kvault move --batch --confirm` payload → rewrite the new hub, then the chain (`kvault update-summaries`) → `kvault validate` |
| `[+K ghost]` in the tree, `GHOST:` from `kvault check` | A directory with no summary — write one (`kvault write <path> --create`) or list it in `.kvaultignore` if it is tooling |
| `SERIES:` / `SIBLINGS:` / `LOOSE:` / `JOURNAL:` from `kvault check` | Fold dated nodes with the `series` item from `kvault plan` (they become one current-state node's `deep_context/`; new timeline entries go to `journal/`); merge or nest the twins; adopt legacy node files as nodes and move supporting files into `<node>/deep_context/`; fold stray journal files into `journal/YYYY-MM/log.md`, or list a deliberate second layout in `.kvaultignore` |
| `DUPLICATE:` from `kvault check` | The same thing in two places (same name, title, aliases, or text). Read both: same thing → fold the unique facts into one node and park the other under its `deep_context/`; different things → `kvault mark <a> --distinct-from <b>` |
| `DANGLING:` from `kvault check` | A summary points at a path with nothing there. Point it at the node's current path (the finding names same-name nodes elsewhere) or drop it |
| `STALE:` from `kvault check` | The node's `verify_by` date passed. Re-check its time-sensitive facts and rewrite what changed; still time-sensitive → `kvault mark <path> --verify-by +14d`; settled → `--verify-by none` |
| Branch `~updated_max` older than ~6 months | Review for stale or dead content; update, merge, or prune |
| `SUMMARY:` warnings from `kvault check` | Rewrite the flagged parent summaries as comprehensive rollups — this is real maintenance work even though the command exits 0. `too_long`/`stale_history`: fold, never split into sub-files |
| Near-duplicate titles or aliases | Verify identifiers exactly (email/phone) → fold the facts into the canonical entity → park the other under its `deep_context/` (a move, not a delete, so it can be undone) |

Before creating any node: `kvault search "<name/topic>" --json` and `kvault tree <target-branch>`.
Update beats create; journal-only beats trivial create.

---

## Node Format

```markdown
---
created: 2026-01-23
updated: 2026-01-23
source: manual
aliases: [Alice Smith, alice@acme.com]
---

# Alice Smith

Context and notes here.
```

**Required:** `source`, `aliases`
**Auto-set:** `created`, `updated`
**Optional decisions** (set with `kvault mark`): `distinct_from`, `max_children`, `series_ok`,
`verify_by`

---

## CLI Commands Reference

**Node:** `kvault search`, `kvault read`, `kvault write` (stdin; `--patches` for exact edits), `kvault list`
**Capture:** `kvault capture` (stdin), `kvault events list|show|resolve|retract`
**Compatibility:** `kvault read-summary`, `kvault write-summary` (stdin), `kvault update-summaries` (stdin JSON), `kvault ancestors`, `kvault delete --confirm`, `kvault move --confirm` (destructive — both require `--confirm`), `kvault move --batch --confirm` (stdin JSON list of `{from, to}`)
**Maintenance:** `kvault plan [PATH] [--limit N]` (ordered worklist with commands; never applies anything), `kvault mark <path> [--distinct-from X] [--max-children N] [--series-ok] [--verify-by DATE] [--clear]` (record a decision the rules honor)
**Journal:** `kvault journal --source TEXT` (stdin JSON)
**Validation:** `kvault validate`, `kvault check [--code X] [--max-findings N|0]` (prefixes: `[KB]`, `SUMMARY:`, `PENDING:`, `RETRACTED:`, `GHOST:`, `SERIES:`, `SIBLINGS:`, `DUPLICATE:`, `DANGLING:`, `LOOSE:`, `JOURNAL:`, `STALE:`)
**Status:** `kvault status`, `kvault doctor` (runtime/version/KB binding), `kvault tree [path] [--depth N] [--max-children N] [--gist]`

All agent-facing commands support `--json` for machine-readable output and `--kb-root` to specify
the KB root (auto-detected from cwd by default). These flags work before or after the subcommand:
`kvault read people/friends/alice --json --kb-root ~/example_kb`.

---

## Session Startup

No init call needed. kvault CLI auto-detects the KB root from the current directory.
Just `cd` into (or use `--kb-root` to point at) the knowledge base and start working.
