# Review captures that arrived since a commit

A supplier can send a drawing on Monday and the importer can file it on Thursday. To follow an open question across imports, save the committed revision at the end of each review. This works with a local Git checkout, including a vault stored in a subdirectory of a larger repository.

```sh
kvault --json events checkpoint
kvault --json events changes --after-commit "$previous_commit" \
    --match 'Q-71' --match 'pad dimensions' --passage-chars 650
```

Use the full commit ID from a successful checkpoint. Each phrase must occur in the same capture. Add `--together` to require all phrases within one bounded passage. Without it, `match_outside_passage` lists the zero-based positions of query phrases matched elsewhere in the source. A passage can mention two orders, or quote a previous email. Check whether the evidence actually attributes the update to the requested order. Matching is case-insensitive and allows whitespace across line breaks. A hyphenated part number containing a digit matches as a whole identifier. For example, Q-71 and Q-71-B are distinct. Phrase matching covers the entire saved body, including any quoted correspondence. Open the complete capture with `kvault --json events show ID` to check who said what, about which item and when.

Without `--match`, the result lists added, updated and removed event IDs and their Git blob IDs. This is the net difference between two snapshots. If a capture was added and removed between those endpoints, it has no net difference. A file with a different month and identical ID and blob represents the same capture. Use adjacent commits to inspect every recorded transition. Uncommitted captures appear after the next commit.

With `--match`, each result provides a passage from the current eligible capture version, with offsets into the decoded body returned by `events show`, and a SHA-256 digest of its UTF-8 bytes. A new or corrected attribution can also produce a match. Filing an existing capture into a node does not by itself introduce new source text. Quotes refer to text stored by the importer, which may be a human message or a summary. The capture date, source date, and date of admission to the vault can differ.

Pending captures and captures filed as promoted or journal-only are eligible. Removed, retracted, rejected, duplicate and no-op captures are withheld from passage results. A change to the body or its source metadata, a local edit or an unreadable record also prevents quoting the older version. If only the filing disposition changed, the response can still quote the historical capture and reports its current disposition when it differs. The reader checks the currently materialized file before returning a passage, including Git checkout conversions. Read `matched_source_exclusions`, `skipped` and `complete` before interpreting an empty result. A new field can still arrive through a different source, and matching text alone does not establish that a condition has been fulfilled.

The default JSON document fits 4,000 bytes. If a passage cannot fit, its pointer carries `passage_omitted`. Increase the byte budget or open the source. To continue a page, pass the original `through_commit`, the returned `next_offset`, and the same query. With phrases, also pass `match_sha256` as `--expected-match-sha256`. If the available matches change between pages, start again at offset zero. Matched pages recheck the whole interval for source changes. For broad backfills, use a larger page and byte budget. Small, frequent review intervals reduce scanning. An interrupted or incomplete review keeps its previous checkpoint for retry. After a complete review, persist the returned `through_commit` as the next starting point.

The stock MCP tool exposes the same results through `kvault_events` with `action="checkpoint"` or `action="changes"`. `after_commit`, `through_commit`, `match`, `together`, `limit`, `offset`, `passage_chars`, `max_bytes` and `expected_match_sha256` correspond to the CLI options. The caller owns its checkpoint so independent reviews can proceed at different rates.
