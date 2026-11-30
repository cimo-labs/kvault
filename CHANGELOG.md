# Changelog

All notable changes to `knowledgevault` are documented in this file.

## 0.17.4 - 2026-11-29

### Added

- `source` returns exact Markdown in size-bounded pages with a revision digest.
  `write --expected-sha256` and guarded `update-summaries` items use that digest
  to decline stale edits. `write --compact` retains ancestor paths and the
  outcome of the write. `capabilities` lists the optional CLI features.

- `events checkpoint` and `events changes` let a reviewer follow newly committed
  captures, including late imports, corrections and removals. An optional literal
  match returns a bounded, attributable passage for an open question. Use
  `--together` to keep a reference and its requested field visible in one passage. The same
  operations are available through `kvault_events`. [Review guide](docs/reviewing-changes.md)

### Fixed

- Concurrent threads now take turns at the vault write lock. A writer can
  reacquire its own lock while applying a revision-checked edit.
- `mark` reads the current note while holding the write lock. Recording a
  decision could previously restore the old body after a concurrent edit.
- A full-body `write` merges frontmatter under the same lock. It preserves
  decisions another writer recorded while the edit was waiting.

- Searching for an alphanumeric reference such as `RV-314` now previews its
  complete spelling when it occurs in the note. A nearby variant such as
  `RV-314-B` could previously supply the preview for the requested item.

### Changed

- Search counts matching words once per field and computes document frequencies
  in a single pass over the vault. This speeds up multiword queries, including
  complete questions, while preserving scores, result order and previews.
- Searching a subtree or node kind skips scoring ineligible notes. Returned
  scores still use document frequencies from the whole vault.

## 0.17.3 - 2026-11-26

### Fixed

- Managed-node search previews preserve whole words within the requested character
  budget. For example, a compact preview could previously clip the start of “unpaid
  invoice” and display “paid invoice”. Previews now use the same whole-word matches
  as search ranking when choosing which part of a note to show.

## 0.17.1 - 2026-10-01

The agent that reported 0.16.1 ran 0.17.0 for a day and sent back what it
found: the same-day PROPAGATE check reported 26 real findings and one
piece of noise, 32 stacked frontmatter blocks were found and repaired, a
24 KB propagation chain went through as 600 bytes of patches, and four
tool results still overflowed its client. This release is those five
items.

### Fixed

- **PROPAGATE and LOG walk managed directories only.** They walked every
  summary file, so a custom journal layout the owner had listed in
  `.kvaultignore` was still reported, and a node's own `deep_context/`
  notes counted as a child. Both now use the walk every other check uses:
  paths in `.kvaultignore` and the reserved names (`journal/`,
  `deep_context/`) are neither parents nor children. On copies of two real
  KBs the findings are unchanged.

### Changed (MCP)

Measured on copies of two real KBs (about 190 and 500 nodes), 0.17.0 →
0.17.1, in bytes as the client receives them:

- **`kvault_status` fits.** Its depth-2 hierarchy alone was 10 KB on the
  reporting KB. The hierarchy is now rendered under `max_chars` (3,500 by
  default; 0 = no limit) at `hierarchy_depth` (2) or the deepest depth
  that fits, with a `truncated` note: 5,119 → 1,704 on the larger copy.
- **`kvault_search` fits `max_chars`** (3,500 by default; 0 = no limit):
  hits are dropped from the end, with the ancestor gists no remaining hit
  needs, and a `truncated` note says how many. With `parents="gist"`,
  results over 4 KB went from 18 and 15 of 30 queries to 0 and 0 (largest
  3,435); the one plain search over 4 KB in 0.17.0 fits too.
- **`kvault_check` returns `findings` once.** The CLI document's
  per-category copies of it (`warnings` text lines, `summary_warnings`,
  `pending_events`, `retracted_refs`, `structure_warnings`) come only with
  `legacy_lists=true`; their counts stay. A 7-finding PROPAGATE list:
  2,787 → 1,958; the default document: 48 KB and 109 KB → 24 KB and 56 KB.
- **`kvault_validate_kb` carries each issue type's message and fix once**
  (`issue_types`, with the issue's own path written as `<path>`, and a
  count); `issues` keeps type and path, plus a message or fix only where
  it differs from the type's, up to `max_issues` (50; 0 = all). With 32
  stacked blocks: 10,503 → 3,330 and 8,224 → 2,600.
- `max_chars` on `kvault_tree`, `kvault_status` and `kvault_search` counts
  UTF-8 bytes of the text as sent, which is what clients cap.

### Upgrade notes

- Over MCP, `kvault_check` no longer returns the per-category lists unless
  `legacy_lists=true`, and `kvault_validate_kb` moves each type's message
  and fix to `issue_types`. The CLI's `--json` documents are unchanged.
- Over MCP, a search result is cut to 3,500 bytes by default; pass
  `max_chars=0` for the old behaviour.

## 0.17.0 - 2026-10-01

An MCP-only agent on a long-running ~700-node KB reported 13 problems with
0.16.1. Each was checked against the code, and reproduced on copies of two
real KBs where it could be, before anything was written. Five were
correctness bugs: writes that damaged frontmatter or created paths, a
PROPAGATE blind spot, and search hits that were wrong or should not have
been returned. The other eight: tools an MCP-only agent lacked, results
that overflowed clients that inline about 4 KB of tool output, arguments
dropped without a word, whole-body rewrites where an edit would do, batch
operations missing from the ops log, and docs behind the code.

### Fixed

- **Same-day edits were invisible to PROPAGATE.** `check` compared
  `updated` dates first, and a child edited after its parent on the same
  day carries the same date, so it was never reported. Equal dates now
  fall back to the file-time check while both files were last written on
  the day they are stamped with. A git checkout gives a file the checkout
  time: without that limit, 13 nodes on a pulled KB copy, moved months
  after their last edit, were reported stale.
- **Stacked frontmatter.** Content that opens with its own frontmatter
  block (a document read back and re-sent whole) was written below the real
  block by the Python and MCP surfaces; only the CLI parsed it out. Its keys
  are now merged into `meta` (explicit `meta` wins) with a `guessed` note,
  and `validate` reports `stacked_frontmatter` for files already on disk.
  Only a block that parses to a non-empty mapping with string keys counts:
  a `---`-framed heading, a horizontal rule or a block with date keys is
  body text.
- **A summary rewrite with `meta` dropped the rest of the frontmatter.**
  `meta` replaced the block wholesale, so a rollup that passed only a title
  lost `source`, `aliases` and the decisions recorded with `kvault mark`,
  and their findings came back. `meta` now merges onto the existing
  frontmatter; a `null` value deletes a key, and a `removed` note names it.
- **`update-summaries` created paths.** A typo'd path made directories and
  a new summary without a word. It now rewrites only summaries that exist;
  any other path is an item error.
