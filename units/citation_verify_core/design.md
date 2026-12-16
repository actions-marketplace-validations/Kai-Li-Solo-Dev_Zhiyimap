# Unit Design: `citation_verify_core` (v3.0)

- **Unit**: `citation_verify_core` (Layer 2 — Format-Agnostic Anti-Hallucination Citation Verifier)
- **Language / Runtime**: Python 3.11+, stdlib only (`re`), zero I/O
- **Dependencies**: None
- **Complexity Ceiling**: `CC <= 6` and `nesting <= 2` per function (hard cap `<= 10`)
- **Signed Decisions Honored**:
  - `d_v3_verify_report`: Retains format-agnostic `[type:fact_id]` anti-hallucination existence verification without imposing report templates, required headings, or conflict-coverage opinions.
  - `d_v3_per_type_envelope`: Reads each Type's `facts` list verbatim from `catalog["types"][type_id]` without mutating the catalog or rewriting semantics.
  - `d_v3_bridge_fact_only`: Fact-existence verification only; zero semantic verdicts, severity scoring, or `rule` blocker synthesis.

## File Scope

- **Product file (sole permitted target)**: `zhiyimap/core/citation_verify_core.py`
- **No other files** in `zhiyimap/` may be created or modified by this unit.

## Non-Goals

- Does **not** perform any filesystem, subprocess, network, or stdout/stderr I/O.
- Does **not** mutate the input `catalog`.
- Does **not** enforce any report layout, section headings, markdown structure, or semantic coverage rules.
- Does **not** add CLI flags, argparse wiring, or third-party runtime dependencies.

## Design Notes

1. **Fail-Closed Catalog, Text, and `min_citations` Validation (`SPEC-CVC-01`)**:
   - `_build_fact_index` requires `catalog` to be a `dict`, `catalog.get("schema_version") == "3.0"`, and `catalog.get("types")` to be a `dict`.
   - Every key in `catalog["types"]` must be a non-empty `str`, and every value must be a `dict` whose `"facts"` entry is a `list` of `dict` objects each containing a non-empty `str` `"fact_id"`. Any violation raises `ValueError` fail-closed. Registered Types with `"facts": []` are valid and map to an empty `set()`.
   - `_validate_text` requires `isinstance(text, str)`, raising `ValueError` otherwise.
   - `_validate_min_citations` rejects `bool` (`isinstance(min_citations, bool)`), non-`int`, or negative values (`< 0`) with `ValueError`.
