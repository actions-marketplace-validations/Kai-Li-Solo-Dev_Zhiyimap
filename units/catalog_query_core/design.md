# Unit Design: `catalog_query_core` (v3.0)

- **Unit**: `catalog_query_core` (Layer 2 — Two-Level Query Index: Wider Packs + Specific Drill-Up)
- **Language / Runtime**: Python 3.11+, stdlib only (`copy`, `difflib`, `json`, `typing`), zero I/O
- **Dependencies**: None
- **Complexity Ceiling**: `CC <= 6` and `nesting <= 2` per function (hard cap `<= 10`)
- **Signed Decisions Honored**:
  - `d_v3_per_type_envelope`: Reads each Type's `{type, status, provider, unchecked, pack, facts}` envelope without rewriting semantics.
  - `d_v3_packs_and_drill_up`: Implements wider-zone `list_packs`, specific drill-up `query_facts`, and pure reverse-edge `find_importers`.
  - `d_v3_bridge_fact_only`: Fact-only query outputs; zero cross-type conclusion synthesis, severity verdicts, or `rule` blocker findings.

## File Scope

- **Product file (sole permitted target)**: `zhiyimap/core/catalog_query_core.py`
- **No other files** in `zhiyimap/` may be created or modified by this unit.

## Non-Goals

- Does **not** perform any filesystem, subprocess, network, or stdout/stderr I/O.
- Does **not** mutate the input `catalog` or silently truncate/rewrite any Type's `pack` or `facts`.
- Does **not** synthesize cross-type conclusions, risk/severity scores, or conflict/gap opinions.
- Does **not** add CLI flags, argparse wiring, or third-party runtime dependencies.

## Design Notes

1. **Fail-Closed v3 Catalog Validation (`SPEC-CQC-01`, `SPEC-CQC-02`, `SPEC-CQC-04`)**:
   - `_validate_catalog` requires `catalog` to be a `dict`, `catalog.get("schema_version") == "3.0"`, and `catalog.get("types")` to be a `dict`.
   - In `list_packs`, when `"registered_types"` is present in `catalog`, `_resolve_pack_order` requires it to be a `list` or `tuple` of unique non-empty strings whose set equals `set(types_map.keys())`; any mismatch, duplicate, blank entry, or wrong type raises `ValueError`. When `"registered_types"` is absent, `sorted(types_map.keys())` is used.
   - All returned `pack`, `unchecked`, and `data` structures are deep-copied (`copy.deepcopy`) so callers cannot mutate the input `catalog`.
2. **Strict Parameter Validation (`SPEC-CQC-02`, `SPEC-CQC-04`)**:
   - `_validate_limit` rejects `bool` (`isinstance(limit, bool)`), non-`int`, or `<= 0` with `ValueError`.
   - `types` in `query_facts` must be a non-empty `list` or `tuple` of non-empty strings (rejects bare `str`, empty sequence, non-string, or whitespace-only entries with `ValueError`), deduplicated while preserving caller order.
   - `query` must be `None` or a non-empty, non-whitespace string; matching is case-insensitive substring search against `fact_id`, `source_ref`, and compact sorted JSON of `data` (`json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True).lower()`). The return payload echoes the caller's original `query` value (or `None`).
   - `target` in `find_importers` must be a non-empty, non-whitespace string.