- **Search precision.**
  - The phrase bonus matched raw substrings: the query "ai" earned it
    inside "email" and "detail". It now matches whole tokens.
  - Nodes parked under `deep_context/` were returned as live nodes and
    competed with the node that keeps them. A match there is now folded
    into its keeper when the keeper scores at least half as much (the
    collapse rule's ratio) and is in the results; a `truncated` note lists
    the folded paths, and `include_background` (`--include-background`)
    returns them all. A stronger match is still returned, because
    `deep_context/` also holds an entity's long-form notes. Of 25 queries
    taken from notes text on a real KB whose notes node was in the top
    five, folding whenever the keeper matched at all kept 7 there; this
    rule keeps 21, and for the other 4 the keeper is shown and the note
    names the notes node. The collapse rule checks every path segment, so
    a parked copy no longer collapses its keeper's parents.
  - `.kvaultignore` is honored.
- **`check` crashed on a timestamp in `updated`** (`2026-10-01 09:30:00`
  is read as a datetime and was compared with a date). Its day is used.
- **`kvault_read_nodes` crashed on date-typed frontmatter keys**
  (`2026-09-30: joined` under a mapping). They are written as strings.
- **CLI `update-summaries` said only "Update failed"** when every item
  failed; it now prints each item's error.

### Added

- **Patch mode.** `kvault_write_node(patches=...)`, `kvault write
  --patches` and `update-summaries` items take `[{old_str, new_str}]`:
  each `old_str` must match the body exactly once (overlapping matches
  count), patches apply in order under one hold of the write lock, and a
  miss leaves that node unwritten (an update-summaries batch reports it
  and goes on). Content read back from the file for a patch is never
  split, so a stacked block is left for `validate` to report. Rewriting
  a 15-19 KB hub to change a line cost 40-90 KB of output per propagation
  chain, and agents abandoned chains midway.
- **Capture and events over MCP.** `kvault_capture` and `kvault_events`
  (`list`, `show`, `resolve`, `retract`) bring the capture-first workflow to
  MCP-only agents; `kvault_write_node` takes `event_ids` to promote events in
  the same write.
- **Summary rules at write time.** `write-summary`, `update-summaries` and
  `kvault_write_parent_summary` return `summary_warnings` for what they
  wrote (missing child coverage, too long, ...), so a rollup that misses a
  child is reported by the write, not only by the next `check`.
- **Batch rows in the ops log.** `update-summaries` and batch moves record
  the paths they touched and whether anything changed. Their results carry
  `changed`, and `update-summaries` also `changed_paths`.

### Changed

- **MCP results fit clients that inline about 4 KB.** Tool results are now
  one compact JSON text block. FastMCP indented every result and sent a
  second, structured copy beside it; indentation alone put about a third of
  default searches over 4 KB. Measured on copies of two real KBs (about 190
  and 500 nodes), 0.16.1 → 0.17.0:
  - `kvault_search`, 30 queries per KB: over 4 KB for 20 and 23 queries, now
    for 0 and 1 (4.25 KB). It returns 8 hits by default (was 10), and in
    compact results a note carries `code`, `text` and `next` (`why`,
    `level` and `detail` come with `compact=false`).
  - `kvault_tree`: 11 KB and 36 KB → 3.2 KB and 1.5 KB. The outline stays
    under `max_chars` (3,500 by default, 0 = no limit, else at least 100),
    counted as the client receives it: the deepest depth that fits, then a
    cut at a line, with a `truncated` note. A `format="json"` outline is
    not cut; its note says when it is still over.
  - `kvault_read_nodes`, five hits: 8.9 KB → 4.0 KB. The default budget is
    3,500 characters (was 8,000).
  - `kvault_move_entity` and `kvault_delete_entity`: 40 KB and 37 KB → 4.1 KB
    and 1.9 KB for a deeply nested node. They and `kvault_move_entities`
    return ancestor paths unless `ancestors="content"`.
  - `kvault_generate_daily_artifact`: 37 KB → 0.3 KB; the markdown comes
    only with `include_content=true`.
  - The tool list: 31.4 KB for 30 tools → 28.6 KB for 24.
- **Unknown MCP arguments are refused.** They were dropped, so
  `budget=2000` on `kvault_read_nodes` and `old_path` on
  `kvault_move_entity` ran with defaults. The usual alternative names are
  accepted explicitly: `max_total_chars`, `budget` and `max_chars` for
  `total_max_chars`; `old_path` and `new_path` for `source_path` and
  `target_path`.
- **`update-summaries` items are typed over MCP** (`{path, content |
  patches, meta}`), and every surface refuses an unknown item key: a typo
  such as `metadata` for `meta` was dropped while the rest of the item
  wrote. The item types are written into each tool's input schema rather
  than referenced through `$defs`, for clients that do not resolve `$ref`.
- **`kvault_events` takes only the outcomes and statuses it documents.**
  `outcome="promoted"` is refused (promotion is a write with `event_ids`,
  which stamps provenance), and `status` is pending, resolved or retracted
  (an unknown status returned an empty list).
- **`kvault_write_node` content is a plain string argument.** FastMCP
  (1.12 and later) parses any other string-typed argument as JSON first, so
  a body such as `["step 1", "step 2"]` was refused. Earlier FastMCP parses
  every argument that way.
- **Eight entity-era MCP tools are registered only on request**
  (`kvault-mcp --legacy-tools` or `KVAULT_MCP_LEGACY_TOOLS=1`):
  `kvault_init`, `kvault_read_entity`, `kvault_write_entity`,
  `kvault_list_entities`, `kvault_write_summary`, `kvault_get_ancestors`,
  `kvault_propagate_all`, `kvault_log_phase`. The node tools supersede them.
- The `kvault init` AGENTS.md template, both skills, README, ARCHITECTURE
  and MAINTAINERS describe the 0.17 surface. Older entries below describe
  where their reports came from in general terms.

### Upgrade notes

- MCP tool results arrive as one compact JSON text block, without the
  structured copy (`structuredContent`); a client that read that copy
  should parse the text.
- An MCP call with an argument the tool does not have now fails with a
  validation error naming it.
- A client that calls one of the eight legacy tools needs `--legacy-tools`
  or the current tool.
- `update-summaries` no longer creates a summary; create the node with
  `kvault write --create`.
- `meta` on `write-summary` and `update-summaries` merges instead of
  replacing; pass `null` for a key that should go.
- The `[mcp]` extra needs mcp 1.2 or later (the first release with
  FastMCP); 1.x below 1.2 could not run the server anyway.

## 0.16.1 - 2026-09-26

An agent ran 0.16.0 on a ~1,000-node KB and judged every finding by
hand:
- DUPLICATE: 41 pairs, 39 real, 2 unclear, no noise found.
- DANGLING: 109 findings, 84 real, 24 noise, 1 unclear.

This release removes the DANGLING noise patterns, stops filler words in
titles from hiding DUPLICATE twins, and reports how alike a pair's texts
are.

### Fixed

- **DANGLING noise.**
  - A root category named in a child list is named, not listed as a
    missing child. Boilerplate that mentions the top-level folder was 22
    of the 24 false findings. The price: a removed child named like a root
    category goes unreported.
  - A relative link is a tracker shortlink, not a KB path, when:
    - its first and last parts are plain words (no underscore, not a
      reserved name);
    - the last part names no node;
    - the first part is not a KB directory.

    `issue/123` was read as a child. Links into a moved or removed child
    (`models/drip_irrigation/`, `gone_child/spec/`) and into a
    `deep_context/` are still checked.
  - A backticked `name/` in running prose is not a child-list entry; it is
    as often a code directory.
    - A nested list item or a table row still is when its first token is a
      directory (`` `name/` ``).
    - A bare one is not, since it is as often a config key or a column
      name.
  - A child-list entry written as a link (`- [name](../name/)`) is judged
    by its link alone. A Related list linking a sibling, or an entry
    linking an external page, was reported as a missing child (in 0.16.0
    too). Such an entry still shows that the summary lists children.
- **DUPLICATE: filler words hid twins.** The homonym rule ignores words
  that name the kind of page (Category Summary, Overview, Project,
  Architecture, …). They made one subject's three nodes look like three
  different things. A filler word still tells two same-name nodes apart
  when their texts share under 40% of their words.
- **DUPLICATE: measured overlap, never a false 0.00.** Every pair reports:
  - shingle `jaccard` and `containment`;
  - `words`, the share of the smaller node's content words found in the
    other.

  A value is `None` when a node is too short to measure. In 0.16.0 an
  unmeasured value read 0.00. Paraphrased copies (the usual kind when a
  model rewrites a node) scored 0.00 on shingles while sharing 83% of their
  words. Messages end with "N% of words shared". Word overlap is reported,
  not a signal.

### Changed

- The DANGLING fix line lists every same-name node ("one of a, b") instead
  of calling the first one likely. After a rename or a delete, the name's
  remaining holder can be an unrelated namesake.
- `references.extract_refs`: `list` holds child-list entries only. Two new
  keys are evidence that a summary lists children: `linked` (entries
  written as links) and `dirs` (single-directory code spans).

## 0.16.0 - 2026-09-26

What an agent could not see, and reads that stay small. An MCP-only agent
on a ~1,000-node KB reported eight friction points after running 0.15.2;
each was checked against the code and, where possible, reproduced on copies
of two real KBs before anything was written. Two turned out to be partly
already there (children missing from a summary: `missing_child_coverage`;
the same name at two depths: reported, but hidden by the output cap), and
one was worse than reported (`parents="all"` on search added 510-640 KB).

### Added

- **`DUPLICATE:`** (warn), `kvault/core/duplicates.py`: the same thing filed
  in two places anywhere in the KB. Signals: the same name at two depths
  (moved here from `SIBLINGS`; buckets, per-pair facet layouts and homonyms
  exempt), the same title words, shared aliases (two, an email/phone, or
  mutual naming; never from a dated record *about* the subject), and
  near-identical bodies (5-word shingles, Jaccard >= 0.5 or containment
  >= 0.8). Names and titles made only of dates (`2026_05_13`) are a day,
  not a subject, and never count. Ancestor/descendant pairs, date-series members, stubs,
  `journal/`, `deep_context/` and `distinct_from` pairs are never reported.
  `plan` emits one `duplicate` item per pair with the reversible default:
  fold, then park the other node under the keeper's `deep_context/`. On a
  496-node KB copy: 5 pairs, 4 real, none reported by 0.15.
- **`DANGLING:`** (warn), `kvault/core/references.py`: summary references
  that resolve inside the KB to nothing — relative Markdown links, code
  spans holding a KB path, bare paths (3+ components or an underscore;
  two-part prose such as "and/or" was all noise), and child-list entries in
  summaries that demonstrably list their children that way. Findings name
  same-name nodes elsewhere as the likely new home; `plan` groups them per
  node. A deleted child can never be newer than its parent, so `PROPAGATE`
  was blind to all of these.
- **`move`, `move --batch` and `delete` report referrers**: a `propagate`
  note (`detail.kind = "references"`, each with `now_at`) and
  `referrer_paths` — the other summaries that still point at the old path,
  including relative links inside a moved subtree that its new depth broke.
- **`STALE:`** (warn) and the `verify_by: YYYY-MM-DD` decision key: set with
  `kvault mark <path> --verify-by DATE|+14d|+2w|none` (MCP `kvault_mark`
  `verify_by`) when a node records facts that go stale; reported once the
  date passes, most overdue first, and when the value is not a date.
- **`check --code CODE`** (repeatable or comma list; MCP `codes=[...]`) runs
  and reports only those checks; exit 1 only for a selected hard code. An
  unknown code is a usage error (exit 2), never a clean report.
  **`--max-findings N|0`** on the CLI (0 = every finding). **`--max-lines`**
  is the new name of `--summary-max-warnings` (still accepted); 0 prints
  every line.
- **`parents="gist"`** on `read`, `read_entity` and search: each ancestor as
  `{path, title, gist}`; on search one shared map for all hits (about 2 KB).
- **`read_nodes` / `kvault read a b c` / MCP `kvault_read_nodes`**: up to 25
  nodes in one call under one budget that counts whole nodes as compact
  JSON (`--max-total-chars`, default 20,000; 8,000 over MCP, sized for a
  client that inlines ~10 KB). Up to 50 child paths per node
  (`children_count` past that); `missing`, `omitted` (did not fit) and
  `unreadable` (not UTF-8, a `skipped` note) are listed.
- **Compact search** (`--compact`; `compact=true` over MCP): path, title,
  kind, `last_updated` and a 120-character snippet, without the
  collapsed-path lists; `--snippet-chars N`. MCP `kvault_search` also takes
  `content_max_chars`, `total_max_chars` and `snippet_chars`.
- **Search admits what it cannot see**: a `truncated` note (`detail.kind =
  "not_indexed"`) counts the loose Markdown files under the searched path
  and names the ones containing every query token. `tree` shows `+N loose`
  beside `+N ghost`.

### Changed

- **MCP `kvault_search` returns compact hits by default** (3.2-3.5 KB for
  10 hits on real KBs, from 8.7-9.9 KB); pass `compact=false` for `score`,
  `matched_fields`, `summary_path`, the long snippet, and the
  `collapsed_paths` / `collapsed_by` lists (compact keeps the `collapsed`
  count). The CLI default is unchanged.
- **MCP `parents` parameters are enums in the tool schemas** (`none`,
  `gist`, `immediate`, `all`; `none`/`gist` for `kvault_read_nodes`), so an
  invalid value is refused by the schema before the tool runs.
- **Symlinks.** The tree walk behind `check`, `plan` and the search note
  never walks a symlinked directory: a target inside the KB is walked at
  its real path, and one outside is not the KB's (a symlink loop made 0.15
  `check` recurse until the path was too long, and a link could hide the
  real node from a rule). No read follows a symlink out of the KB: a
  `_summary.md`, legacy `_meta.json` or loose file that resolves outside it
  is not read by `read`, `read_nodes`, `read-summary`, `ancestors`,
  `status --root-summary` or search (which lists it as skipped,
  `outside_kb`).
