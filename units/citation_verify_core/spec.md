# Unit Spec: `citation_verify_core` (v3.0 — KP1)

- **Unit**: `citation_verify_core` (Layer 2 — Format-Agnostic Anti-Hallucination Citation Verifier)
- **Target Module**: `zhiyimap/core/citation_verify_core.py`
- **Language**: Python 3.11+ (stdlib only, zero I/O)
- **Dependencies**: None
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Verify that every `[type:fact_id]` citation appearing in any AI-authored text or report exists in a `schema_version: "3.0"` catalog, without imposing any report format, section template, or conflict-coverage opinion.

## Numbered Requirements
- **SPEC-CVC-01 (Catalog & Text Validation)**: `verify_citations(catalog: dict[str, object], text: str, *, min_citations: int = 0) -> dict[str, object]` MUST validate the v3 catalog structure (`schema_version == "3.0"`, `types` dict of envelopes with `facts` lists), require `isinstance(text, str)`, and require `min_citations` to be a non-negative non-bool `int` (`ValueError` otherwise).
- **SPEC-CVC-02 (Format-Agnostic Citation Extraction)**: Extract all bracketed citation tokens matching `\[([a-z][a-z0-9_]*):([A-Za-z0-9._-]+)\]` from `text` in order of appearance, while ignoring fenced code blocks (` ``` ... ``` `) so code literals are not misparsed as citations. Also detect malformed bracketed tokens of the form `[<type>:]` or `[:<id>]` or `[<type>:<id>:<extra>]` (outside fenced code blocks) and report them in `malformed`.
- **SPEC-CVC-03 (Exact Existence Verification)**: For each extracted `(type_id, fact_id)` pair, check whether `type_id` exists in `catalog["types"]` and `fact_id` exists in that Type's `facts` list. Partition unique cited tokens into sorted `valid` (`"type:fact_id"`) and `missing` (`{"citation": "type:fact_id", "reason": "unknown_type" | "unknown_fact_id"}`). Never impose report templates, headings, or conflict-coverage rules.
- **SPEC-CVC-04 (Deterministic Pass/Fail Result)**: Return `{"ok": <bool>, "total_citations": <int>, "unique_valid": <int>, "valid": [...], "missing": [...], "malformed": [...], "min_citations": <int>}` where `ok` is `True` iff `len(missing) == 0`, `len(malformed) == 0`, and `total_citations >= min_citations`.

## Boundaries & Non-Goals
- Pure Python 3.11+ stdlib only; zero filesystem, subprocess, or network I/O.
- Does NOT enforce any report structure, required headings, or semantic coverage rules.
- Does NOT mutate the input `catalog`.