3. **POSIX Segment `path_prefix` Matching & Empty-Path Fail-Closed (`SPEC-CQC-02`)**:
   - `_normalize_posix_path` converts `\` to `/`, strips leading `./` segments repeatedly, strips trailing `/`, and maps lone `"."` to `""`.
   - `_normalize_path_prefix` rejects non-`None` values that are not non-empty strings OR that normalize to `""` (such as `"./"`, `"/"`, `"."`, `"./."`, `"\\"`), failing closed with `ValueError`.
   - `_matches_path_prefix` matches a fact iff `norm_ref == norm_prefix` or `norm_ref.startswith(norm_prefix + "/")`, preventing prefix-bleed across sibling segments (e.g., `"src"` never matches `"src2/a.py"`).
   - The return payload's `"path_prefix"` field carries `norm_prefix` (or `None` when omitted).
4. **Clean Empty-Type Handling & Close-Match Typo Errors (`SPEC-CQC-03`)**:
   - Registered Types with `facts == []` return cleanly with `total_matched: 0, returned: 0, truncated: False, facts: []`.
   - Unknown Type keys raise `ValueError` via `_raise_unknown_type_error` prefixed with `f"unknown type key: {key!r}"`, appending up to 3 close matches from `difflib.get_close_matches(key, sorted(types_map.keys()), n=3, cutoff=0.5)` when non-empty, and always appending a hint referencing `'zhiyimap packs'`.
5. **Pure Reverse-Edge `find_importers` (`SPEC-CQC-04`)**:
   - If `"imports"` is absent from `catalog["types"]` or has `facts == []`, returns `{"target": target, "total_matched": 0, "returned": 0, "truncated": False, "importers": []}` cleanly.
   - `_fact_imports_target` checks `isinstance(data, dict)` first, then matches iff `data.get("target") == target` OR (`isinstance(data.get("imports"), (list, tuple))` and `target in data["imports"]`). Non-list/non-tuple `data.get("imports")` values (e.g., `str`, `int`, `dict`, `None`) are safely ignored rather than substring-matched or crashing.
   - Matched facts are sorted by `str(fact["fact_id"])` ascending before slicing to `limit`, with each item tagged `{"type": "imports", "fact_id": ..., "source_ref": ..., "data": ...}`.

## Function List Lock

### Module Exports (`__all__`)

- `__all__ = ["list_packs", "query_facts", "find_importers"]`

### Public Functions

1. `list_packs(catalog: dict[str, object]) -> dict[str, object]`
   - Validates the v3 catalog and `registered_types` consistency, builds a pack entry for every registered Type (including `fact_count == 0`) in deterministic order, and returns `{"schema_version": "3.0", "type_count": <int>, "packs": [...]}`.
   - Errors: `ValueError` on invalid catalog, inconsistent `registered_types`, or malformed Type envelope.
   - Budget: `CC <= 2`, `nesting <= 1`, `lines <= 12`, zero I/O.

2. `query_facts(catalog: dict[str, object], types: tuple[str, ...] | list[str], *, path_prefix: str | None = None, query: str | None = None, limit: int = 50) -> dict[str, object]`
   - Validates inputs, deduplicates `types` in caller order, drills up into each requested Type's `facts` applying POSIX segment `path_prefix` and case-insensitive `query` filters, sorts matched facts within each Type by `fact_id` ascending, slices to `limit`, and returns `{"types": [...], "path_prefix": ..., "query": ..., "total_matched": <int>, "returned": <int>, "truncated": <bool>, "facts": [...]}`.
   - Errors: `ValueError` on invalid catalog, invalid/empty/unknown `types` (with close matches + `'zhiyimap packs'` hint), invalid/empty-normalizing `path_prefix`, blank `query`, or bool/non-positive `limit`.
   - Budget: `CC <= 2`, `nesting <= 1`, `lines <= 24`, zero I/O.

3. `find_importers(catalog: dict[str, object], target: str, *, limit: int = 50) -> dict[str, object]`
   - Validates catalog, non-empty string `target`, and positive non-bool `limit`; performs pure reverse-edge lookup over `catalog["types"]["imports"]["facts"]` (returning clean empty payload when `"imports"` is absent or empty), sorts matched facts by `fact_id` ascending, slices to `limit`, and returns `{"target": <target>, "total_matched": <int>, "returned": <int>, "truncated": <bool>, "importers": [...]}`.
   - Errors: `ValueError` on invalid catalog, invalid/blank `target`, bool/non-positive `limit`, or malformed `"imports"` envelope.
   - Budget: `CC <= 5`, `nesting <= 1`, `lines <= 24`, zero I/O.

### Private Helper Functions

1. `_validate_catalog(catalog: object) -> dict[str, dict[str, object]]`
   - Validates `catalog` is a `dict`, `schema_version == "3.0"`, and `types` is a `dict`; returns `types`.
   - Budget: `CC <= 4`, `nesting <= 1`, `lines <= 10`, zero I/O.

2. `_validate_limit(limit: object) -> int`
   - Rejects `bool`, non-`int`, or `limit <= 0` with `ValueError`; returns `limit`.
   - Budget: `CC <= 4`, `nesting <= 1`, `lines <= 5`, zero I/O.

3. `_resolve_pack_order(catalog: dict[str, object], types_map: dict[str, object]) -> list[str]`
   - When `"registered_types"` is present, validates it is a `list`/`tuple` of unique non-empty strings matching `set(types_map.keys())` and returns it as `list[str]`; when absent, returns `sorted(types_map.keys())`.
   - Budget: `CC <= 4`, `nesting <= 1`, `lines <= 12`, zero I/O.

4. `_validate_unique_non_empty_strings(items: list[object] | tuple[object, ...], field_name: str) -> list[str]`
   - Validates every element is a non-empty, non-whitespace string with no duplicates; raises `ValueError` otherwise.
   - Budget: `CC <= 5`, `nesting <= 2`, `lines <= 12`, zero I/O.

5. `_build_pack_entry(type_id: str, envelope: object) -> dict[str, object]`
   - Validates `envelope` fields (`status`, `provider`, `unchecked`, `pack`, `facts`) and returns `{"type": type_id, "status": ..., "provider": ..., "unchecked": <deepcopy>, "pack": <deepcopy>, "fact_count": len(facts)}`.
   - Budget: `CC <= 5`, `nesting <= 1`, `lines <= 16`, zero I/O.

6. `_get_type_facts(type_id: str, envelope: object) -> list[dict[str, object]]`
   - Validates `envelope` is a `dict`, `envelope["facts"]` is a `list`, and every fact is a `dict` with string `fact_id`; returns `facts`.
   - Budget: `CC <= 6`, `nesting <= 2`, `lines <= 12`, zero I/O.

7. `_validate_requested_types(types: object, types_map: dict[str, object]) -> list[str]`
   - Validates `types` is a non-empty `list`/`tuple`, deduplicates preserving caller order via `_dedupe_non_empty_strings`, and verifies every key exists in `types_map` (calling `_raise_unknown_type_error` on unknown keys).
   - Budget: `CC <= 5`, `nesting <= 2`, `lines <= 10`, zero I/O.

8. `_dedupe_non_empty_strings(items: list[object] | tuple[object, ...]) -> list[str]`
   - Validates every element is a non-empty, non-whitespace string and returns unique values preserving caller order.
   - Budget: `CC <= 5`, `nesting <= 2`, `lines <= 12`, zero I/O.

9. `_raise_unknown_type_error(key: str, types_map: dict[str, object]) -> NoReturn`
   - Raises `ValueError` prefixed `"unknown type key: <key!r>"`, appending up to 3 close matches via `difflib.get_close_matches(key, sorted(types_map.keys()), n=3, cutoff=0.5)` when present, plus a `'zhiyimap packs'` hint.
   - Budget: `CC <= 2`, `nesting <= 1`, `lines <= 8`, zero I/O.

10. `_normalize_posix_path(raw: str) -> str`
    - Converts `\` to `/`, strips leading `./` segments repeatedly, strips trailing `/`, and maps `"."` to `""`.
    - Budget: `CC <= 3`, `nesting <= 1`, `lines <= 8`, zero I/O.

11. `_normalize_path_prefix(path_prefix: object) -> str | None`
    - Returns `None` if `path_prefix is None`; otherwise validates non-empty string, normalizes via `_normalize_posix_path`, and raises `ValueError` if the normalized result is `""`.
    - Budget: `CC <= 5`, `nesting <= 1`, `lines <= 10`, zero I/O.

12. `_validate_query(query: object) -> str | None`
    - Returns `None` if `query is None`; otherwise validates non-empty, non-whitespace string and returns `query.lower()`.
    - Budget: `CC <= 4`, `nesting <= 1`, `lines <= 6`, zero I/O.

13. `_collect_type_matches(type_id: str, envelope: object, norm_prefix: str | None, query_lower: str | None) -> list[dict[str, object]]`
    - Filters a single Type's `facts` by `norm_prefix` and `query_lower`, sorts matches by `fact_id` ascending, and returns tagged copies via `_tag_fact`.
    - Budget: `CC <= 5`, `nesting <= 1`, `lines <= 12`, zero I/O.

14. `_matches_path_prefix(source_ref: object, norm_prefix: str | None) -> bool`
    - Returns `True` if `norm_prefix is None`; otherwise normalizes `source_ref` and checks `norm_ref == norm_prefix or norm_ref.startswith(norm_prefix + "/")`.
    - Budget: `CC <= 4`, `nesting <= 1`, `lines <= 8`, zero I/O.

15. `_matches_query(fact: dict[str, object], query_lower: str | None) -> bool`
    - Returns `True` if `query_lower is None`; otherwise performs case-insensitive substring check across `fact_id`, `source_ref`, and compact sorted JSON of `data`.
    - Budget: `CC <= 4`, `nesting <= 1`, `lines <= 10`, zero I/O.

16. `_fact_imports_target(fact: dict[str, object], target: str) -> bool`
    - Safely checks `isinstance(data, dict)` and returns `True` iff `data.get("target") == target` or (`isinstance(data.get("imports"), (list, tuple))` and `target in data["imports"]`).
    - Budget: `CC <= 4`, `nesting <= 1`, `lines <= 8`, zero I/O.

17. `_tag_fact(type_id: str, fact: dict[str, object]) -> dict[str, object]`
    - Returns `{"type": type_id, "fact_id": fact["fact_id"], "source_ref": fact.get("source_ref", ""), "data": copy.deepcopy(fact.get("data", {}))}`.
    - Budget: `CC <= 1`, `nesting <= 0`, `lines <= 8`, zero I/O.