- `kvault_tree` JSON nodes carry `loose_count`.
- **`parents="immediate"|"all"` on search are bounded**: full documents are
  attached only while they fit in `total_max_chars` (the first hit
  included), with a `truncated` note naming `gist` and `read_nodes`.
  Before, they were attached outside any budget.
- **The same name at two depths is a `DUPLICATE:`**, no longer a
  `SIBLINGS:` line with `detail.kind = "same_name_elsewhere"`. `SIBLINGS:`
  now means names under one parent only.
- **`JOURNAL:` honors `.kvaultignore`.** Its fix line has offered the ignore
  file for a deliberate second layout since 0.15.0, but the check never
  read it.
- **Search `last_updated` is the frontmatter date** (`updated`, then
  `created`, then the file time), not the file time first — on a git clone
  the file time is the clone date.
- **The `propagate` note contract**: "summaries are stale because of this
  operation" — ancestors, or referrers of a moved or deleted path.
- `plan` priorities renumbered for the new kinds (cluster, ghost, series,
  duplicate, siblings, dangling, loose, journal, stale, summary). Items
  that name a path an earlier batch in the same plan moves are deferred to
  the next plan run (a `truncated` note counts them): run in order, a
  duplicate item could otherwise park a node under the stub a batch left.
- **`--summary-max-warnings 0` / `--max-lines 0` print every line.** In
  0.15 a 0 printed only the "(+N more)" counts.
- `mark` results carry `verify_by` in `decisions`; `mark --clear` drops the
  structure decisions only (`distinct_from`, `max_children`, `series_ok`),
  never `verify_by`, which clears with `--verify-by none`.

### Fixed

- **`mark` no longer makes the parent stale.** It stamped today's
  `updated` on the node, so the parent reported `PROPAGATE` (and a leaf
  `LOG`) while the result said `propagation_required: false`; a nightly
  job that ran its own marks finished red. A decision now keeps the node's
  dates and its file time (plus one second, so rsync still sees the edit),
  and a change is journaled; repeating the same mark is a quiet no-op.
- **A journal that cannot be appended to no longer crashes a write.** With
  `--reasoning` (and every `mark`), an unreadable `journal/YYYY-MM/log.md`
  raised after the node was written; it is now a `partial` note.
- **A readable node is never failed by its neighbours**: a parent that
  cannot be decoded is left out of `parents` context instead of failing the
  read (and being blamed on the child), and a malformed legacy
  `_meta.json` reads as no metadata instead of raising.
- **Search and batch reads survive what they could not before**: a
  symlink loop (the search note's tree walk recursed until the path was
  too long, or hung the MCP server), one non-UTF-8 summary (gist parents
  skip it, `read_nodes` lists it as `unreadable`, `read` returns an error
  instead of a traceback), and `include_content` plus full `parents`,
  which spent `total_max_chars` twice (now one budget;
  `parent_chars_returned` is reported). `snippet_chars` counts the `...`
  markers, and each loose file is read only up to 1 MB to test the query.
- **An impossible frontmatter date no longer crashes kvault.** An unquoted
  `2026-09-31` passes the YAML parser and fails in its date constructor
  with `ValueError`, which escaped from `check`, `plan`, `read`, `move` and
  the MCP tools, and `validate` crashed on it. The tolerant parser now
  reads such a block with its dates as text (`STALE:` reports an impossible
  `verify_by`), and `validate` reports it as `malformed_frontmatter`.

### Performance

- **Frontmatter parsing is memoized** (bounded LRU on the exact block text;
  callers get a deep copy). One `check` parsed each summary's frontmatter
  about seven times; YAML was ~80% of its run time. `check` on a 496-node
  KB copy: about 1.7 s in 0.15.2, 1.5 s in 0.16.0 with the three new
  checks. `check` and `plan` output are byte-identical with and without
  the cache.

### Not done

- A configurable journal layout (`kvault journal` writing a weekly tree):
  `.kvaultignore` now lets a deliberate second layout coexist with
  `journal/YYYY-MM/log.md`.