2. **Fenced Code Block Stripping & Format-Agnostic Extraction (`SPEC-CVC-02`)**:
   - `_strip_fenced_code_blocks` removes triple-backtick fenced code blocks (` ``` ... ``` `, including multiline fences and unclosed trailing fences via `re.compile(r"```[\s\S]*?(?:```|\Z)")`) by replacing each block with a single space `" "` before token extraction, preventing code literals from being misparsed as citations and preventing adjacent tokens from fusing. Inline single-backtick code is not treated as a fenced block.
   - `_extract_citations` scans cleaned text in order of appearance with `_VALID_CITATION_RE = re.compile(r"\[([a-z][a-z0-9_]*):([A-Za-z0-9._-]+)\]")`, returning `list[tuple[str, str]]`.
   - `_extract_malformed` scans cleaned text with `_MALFORMED_CITATION_RE = re.compile(r"\[(?:[a-z][a-z0-9_]*:|:[A-Za-z0-9._-]+|[a-z][a-z0-9_]*:[A-Za-z0-9._-]+:[^\s\[\]]*)\]")` to detect `[<type>:]`, `[:<id>]`, and `[<type>:<id>:<extra>]` tokens (mutually disjoint from `_VALID_CITATION_RE` and scoped so ordinary prose like `[Note: see above]` or `[https://example.com]` is not falsely flagged), returning sorted unique raw bracketed strings.
3. **Exact Existence Verification (`SPEC-CVC-03`)**:
   - `_partition_citations` deduplicates extracted `(type_id, fact_id)` pairs and classifies each via `_classify_citation`:
     - If `type_id` is absent from `fact_index`: records `{"citation": f"{type_id}:{fact_id}", "reason": "unknown_type"}`.
     - Else if `fact_id` is absent from `fact_index[type_id]`: records `{"citation": f"{type_id}:{fact_id}", "reason": "unknown_fact_id"}`.
     - Otherwise: records `f"{type_id}:{fact_id}"` in `valid`.
   - `valid` is sorted ascending lexicographically; `missing` is sorted ascending by `"citation"`.
4. **Deterministic Pass/Fail Summary (`SPEC-CVC-04`)**:
   - `total_citations` is the total number of extracted valid-syntax `[type:fact_id]` occurrences in cleaned text (including duplicates).
   - `unique_valid` is `len(valid)`.
   - `ok` is `True` iff `len(missing) == 0 and len(malformed) == 0 and total_citations >= min_citations`.
   - Returns `{"ok": ok, "total_citations": total_citations, "unique_valid": len(valid), "valid": valid, "missing": missing, "malformed": malformed, "min_citations": min_citations}`.

## Function List Lock

### Module Exports (`__all__`)

- `__all__ = ["verify_citations"]`

### Public Functions

1. `verify_citations(catalog: dict[str, object], text: str, *, min_citations: int = 0) -> dict[str, object]`
   - Validates `catalog`, `text`, and `min_citations`; strips fenced code blocks; extracts valid and malformed citation tokens; partitions unique citations into sorted `valid` and `missing`; and returns the deterministic verification summary dict.
   - Errors: `ValueError` on invalid catalog/envelope/fact schema, non-string `text`, or bool/non-int/negative `min_citations`.
   - Budget: `CC <= 3`, `nesting <= 1`, `lines <= 22`, zero I/O.

### Private Helper Functions

1. `_build_fact_index(catalog: object) -> dict[str, set[str]]`
   - Validates `catalog` is a `dict` with `schema_version == "3.0"` and `types` dict of non-empty string keys, building `{type_id: set_of_fact_ids}` via `_extract_type_fact_ids`.
   - Budget: `CC <= 6`, `nesting <= 2`, `lines <= 16`, zero I/O.

2. `_extract_type_fact_ids(type_id: str, envelope: object) -> set[str]`
   - Validates `envelope` is a `dict` with a `list` under `"facts"` where every item is a `dict` with a non-empty string `"fact_id"`, returning the `set[str]` of fact IDs.
   - Budget: `CC <= 6`, `nesting <= 2`, `lines <= 15`, zero I/O.

3. `_validate_text(text: object) -> str`
   - Validates `isinstance(text, str)`, raising `ValueError` otherwise; returns `text`.
   - Budget: `CC <= 2`, `nesting <= 1`, `lines <= 5`, zero I/O.

4. `_validate_min_citations(min_citations: object) -> int`
   - Rejects `bool`, non-`int`, or `< 0` with `ValueError`; returns `min_citations`.
   - Budget: `CC <= 4`, `nesting <= 1`, `lines <= 6`, zero I/O.

5. `_strip_fenced_code_blocks(text: str) -> str`
   - Replaces triple-backtick fenced code blocks (` ``` ... ``` ` and unclosed trailing ` ``` ... `) with `" "`.
   - Budget: `CC <= 1`, `nesting <= 0`, `lines <= 4`, zero I/O.

6. `_extract_citations(cleaned_text: str) -> list[tuple[str, str]]`
   - Extracts all `[type:fact_id]` pairs matching `_VALID_CITATION_RE` in order of appearance.
   - Budget: `CC <= 2`, `nesting <= 1`, `lines <= 5`, zero I/O.

7. `_extract_malformed(cleaned_text: str) -> list[str]`
   - Extracts sorted unique malformed bracketed colon tokens matching `_MALFORMED_CITATION_RE`.
   - Budget: `CC <= 2`, `nesting <= 1`, `lines <= 5`, zero I/O.

8. `_partition_citations(extracted: list[tuple[str, str]], fact_index: dict[str, set[str]]) -> tuple[list[str], list[dict[str, str]]]`
   - Deduplicates extracted pairs, classifies each via `_classify_citation`, and returns sorted `valid` list and citation-sorted `missing` list.
   - Budget: `CC <= 4`, `nesting <= 2`, `lines <= 15`, zero I/O.

9. `_classify_citation(type_id: str, fact_id: str, fact_index: dict[str, set[str]]) -> str | None`
   - Returns `"unknown_type"` if `type_id` is absent from `fact_index`, `"unknown_fact_id"` if `fact_id` is absent from `fact_index[type_id]`, or `None` when valid.
   - Budget: `CC <= 3`, `nesting <= 1`, `lines <= 8`, zero I/O.
