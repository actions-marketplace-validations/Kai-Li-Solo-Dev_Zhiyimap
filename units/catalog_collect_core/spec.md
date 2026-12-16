# Unit Spec: `catalog_collect_core` (v3.0 — KP1)

- **Unit**: `catalog_collect_core` (Layer 2 — Downstream Collect & Envelope Validator)
- **Target Module**: `zhiyimap/core/catalog_collect_core.py`
- **Language**: Python 3.11+ (stdlib only, zero I/O)
- **Dependencies**: None
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Validate every Layer 1 Type's self-controlled `{type, status, provider, unchecked, pack, facts}` envelope and deterministic `pack` budget fail-closed, and assemble the canonical `schema_version: "3.0"` catalog untouched (verbatim pass-through, every registered Type always present, zero conclusion synthesis).

## Numbered Requirements
- **SPEC-CCC-01 (Fail-Closed Envelope Validation)**: `validate_type_envelope(envelope: object) -> dict[str, object]` MUST reject (raise `ValueError` naming the offending `type_id` when known) any envelope that is not a dict, lacks or has extra top-level keys outside `{"type", "status", "provider", "unchecked", "pack", "facts"}`, has non-string/blank `type` or `provider`, has `status` not in `{"ok", "partial", "unavailable"}`, has invalid `unchecked` entries (must be list of dicts with non-empty string `item` and `reason`), has non-dict `pack`, or has invalid `facts` entries (must be list of dicts with non-empty string `fact_id` containing no `:` character and unique within the Type's `facts`, string `source_ref`, and dict `data`).
- **SPEC-CCC-02 (Fail-Closed `pack` Budget Enforcement)**: `validate_pack_budget(type_id: str, pack: dict[str, object], *, max_list_items: int = 10, max_pack_bytes: int = 4096) -> None` MUST fail closed (`ValueError` naming `type_id`) if any list anywhere inside `pack` (checked recursively) exceeds `max_list_items` (default `10`) or if UTF-8 compact JSON serialization (`json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")`) exceeds `max_pack_bytes` (default `4096`) or is not JSON-serializable. Downstream MUST NEVER silently truncate or rewrite `pack`.
- **SPEC-CCC-03 (Untouched Pass-Through Catalog Assembly)**: `assemble_catalog(envelopes: list[dict[str, object]] | tuple[dict[str, object], ...], *, registered_types: tuple[str, ...] | list[str], repo_name: str, generated_at: str) -> dict[str, object]` MUST validate `registered_types` (non-empty list/tuple of unique non-empty strings), `repo_name` (non-empty string), and `generated_at` (non-empty string); validate every envelope via `validate_type_envelope` + `validate_pack_budget`; reject duplicate `type` IDs, unregistered `type` IDs, or missing registered `type` IDs (`ValueError`); normalize `catalog["registered_types"]` to `list[str]`; and store each validated envelope verbatim (deep-copied to prevent aliasing) under `catalog["types"][<type_id>]` in `registered_types` order.
- **SPEC-CCC-04 (Fact-Only Schema v3.0 & Bridge Contract)**: The assembled catalog MUST have exact top-level keys `{"schema_version", "repo_name", "generated_at", "registered_types", "types"}` with `schema_version == "3.0"`. Every registered Type key is ALWAYS present in `catalog["types"]` (even when `facts == []`). Zero `reconcile`, `rule` blocker findings, `decisions`, or central capability override fields may be emitted.

## Boundaries & Non-Goals
- Pure Python 3.11+ stdlib only; zero filesystem, subprocess, or network I/O.
- Does NOT mutate, summarize, truncate, or synthesize cross-type conclusions from any Type's `pack` or `facts`.
- Does NOT perform any `rule` blocker checks (Zhiyi Bridge consumes only `checked_scope`/`unchecked_scope` and objective facts).