- A KB-wide duplicate guard at create time, and the word-based stale
  heuristic ("pending", "WIP" + age: 117 hits on a 496-node KB).

## 0.15.2 - 2026-09-10

First contact with the KB that motivated 0.15: its agent ran the
migration across ~1,000 nodes and reported back. Two defects and one
guidance gap, all from that report.

### Fixed

- **`write-summary` / `update-summaries` stamp `updated`.** The 2-call
  workflow's second call rewrote the parent but kept its old `updated`
  date, so `check` reported `PROPAGATE` for that parent indefinitely. A
  rewritten summary now carries today's date (and `created` is preserved
  or set); an identical rewrite is a detected no-op (`unchanged` note,
  dates untouched), like `write`. Results carry `changed` and `updated`.
- **`plan` never clusters a hub by its own name.** Twelve `atlas_*` nodes
  under `projects/atlas/` proposed a hub `projects/atlas/atlas`. The clusterer
  now skips the parent's own words when choosing a leading token, so those
  nodes group by their next word (or stay put).

### Changed

- The maintenance skill and the MCP `kvault_update_summaries` docstring say
  to send at most 10 ancestors per `update-summaries` call: each entry is a
  full rollup body, and a 40-entry payload stressed a remote MCP bridge.

### Known

- The `[mcp]` extra stays pinned below 2.x. Migrating the server to the
  mcp 2.x API (`MCPServer`) is a separate change.

## 0.15.1 - 2026-09-10

Corrections that stick, and nothing that waits on a person. 0.15.0's
maintenance loop still had a "monthly (a person)" step and a questions list
addressed to one. Eddie's premise: "human review is not a reasonable
expectation; more likely is the human correcting the agent when it pulls
something wrong from kvault." A correction that only lives in a chat is
re-proposed the next week, so it needs a home the deterministic rules read.

### Added

- **Decisions in frontmatter** (`kvault/core/decisions.py`), honored by the
  create guard, `check`, `plan`, and the strict path:
  `distinct_from: [path, …]` on a node (different things — the sibling
  finding, the same-name finding, and the similarity refusal skip the pair;
  either side may carry it; a bare name means a sibling), `max_children: N`
  on a parent (its own ceiling for `BRANCH:`, the over-fanout note,
  clustering, and the gist switch), `series_ok: true` on a parent (a
  deliberate chronology; `SERIES:` and the fold are suppressed).
- **`kvault mark <path> [--distinct-from X]… [--max-children N]
  [--series-ok] [--clear]`** and MCP **`kvault_mark`**: record a decision
  in one command, through the normal write path (validated, no-op aware,
  logged as `mark` in the ops log). `--clear` drops all three.
- **`write_node(..., drop_meta_keys=…)`**: the write path can now remove a
  frontmatter key; a merge could not express it.

### Changed

- **A batch may carry `--new-root` only when it does not increase the root
  count.** Consolidating 23 roots into hubs runs unattended; a batch that
  would add a root is refused with the counts, and the deliberate path is
  `kvault write <root>/<node> --create --new-root`. Single moves keep the
  flag as an explicit override.
- **Every `plan` question carries a default action**, and `plan` items say
  how to record the other decision (`kvault mark … --distinct-from`,
  `--max-children`, `--series-ok`). The human label reads "Decisions (each
  has a default; act on it, record it with kvault mark if it should stick)".
- **The maintenance skill has no human step.** The monthly review is a
  headless pass over remaining defaults; a new "Corrections" section says
  what to do when the owner says something is wrong: fix the tree, then
  `kvault mark`, then report one line each.

## 0.15.0 - 2026-09-10

Structure guards, complete and bounded checks, and a maintenance engine.
Motivated by an audit of a 1,045-node KB driven by an MCP-only agent: 119
flat children under `projects/`, 23 root categories, `infra/` beside
`infrastructure/` beside `tech/infrastructure/`, 12 loose root files, two
journal layouts — while `validate` reported 0 errors and 0 warnings. Every
symptom was a legitimate `write --create` that nothing looked at; the
orientation tree prunes to 20 children so the agent never saw the sibling it
duplicated; deep creates minted summary-less parents no surface could see;
and `check` — the only command that knew about fan-out — was not exposed
over MCP. Reproduced on a synthetic fixture before any of this was written.

### Added

- **Write guards on `--create`** (CLI, MCP, Python). A create is refused
  when it would add a root category to a KB that already has roots
  (`--new-root` / `new_root=true` to do it deliberately; a bare KB's first
  roots are allowed and noted) or when a sibling has the same words
  (`release_note` beside `release_notes`; `--allow-similar` /
  `allow_similar=true` to override). Near-duplicate names (token prefix,
  4+ character prefix on single words, stemmed Jaccard ≥ 0.5), the same
  basename elsewhere in the tree, and a parent pushed past
  `MAX_DIRECT_CHILDREN` are reported as **`structure` notes** — the 11th
  note code, contract "this write changed the tree's shape in a way worth
  a look", `detail.kind` ∈ `similar`, `over_fanout`, `new_root`.
- **No more ghost parents.** A create or move whose path needs missing
  intermediate parents writes a self-flagging stub summary for each
  (`source: kvault-stub`, body says "Placeholder" so `check` keeps
  reporting `placeholder_language` until it is rewritten), emits a
  `created` note naming them, and lists them in `ancestor_paths` so the
  2-call workflow rewrites them. Before: `mkdir(parents=True)` and
  silence; the fixture root showed `[3 children]` while holding 22
  directories.
- **`check` sees the whole tree.** `BRANCH:` now includes the root (it
  was exempt). Four warn-only prefixes: `GHOST:` (directory with no
  summary), `SIBLINGS:` (near-duplicate sibling names, capped at 5 pairs
  per parent; the same basename at more than one depth), `LOOSE:` (files
  outside the node convention), `JOURNAL:` (files off
  `journal/YYYY-MM/log.md`, `journal/archive`, `archive/journal`).
  `--max-children N`. `check --json` gains `version`, `did`, a unified
  `findings` list (`{code, path, message, level, detail, fix}`, hard
  first), `structure_warnings`, `truncated` (hidden count per code), and
  `ignore_patterns`; every warn-class list is capped at 50 per code.
- **`SERIES:`** (warn-only): a parent whose children differ only by
  date/time words — a chronology written as nodes. Calibrated on a real
  KB with 40 daily "source boundary" cards under one parent; those cards
  are one `SERIES:` line now instead of 60 `SIBLINGS:` pairs, and members
  of one series never collide with each other.
- **`LOOSE:` knows what it found.** Markdown with frontmatter is a
  `legacy_node_file` (knowledge in the pre-directory layout, invisible to
  search and tree; the fix is to adopt it as a node and `plan` emits the
  `kvault write … < file && git rm file`); plain Markdown is a `supporting_doc`; anything else an
  `artifact`. Files named `_*` are the KB's own internals and are skipped.
  On a real KB 61 of 70 loose files were legacy node files.
- **`.kvaultignore`** at the KB root: one fnmatch pattern per line
  against the KB-relative path; a directory pattern covers its subtree.
  Tooling directories and files (`scripts/`, `sources/`,
  `requirements.txt`) go here so `check`, `validate`, `tree`, and the
  guards treat them as not-nodes rather than as ghosts.
- **`kvault plan [PATH] [--limit N] [--json]`.** An ordered, bounded
  maintenance worklist derived from `check`: `cluster` items for every
  parent over the ceiling (children grouped by leading word, one new
  parent per group of 3+, with the exact `move --batch` command and a
  `moves` list), then `ghost`, `siblings`, `loose`, `journal`, `summary`
  items with commands. Judgment calls come back as `questions`. Never
  applies anything. On the audit fixture it turns 119 flat children into
  12 groups.
- **Reserved directories stay put.** `move` refuses `journal` (or anything
  under it) and a bare `deep_context/` as a source, and refuses a target
  named `journal`/`deep_context` or placed under `journal/`; folding INTO
  `<node>/deep_context/` is the documented exception. A batch also rejects
  a target that lies inside another move's source (it would be recreated
  as a ghost root), and `move` re-checks its target inside the write lock.
  A stub is never written for a reserved component, so a fold leaves
  `deep_context/` invisible as a node while search still reaches every
  moved card.
- **`plan` series items are safe to run**: a root-level series passes
  `--new-root`; an existing hub (or a same-words twin sibling) is updated,
  not recreated; a parent named like the series folds into its own
  `deep_context/`; children named by date alone and reserved keys become
  questions; a series under a cluster's moves is not emitted; every file
  path in a command is shell-quoted; `plan ./path` works.
- **Root categories can be moved** (`move` and `move --batch` validate node
  paths, so a one-component source or target is fine; only `.` is refused).
  Consolidating 23 roots into hubs is the case the batch exists for, and
  0.14's entity-path rule made it impossible. A root cluster's batch
  command carries `--new-root` for its hub.
- **`kvault move --batch [--dry-run] --confirm`** reads a JSON list of
  `{from, to}` from stdin and runs it under one lock with one confirmation
  and one combined `ancestor_paths`; every move is validated before any
  runs (duplicate or overlapping sources, and a target that overlaps
  another target, reject the whole batch), a target that appears
  mid-batch fails that move instead of nesting the source inside it, and a
  mid-batch failure is a `partial` note naming what moved and what did
  not. In human mode `--batch` without `--confirm` says why it cannot
  prompt (stdin is the payload). `move --new-root` for single moves.
- **MCP**: `kvault_check` (the `check` document), `kvault_plan`,
  `kvault_move_entities`; `new_root` and `allow_similar` on
  `kvault_write_node` / `kvault_write_entity`; `new_root` on
  `kvault_move_entity`; `children` on `kvault_prepare_summary_update`.
- **`tree`** annotates directories no surface can see: `[N children, M
  total, +K ghost]`.
- **`kvault.core.check`**, **`kvault.core.structure`**,
  **`kvault.core.plan`**; `run_checks`, `build_plan`, and `Finding`
  exported from `kvault`.
- **`skills/kvault-maintenance/SKILL.md`**: per-session, nightly, weekly,
  and monthly procedures that execute `plan`, plus the one-time
  consolidation recipe. Cron and systemd jobs load it alone.

### Changed

- **Same-basename findings skip layouts that are not twins**: `a_m`/`n_z`
  alphabetical buckets under two branches, and one basename under sibling
  parents at the same depth (`customers/{key,standard}/industrial_oem`, a
  tier × segment facet). What remains carries each node's title so an
  agent can dismiss a false twin in one read (`people/family «Family»` vs
  `people/friends/family «Family Friends»`).
- **`plan` folds a series and adopts legacy files through kvault.** A
  `series` item carries the `move --batch` payload that moves the dated
  nodes under one new hub's `deep_context/` (nothing deleted, search still
  reaches every node; the hub is a stub until the agent writes the current
  state). A `loose` item adopts a legacy node file with `kvault write
  <node> --create < file` so the write is validated, guarded, and logged;
  the raw `git mv` form left `WRITE:` findings behind on a real KB. The
  clusterer never keys on a date token (six meeting notes are not a
  cluster called `2026`).
- **`plan` cluster items carry `members` (name + gist, first 12) and
  `hub_name_is_placeholder`**, so an agent can refine a cluster and name
  the hub without reading every member. The questions list is addressed
  to whoever has the evidence, not to "a person".
- **`plan` collapses**: one `siblings` item per parent (with the top pairs)
  and one `loose` item per directory (with adopt commands for legacy node
  files). The uncollapsed form on a real 564-node KB was 131 items.
- **`tree`** never counts a reserved parent's children as ghosts
  (`journal/` months are the canonical layout).
- **`prepare_summary_update` is bounded.** `children="auto"` (default)
  returns full child bodies up to `MAX_DIRECT_CHILDREN` and
  `{path, kind, title, gist, updated}` above it, with a `truncated` note
  and `children_mode` in the result; `"content"` / `"gist"` force either.
  The digest always covers full content. On the fixture the 119-child
  payload drops from 56 KB to 23 KB. Notes and counts now precede the
  `children` payload in the result.
- **`validate` reports `ghost_directory` warnings** (`valid: false`). A
  KB that keeps tooling directories inside the root needs a
  `.kvaultignore` before its next green `validate`.
- **`missing_child_coverage` messages are bounded** to eight names plus
  `(+N more)`; `details` gain `missing_count` and `child_count`. The 0.14
  line on a 118-child parent was 4,712 characters.
- `kvault.cli.check` is a thin renderer over `kvault.core.check`; it
  re-exports `check_propagation`, `check_journal`, `check_frontmatter`,
  `check_directory_size`, `_get_updated_date` for existing importers.
- `kvault move`'s positional arguments are optional when `--batch` is given.

### Fixed

- **The `[mcp]` extra is pinned to `mcp<2`.** mcp 2.x renamed `FastMCP` and
  changed the tool API; a fresh install of the extra produced a
  `kvault-mcp` that reported "MCP dependencies not installed". The MCP
  test modules skip when the import fails, so this had been invisible to
  a local run; CI's pinned environments never hit it.

### Frozen

- `check` human output stays tier-invariant and `--json` one document. The
  line-prefix vocabulary is now `[KB]`, `SUMMARY:`, `PENDING:`,
  `RETRACTED:`, `GHOST:`, `SERIES:`, `SIBLINGS:`, `LOOSE:`, `JOURNAL:`.

## 0.14.0 - 2026-09-06

Bounded outputs and a version handshake. Motivated by an audit of a 191-node
KB whose root summary had grown to 7,300 words / 29 dated "delta" sections
while `check` stayed green, whose agent-facing outputs were unbounded
(`status --json` 56 KB, `ancestors` 116 KB, `events list` 144 KB), and where
a deployed skill document described 0.13.0 against a 0.12.1 runtime with no
way for an agent to notice.

### Added

- **`kvault --version`**, a `version` key first in `status --json` (first
  after `success` in MCP `kvault_status`; also the first human line), and
  **`kvault doctor [--json]`**: version, python, install
  location, MCP extra, KB root and how it was resolved, root-summary size,
  event counts, ops-log writability, allowed-root error, `KVAULT_*` env. A
  missing KB is a finding; the exit code is always 0. In the J1 matrix.
- **`check` ceilings.** Two warn-only `SUMMARY:` codes: `too_long`
  (`min(2000, 1000 + 50*children + 5*descendants)` words;
  `--summary-max-words N` = hard ceiling, `0` = off) and `stale_history`
  (more than `--summary-max-dated-sections` (3) dated/delta H2–H6 headings;
  `0` = off). A parent whose only children are background dirs
  (`deep_context/`, see `core/conventions.py`) is budgeted as a leaf.
  Calibrated on the audited KB: flags exactly its seven accreted parents,
  passes every healthy one.
- **`capture` refuses shell-mangled bodies.** The residues left when
  agent-authored text goes through `echo "…"` under zsh (`,208.25`, `.00`,
  `/bin/zsh.00` or `zsh.00` depending on how the shell was invoked) return a
  `validation_error` naming the match and the quoted-heredoc fix;
  `--allow-suspicious` bypasses. A tripwire, not a
  guarantee — a bare `$250` vanishes without residue. Legacy import is
  tolerant.
- **`events retract <id> --reason TEXT [--superseded-by ID]`** (outcome
  `retracted`, allowed on pending and resolved events, prior resolution kept
  under `previous`; calling it again with `--superseded-by` amends the
  supersession) and **`RETRACTED:`** findings in `check` for nodes whose
  `source_refs` cite a retracted event — cleared by rewriting the node with
  `write --event <corrected capture>`, which now drops retracted refs (a
  `removed` note says which). `events list --status retracted`
  (`--status resolved` excludes retracted events).
- **Search filters and reporting**: `--kind {root,category,entity}`
  (repeatable), `--path PREFIX`, `--no-collapse`; `collapsed`,
  `collapsed_paths` and `collapsed_by` (ancestor → the descendant that
  justified dropping it) in the result and a `truncated` note naming what
  was collapsed. MCP `kvault_search(collapse, kind, path_prefix)`. A node
  whose only child is a background dir is `kind: entity`, so `--kind entity`
  keeps it.
- `status --root-summary` / MCP `include_root_summary`; `root_summary_chars`
  always. `ancestors --paths-only` and an `ancestor_paths` list always; MCP
  `kvault_get_parent_summaries(ancestors="paths"|"content")` and aliases.
  `events list --limit N` (default 50, `0` = all) and `--since YYYY-MM-DD`,
  with `total_matched` and a `truncated` note. `artifact daily --json`
  reports `content_chars`.
- `kvault/core/conventions.py`: `BACKGROUND_CHILD_DIRS = ("deep_context",)`
  — the one place two rules (summary ceilings, search collapse) agree on
  which child directories are supporting material rather than nodes.

### Changed

- **Search collapses propagated copies.** A root/category hit whose matched
  fields are only body/headings is dropped when a kept strict descendant
  (never a background child) scores at least half as much AND lands inside
  the returned page — evicting a rollup for a node the caller never sees
  would lose the fact, so such ancestors are reinstated; anchored matches
  (path/title/aliases) never collapse. Equal scores now prefer the deeper
  node (root is depth 0). Before: the tie-break sorted shallowest-first, so
  root outranked the canonical leaf for every propagated fact.
- **`read` defaults to `--parents none`**; MCP `kvault_read_node` and
  `kvault_read_entity` likewise (`parents="immediate"` restores the parent
  summary). Python `read_node`/`read_entity` defaults are unchanged.
- **`status --json` omits `root_summary`** unless requested.
- **`artifact daily --json` omits `content`** unless `--stdout`.
- **`events list` shows the newest 50 by default** (`--limit` must be ≥ 0;
  `0` = all).
- **MCP write tools default `ancestors="paths"`** (announced in 0.13.0).
- `check_events_promotable` judges by outcome, not status: any outcome other
  than `promoted` blocks `write --event`, so a retracted id fails fast without
  touching the tree.
- `__version__` is single-sourced in `kvault/_version.py`.

### Fixed

- The fallback version string in an uninstalled source tree (was 0.13.0,
  duplicated against `pyproject.toml`).

### Frozen

- `check` human output remains tier-invariant and `--json` remains one
  document (J1). The finding set is **not** frozen: the line-prefix
  vocabulary is now `[KB]`, `SUMMARY:`, `PENDING:`, `RETRACTED:`; adding a
  prefix is a minor-version change listed here.

## 0.13.0 - 2026-08-11

Work reporting. kvault now tells you what it decided, not just what you asked
for — on both the CLI and MCP surfaces. Before this release the interesting
decisions (invented frontmatter, no-op writes, half-failed event promotions,
truncated search results) were computed and then thrown away; the observability
database shipped in 0.5 had **no automatic writers at all**.

### Added

- **Decision notes on every operation.** A closed vocabulary of 10 note codes
  (`autofilled`, `unchanged`, `partial`, `created`, `removed`, `truncated`,
  `skipped`, `waited`, `guessed`, `propagate`), each with a one-sentence
  durable contract in `kvault/core/notes.py`. Notes ride *inside* the result:
  human mode renders them as indented lines under the receipt; `--json` and
  MCP carry them as a `notes` array (with `why`/`next` always included).
  Batch commands collapse per-item notes by code (`{code, count, examples}`)
  so a 40-ancestor maintenance run emits one line, not forty.
- **Output tiers**: `-q/--quiet`, `--explain` (adds the reasoning and the
  exact next command), `--trace` (adds lock waits and mechanics), plus a
  `KVAULT_VERBOSITY` env var for hooks and cron jobs. `partial` notes survive
  even `--quiet` — silencing a half-failure on request is a footgun.
- **`--strict`**: exit 3 when any warning-class note (`partial`, `skipped`,
  broken lock) was emitted. Rejected on `check`, whose exit codes are already
  a contract.
- **The durable ops log finally has writers.** Every successful mutating
  command (CLI and MCP) appends one row to a new `ops` table in
  `.kvault/logs.db`: op, path, `did`, notes, changed/partial flags, duration,
  UTC timestamp, session. Read it with the new **`kvault log tail`** (CLI) or
  **`kvault_log_tail`** (MCP). Appends are failure-proof and off the write
  path — a corrupt or unwritable log can never fail a KB write; the miss
  surfaces as a `skipped` note on both surfaces. Bounded: notes capped at 4 KB, table pruned
  at 5,000 rows. `KVAULT_OPS_LOG=0` disables it; `KVAULT_SESSION` correlates
  the several commands of one logical task into one session.
- New JSON fields (all additive): `changed`, `did`, `notes`, `ancestor_paths`,
  `partial`, `next`, `attempted`/`failed` (update-summaries), `nodes_deleted`/
  `files_deleted` + ancestors (delete), `nodes_moved`/`ancestors_source`/
  `ancestors_target` (move), `created` (write-summary), `total_matched`/
  `limit`/`budget` (search), and per-search-result `content_omitted_reason`
  (`content_max_chars` | `total_budget_exhausted` | `empty_node`) — which
  finally makes `content_truncated` interpretable.
- MCP: `ancestors="content"|"paths"` on the write tools — `"paths"` omits the
  full `ancestors[].current_content` payload, which can exceed 45,000
  characters (90% of a write result) on a mature KB. The default stays
  `"content"` in 0.13.x and flips to `"paths"` in 0.14.0. Docstrings on the
  write/search/delete/move tools now warn about invented provenance, the
  missing stale-children guard on `kvault_write_summary`, and the char budget
  that `parents != "none"` bypasses.
- `kvault init` now writes `.kvault/.gitignore` (`*.db*`, `lock/`) so a fresh
  KB inside a git repo never stages its runtime state.
- Lock contention is visible: waits ≥1s and stale-lock breaks are reported as
  `waited` notes at normal verbosity; sub-second waits surface only at
  `--trace`, and uncontended acquisitions stay silent.

### Changed

- **A no-op write no longer rewrites the file.** It prints `Unchanged:`
  instead of the false `Updated:`, reports `changed: false`, and leaves mtime
  untouched — the byte-identical rewrite was manufacturing spurious
  `PROPAGATE` warnings in `kvault check` and fake recency in search. The
  legacy `_meta.json` cleanup still runs on the no-op path, and a legacy node
  without frontmatter never takes it (the migrating write must run).
  `ancestors`/`propagation_required` deliberately keep their meaning ("do
  ancestor summaries exist to roll up"), so a stale chain from an earlier
  write stays visible on retry.
- **MCP write results are reordered**: `did`/`notes`/`changed`/
  `propagation_required`/`ancestor_paths` now precede `ancestors`. Key order
  is reading order for a model; the bulk payload was being read first.
- `kvault write` appends the ancestor paths to `Ancestors to update: N`, and
  suppresses the line entirely on a no-op.
- `kvault write-summary` prints `Created summary:` when the node did not
  exist — a typo'd path silently forks a new subtree, and now says so (with a
  `created` note). Passing `meta` reports the frontmatter keys it dropped.
- `kvault search --include-content` prints content in human mode at
  `--explain`; it was previously a silent no-op.
- `kvault tree` prints `(showing X of Y nodes — …)` when the view is pruned.
- `kvault log summary` honours `--kb-root` (it was the only KB-scoped command
  that didn't — it read a cwd-relative path) and the group-level `--json`,
  includes ops-table counts, and reports `session_id: null` on an empty
  database instead of a session id minted by the reader itself.
- MCP `kvault_log_phase` no longer mints a new session per call (a production
  DB had accumulated 146 rows across 61 one-row "sessions"); one server
  process is one session. sqlite errors return a structured `system_error`
  instead of escaping as an unhandled ToolError.
- `kvault validate` on a clean KB prints one line, not two.

### Fixed

- A non-UTF-8 `_summary.md` no longer crashes `kvault search` with a
  traceback (`UnicodeDecodeError` is a `ValueError`, not an `OSError`); it is
  excluded and reported as a `skipped` note naming the file.
- An unparseable `--date` on `kvault journal` was silently discarded; the
  entry still files under today, now with a `guessed` note saying so.
- The stale `__version__` fallback (0.11.3) in an uninstalled source tree.
- `tests/fixtures/sample_kb/.kvault/logs.db` is no longer committed to git.

### Frozen

- `kvault check` human output and exit codes are byte-identical at every
  verbosity tier — it feeds `UserPromptSubmit` hooks and automation that
  parses its stdout. New signal is `--json`-only. Pinned by test.
- In `--json` mode kvault emits exactly one JSON document and writes nothing
  to stderr, at every tier. Pinned by a test matrix over every JSON-capable
  command × every tier.

## 0.12.1 - 2026-07-27

Bug-fix release. Three defects found by an external audit of a live 441-entity
knowledge base on 2026-07-26. No migration required.

### Fixed

- **Parent-summary propagation could silently erase children (data loss).**
  `_children_digest()` hashed the *filtered* child list, so any child the node
  API could not read was quietly omitted. The stale-write guard exists precisely
  to reject a parent summary composed from incomplete child state, so it would
  **approve** a rewrite that deleted them. Reproduced against real data: with two
  date-named children on disk, `prepare_summary_update` reported `child_count: 0`
  and `write_parent_summary` accepted a summary reading "No months yet".
  It now raises `ChildDigestError` naming every unreadable path, surfaced through
  MCP as a structured error with a remediation hint. Comparison is normalized on
  both sides, so a mixed-case directory on a case-insensitive filesystem is not
  mistaken for a missing child.

- **Node component pattern rejected valid on-disk nodes.** `^[a-z][a-z0-9_]*$`
  made date-named directories (`journal/2026-03` — which kvault itself writes)
  and digit-leading names (`customers/3d_engineering`) unreachable through the
  node API. Widened to `^[a-z0-9][a-z0-9_-]*$`. The pattern had drifted into two
  copies; it is now defined once in `validation.py`. Applied per component after
  splitting on `/`, so `..` and absolute paths still cannot match.

- **`kvault check` exited 0 on a bad `--kb-root`.** A path that was missing, not
  a directory, or not a KB reported success with no output — indistinguishable
  from a clean knowledge base. Explicit bad paths are now a hard error. The
  silent exit when *no* `--kb-root` is given and auto-detection fails is
  deliberately preserved (it is a `UserPromptSubmit` hook firing in every
  directory) and is pinned by a test.

### Changed

- **Dev tooling is now version-bounded.** `black`, `ruff` and `mypy` were all
  unbounded (`>=23.0`, `>=0.1.0`, `>=1.0`), so CI installed whatever released
  most recently and drifted out from under the code. This caused two separate
  outages: black changed formatting and CI went red on 2026-07-20, unnoticed for
  a week; then ruff 0.16 promoted new rules to stable and `ruff check .` reported
  538 errors against unchanged source. Now `black>=26.1,<27` (marked
  `python_version>='3.10'`, since black 26.x dropped 3.9 while the test matrix
  still covers it), `ruff>=0.14,<0.15`, `mypy>=1.0,<2`.
- mypy now analyses against Python 3.10 rather than 3.9. `click` is an unpinned
  runtime dependency and 8.3+ uses `match` statements, so mypy targeting 3.9
  aborted while parsing click's own source before checking any of ours. 3.9
  support is unchanged and still enforced by ruff's `target-version = "py39"`
  and by the test matrix, which runs on 3.9.

## 0.12.0 - 2026-07-19

**0.12 is additive — no migration, no breaking changes.** The existing
`write` → `update-summaries` workflow is unchanged; capture is optional.

### Added

- **Capture journal**: `kvault capture` records a memory candidate verbatim as a
  pending event under `.kvault/events/` (idempotent by source + source_ref +
  content). `kvault write --event <id>` promotes it — stamps `journal:<id>` into
  the node's `source_refs` and resolves the event in one step; retrying a
  promoted event appends the target, so retries are idempotent. `kvault events
  list/show/resolve` cover triage and non-promotion outcomes; `kvault events
  import --format moss-capture` imports legacy OpenClaw inbox queues
  repeat-safely. `kvault check` flags events pending > 7 days (warn-only
  `PENDING:` findings).
- **Per-KB write lock** (`.kvault/lock/`): mutating operations from concurrent
  kvault processes now serialize, with acquire-time staleness detection and an
  atomic lock break. All file writes are atomic (temp file + rename).
- **Path safety layer** (`kvault/core/paths.py`): traversal, absolute-path, NUL,
  and symlink-component rejection shared by CLI, MCP, and legacy storage.
- `kvault validate` reports `malformed_frontmatter` (such nodes were previously
  invisible to entity scans); `parse_frontmatter_strict` rejects unclosed
  blocks, invalid YAML, duplicate keys, and non-mapping payloads.

### Changed

- `kvault delete` and `kvault move` in `--json` mode require `--confirm`
  (structured `confirmation_required` error otherwise); interactive use keeps
  the y/N prompt. `move` previously had no confirmation in any mode.
- `build_frontmatter` uses `yaml.safe_dump` and requires a mapping.
- Tolerant frontmatter reads now degrade non-mapping payloads to
  no-frontmatter instead of returning a non-dict to callers.

### Fixed

- **`kvault delete` with an empty path could delete the entire KB root**, and
  `.kvault` itself was deletable. Deletion now requires a real semantic node.
- `move` no longer allows moving a node into its own subtree.

## 0.11.3 - 2026-06-14

### Fixed

- **`kvault validate` no longer false-flags filled entities as stubs.** The
  `incomplete_entity` check matched the bare substring `"TBD"` anywhere in an entity
  body, so a fully-populated entity with one real field like `Lead time: TBD` was
  reported as placeholder content. It now flags an entity only when its body is empty
  or consists *entirely* of placeholder lines (`TBD`, `Context: TBD`, `TODO`, …),
  matched whole-line rather than as a substring.

## 0.11.2 - 2026-06-09

### Added

- **Agent skill** (`skills/kvault/SKILL.md`): the orient → research → write → propagate
  workflow and maintenance playbook in the portable `SKILL.md` agent-skills format, usable
  by any skills-aware agent runtime (Claude Code, OpenClaw, etc.). README documents
  per-tool installs.

### Changed

- **README overhauled**: leads with real annotated `kvault tree` output, motivates the
  parent-summaries-as-index design, adds the maintenance loop; comparison table removed,
  import tutorial moved to `docs/importing-data.md`, MCP section condensed.

## 0.11.1 - 2026-06-09

### Added

- **Periodic Maintenance guidance in generated `AGENTS.md`**: `kvault init` now ships a
  maintenance playbook with deterministic refactor triggers driven by `kvault tree`
  annotations (child counts, subtree recency) and `kvault check` summary-quality warnings —
  split fat branches, review stale branches, rewrite flagged rollups, merge duplicates.
  Reinforces search-before-create discipline.

## 0.11.0 - 2026-06-09

### Added

- **Annotated tree outline**: `kvault tree` now prints a compact annotated outline — node
  titles (when they differ from the slug), `[N children, M total]` counts on branches, and
  `~date` most-recent-activity markers (max frontmatter `updated` across each subtree).
- **Explicit truncation markers**: anything pruned by `--depth` or `--max-children` is called
  out in place (`…M nodes below (deepest activity ~DATE)`, `…K more children (M nodes) elided`)
  so a partial view can never silently hide nodes. Counts and recency are always computed from
  the full walk, even for pruned subtrees.
- **Tree options**: `kvault tree [PATH]` accepts a subtree start path, `--max-children`
  (default 20), and `--gist` (one-line summary excerpt per node).
- **MCP `kvault_tree`**: the outline over MCP (params: `path`, `depth`, `max_children`,
  `gist`, `format: text|json`). Text format is roughly 3-4x cheaper in tokens than
  `kvault_list_nodes(recursive=true)` while carrying more information.
- **Python API**: `build_outline(...)`, `render_outline_text(...)`, and `outline_counts(...)`
  in `kvault.core.operations`.

### Changed

- **`kvault tree` depth default**: now unlimited (was 3). The old default silently hid most
  nodes in deep KBs; prefer explicit `--depth` plus the new truncation markers.
- **`kvault tree --json`**: returns a structured outline envelope (`total_nodes`,
  `shown_nodes`, nested `outline` with counts and `truncated` markers) instead of a wrapped
  text string.
- **`kvault status` hierarchy**: uses the annotated outline (depth 2) instead of the bare
  directory tree.
- **No-op writes preserve dates**: `kvault write` / `kvault_write_node` with an identical
  body and meta no longer refreshes `updated` (or `created`), so bulk re-writes don't flatten
  the recency signal.

### Removed

- **`build_hierarchy_tree`**: replaced by `build_outline` + `render_outline_text`.
- **Tree output of non-node directories**: directories without `_summary.md` (e.g. raw
  `journal/` subfolders) no longer appear in `kvault tree`; the `✓` summary markers are gone
  since every listed node has a summary by definition.

## 0.10.0 - 2026-05-03

### Added

- **Strict MCP parent-summary updates**: Added `kvault_prepare_summary_update` and
  `kvault_write_parent_summary` so MCP clients can read all direct child summaries before writing
  a parent rollup.
- **Stateless child-summary digests**: Parent summary writes can now reject stale MCP update
  attempts when a direct child summary changed after preparation.
- **Hierarchy pressure hints**: Strict prepare calls return an advisory `hierarchy_hint` when a
  parent has more than 10 direct children.

### Compatibility

- Existing summary tools, including `kvault_update_summaries`, `kvault_write_summary`,
  `kvault_get_parent_summaries`, `kvault_get_ancestors`, and `kvault_propagate_all`, remain
  available unchanged.

## 0.9.0 - 2026-05-03

### Added

- **Node-first interface**: `kvault read`, `kvault write`, and `kvault list` now operate on any
  visible `_summary.md` node, including root, parent branches, and leaf entities.
- **Structured lexical search**: Added `kvault search`, Python `search_nodes(...)`, and MCP
  `kvault_search` for node-aware discovery across path, title, aliases, headings, and body text.
- **Node MCP tools**: Added `kvault_read_node`, `kvault_write_node`, and `kvault_list_nodes`.

### Changed

- **Read context**: Node reads return the full requested node plus immediate parent context by
  default, with options for no parents or full ancestry.
- **Write behavior**: Node writes preserve existing frontmatter when stdin omits frontmatter, and
  still return ancestor summaries for propagation.
- **CI dependencies**: Development validation now installs `[dev,mcp]` only.
- **Docs and fixtures**: Public examples and test fixtures now use neutral sample data; maintainer
  notes moved to a provider-neutral filename.
- **Packaging metadata**: Release builds use SPDX-style license metadata.

### Removed

- **Optional web UI**: Removed `kvault ui`, the `[ui]` extra, and the Starlette/Jinja/htmx UI
  package to keep kvault focused on files, CLI, MCP, and Python APIs.

### Compatibility

- Existing entity and summary CLI/MCP names remain available as compatibility aliases.

## 0.8.0 - 2026-02-27

### Added

- **Read-only web UI** (`kvault ui`): Browse your knowledge base in a local web browser. Starlette + htmx + Jinja2 — no npm/node required. Optional install: `pip install 'knowledgevault[ui]'`.
  - Dashboard with entity count, health status, and tree preview
  - Two-column tree browser with lazy-loaded navigation (htmx)
  - Entity detail with server-side Markdown rendering (mistune)
  - Live search with 300ms debounce (htmx)
  - Breadcrumb navigation, category summaries
  - Pico CSS (CDN) for responsive classless styling; htmx vendored (~50KB, no CDN dependency for JS)
  - All routes read-only with path traversal defense-in-depth
- **`[ui]` optional dependency group**: `starlette`, `uvicorn`, `jinja2`, `mistune`
- **Summary-quality audit**: `kvault check` now emits warn-only `SUMMARY:` findings for
  parent summaries that are too short, omit immediate child coverage, or contain placeholder
  redirect language.
- **Thin MCP compatibility server**: Restored `[mcp]` extra and `kvault-mcp` entry point with
  root-bound tools backed by `kvault.core.operations`.
- **`httpx`** added to `[dev]` dependencies for Starlette test client
- **New tests**: `test_ui.py` (integration), `test_ui_search.py` (unit)

### Changed

- **CLI option ordering**: Agent-facing commands accept `--json` and `--kb-root` before or after
  the subcommand.
- **Artifact CLI**: `kvault artifact daily` now honors top-level `--kb-root` and supports JSON
  output for machine-readable artifact generation.
- **Entity path validation**: Removed the old max-depth cap while keeping safe lowercase
  component validation and root-escape protection.
- **Init templates**: Freshly initialized KBs now start with parent summaries that satisfy the
  summary-quality audit.
- **Root pinning**: `KVAULT_ALLOWED_ROOTS` is enforced at CLI and MCP boundaries.
- **Public API**: `ObservabilityLogger` is exported from top-level `kvault`, and `__version__`
  is read from package metadata when installed.

### Fixed

- **Starlette/Jinja compatibility**: `TemplateResponse` calls now work across current and older
  Starlette signatures.
- **CI workflow**: Installs `[dev,ui,mcp]` so UI and MCP compatibility tests run where supported.

## 0.7.1 - 2026-02-27

### Changed

- **Multi-tool compatibility**: Renamed the tool-specific agent template to `AGENTS.md`. `kvault init` now generates `AGENTS.md`. Template language generalized for AI coding agents.
- **README**: Added multi-tool quickstart tips table; integrity hook section now shows CLI command first with generic tool language.

### Fixed

- **Click 8.2 compatibility**: Removed `mix_stderr` kwarg from `CliRunner()` in tests (removed in Click 8.2).

## 0.7.0 - 2026-02-25

### Added

- **CLI-first architecture**: All KB operations now available as CLI commands (`kvault read`, `kvault write`, `kvault list`, `kvault delete`, `kvault move`, `kvault read-summary`, `kvault write-summary`, `kvault update-summaries`, `kvault ancestors`, `kvault journal`, `kvault validate`, `kvault status`, `kvault tree`).
- **Shared operations layer** (`kvault/core/operations.py`): Stateless functions backing all CLI commands. All functions take `kg_root: Path` as first argument.
- **Validation moved to core** (`kvault/core/validation.py`): Business rules used by CLI and operations layer.
- **CLI helpers** (`kvault/cli/_helpers.py`): KB root auto-detection, stdin reading, JSON output.
- **Group-level options**: `--kb-root` and `--json` flags on the top-level `kvault` group, inherited by all subcommands.
- **Source tracking**: CLI uses `default_source="auto:cli"` to identify write origins.
- **New tests**: `test_operations.py` (26 tests), `test_cli_commands.py` (28 tests), `test_cli_write_workflow.py` (2 tests).

### Changed

- **`kvault init` output**: Changed "Next steps" from MCP config JSON to CLI usage instructions.
- **Templates**: The generated agent instructions were rewritten for CLI workflow (shell commands, not MCP tool calls). (Renamed to `AGENTS.md` in 0.7.1.)
- **Documentation**: README, generated agent instructions, and CHANGELOG updated for CLI-first architecture.

### Removed

- **MCP server**: The `kvault/mcp/` package, `kvault-mcp` entry point, and `[mcp]` install extra have been removed. CLI commands are now the sole interface. Install with `pip install knowledgevault` (no extras needed).

## 0.6.3 - 2026-02-17

### Security

- Added optional KB-root pinning guard:
  - Init now enforces `KVAULT_ALLOWED_ROOTS` when configured.
  - Returns structured `validation_error` if requested `kg_root` is outside allowed roots.
- Status now reports configured `allowed_kg_roots` when root pinning is enabled.

### Compatibility & Docs

- Aligned README workflow language with staged flow (research -> decide -> execute -> propagate -> log -> rebuild/validate).
- Added packaging excludes for Python cache artifacts (`__pycache__`, `*.py[cod]`) across wheel + sdist (`pyproject.toml`, `MANIFEST.in`) to keep releases clean.

### Testing

- Added root guard coverage.

## 0.6.2 - 2026-02-17

### Added

- Added shared research primitives in `kvault.core.research`:
  - `EntityResearcher`
  - `ResearchCandidate`
- Added `kvault log summary` CLI command for observability session summaries.
- Added tests for research primitives and log CLI behavior.

### Changed

- `ObservabilityLogger.get_session_summary()` now defaults to the latest logged session.
- Added `ObservabilityLogger.list_sessions()` helper.
- Refactored downstream adapter integration to reuse `kvault.core.research.EntityResearcher` instead of local duplicate logic.
- Reconciled architecture and maintainer docs with current module layout.

## 0.6.1 - 2026-02-17

### Security

- Hardened path handling to prevent writes or moves that escape the configured KB root.
  - Summary writes now reject paths outside KB root.
  - Entity moves now validate source and target paths and enforce root containment for both.

### Testing

- Added path traversal regression coverage in `tests/test_e2e_workflows.py`:
  - summary write escape attempts
  - move source/target traversal attempts
  - batch summary update escape attempts
