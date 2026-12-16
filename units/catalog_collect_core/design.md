# Unit Design: `catalog_collect_core` (v3.0 — KP2a)

- **Unit**: `catalog_collect_core` (Layer 2 — Downstream Collect & Envelope Validator)
- **Target Module**: `zhiyimap/core/catalog_collect_core.py`
- **Spec Version**: `v3.0` (`SPEC-CCC-01` through `SPEC-CCC-04`)
- **Decision References**: `d_v3_per_type_envelope`, `d_v3_bridge_fact_only`, `d_v3_pack_budget_fail_closed`
- **Language**: Python 3.11+ (stdlib only: `copy`, `json`; zero I/O)
- **Dependencies**: None
- **Complexity & Size Ceilings**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function

## File Scope
- `zhiyimap/core/catalog_collect_core.py` (only product file in scope)

## Non-Goals
- Does NOT perform any filesystem, subprocess, environment, or network I/O.
- Does NOT mutate, summarize, silently truncate, or rewrite any Type's `pack` or `facts`.
- Does NOT synthesize cross-type conclusions (`reconcile`), `rule` blocker findings, `decisions`, or central capability override fields.
- Does NOT omit 0-fact registered Types from `catalog["types"]`.
- Does NOT depend on third-party packages or other `zhiyimap` modules.

## Constants
- `SCHEMA_VERSION: str = "3.0"`
- `DEFAULT_MAX_LIST_ITEMS: int = 10`
- `DEFAULT_MAX_PACK_BYTES: int = 4096`
- `_ENVELOPE_KEYS: frozenset[str] = frozenset({"type", "status", "provider", "unchecked", "pack", "facts"})`
- `_VALID_STATUSES: frozenset[str] = frozenset({"ok", "partial", "unavailable"})`
- `_UNCHECKED_KEYS: frozenset[str] = frozenset({"item", "reason"})`
- `_FACT_KEYS: frozenset[str] = frozenset({"fact_id", "source_ref", "data"})`

## Canonical Data Shapes

### Type Envelope (`SPEC-CCC-01`, `SPEC-CCC-02`)
```python
{
    "type": str,          # non-empty, non-whitespace-only
    "status": str,        # one of {"ok", "partial", "unavailable"}
    "provider": str,      # non-empty, non-whitespace-only
    "unchecked": [        # list of exact-key dicts
        {"item": str, "reason": str},
    ],
    "pack": dict,         # JSON-serializable dict; every recursive list/tuple <= max_list_items;
                          # compact UTF-8 JSON <= max_pack_bytes
    "facts": [            # list of exact-key dicts
        {
            "fact_id": str,     # non-empty, contains no ":", unique within this Type's facts
            "source_ref": str,  # str (may be empty)
            "data": dict,       # dict
        },
    ],
}
```

### Canonical Assembled Catalog (`SPEC-CCC-03`, `SPEC-CCC-04`)
```python
{
    "schema_version": "3.0",
    "repo_name": str,
    "generated_at": str,
    "registered_types": list[str],               # normalized list[str] preserving input order
    "types": dict[str, dict[str, object]],       # deep-copied validated envelopes in registered_types order
}
```
- Exact top-level keys: `{"schema_version", "repo_name", "generated_at", "registered_types", "types"}`.
- Every registered Type is ALWAYS present in `catalog["types"]`, including 0-fact Types (`"facts": []`).
- Zero `reconcile`, `rule`, `decisions`, or central capability override keys.

## Function List Lock

Every function below is locked in `units/catalog_collect_core/function_lock.json` with matching `name`, `visibility`, `cc`, `nesting`, and `lines` ceilings (all strictly within `CC <= 6`, `nesting <= 2`, `lines <= 25`).

### Public Functions

1. **`validate_type_envelope(envelope: object) -> dict[str, object]`**
   - **Lock**: `visibility = "public"`, `cc <= 6`, `nesting <= 2`, `lines <= 24`, zero I/O, stdlib only.
   - **Spec**: `SPEC-CCC-01`.
   - **Behavior**:
     - Rejects non-`dict` `envelope` with `ValueError`.
     - Extracts `type_id` via `_extract_type_label(envelope)` so all subsequent `ValueError` messages name the offending `type_id` when known.
     - Rejects missing or extra top-level keys outside `_ENVELOPE_KEYS`.
     - Validates `envelope["type"]` and `envelope["provider"]` as non-empty strings via `_require_non_empty_str`.
     - Validates `envelope["status"]` is a `str` in `_VALID_STATUSES`.
     - Validates `envelope["pack"]` is a `dict`.
     - Validates `envelope["unchecked"]` via `_validate_unchecked_list`.
     - Validates `envelope["facts"]` via `_validate_facts_list`.
     - Returns the validated `envelope` dict untouched.
   - **Errors**: Raises `ValueError` (naming offending `type_id` when known) on any schema, type, key, status, unchecked, or fact violation.

2. **`validate_pack_budget(type_id: str, pack: dict[str, object], *, max_list_items: int = 10, max_pack_bytes: int = 4096) -> None`**
   - **Lock**: `visibility = "public"`, `cc <= 3`, `nesting <= 1`, `lines <= 16`, zero I/O, stdlib only.
   - **Spec**: `SPEC-CCC-02`.
   - **Behavior**:
     - Validates `type_id` is a non-empty string via `_require_non_empty_str`.
     - Rejects non-`dict` `pack` with `ValueError` naming `type_id`.
     - Validates `max_list_items` and `max_pack_bytes` as positive non-`bool` integers via `_require_positive_int`.
     - Validates compact UTF-8 JSON serializability and byte budget via `_validate_pack_bytes` (run before recursive traversal so circular references and non-serializable values fail closed deterministically).
     - Recursively validates every nested `list` / `tuple` inside `pack` has `len <= max_list_items` via `_check_pack_lists`.
     - Never mutates or silently truncates `pack`; returns `None` on success.
   - **Errors**: Raises `ValueError` naming `type_id` on invalid budget limits, non-dict `pack`, non-JSON-serializable `pack`, byte budget overflow (`> max_pack_bytes`), or recursive list overflow (`> max_list_items`).

3. **`assemble_catalog(envelopes: list[dict[str, object]] | tuple[dict[str, object], ...], *, registered_types: tuple[str, ...] | list[str], repo_name: str, generated_at: str) -> dict[str, object]`**
   - **Lock**: `visibility = "public"`, `cc <= 5`, `nesting <= 2`, `lines <= 22`, zero I/O, stdlib only.
   - **Spec**: `SPEC-CCC-03`, `SPEC-CCC-04`.
   - **Behavior**:
     - Validates `repo_name` and `generated_at` as non-empty strings via `_require_non_empty_str`.
     - Validates and normalizes `registered_types` to `list[str]` via `_validate_registered_types`.
     - Validates, budget-checks, deduplicates, membership-checks, and deep-copies all envelopes via `_index_envelopes`.
     - Verifies every registered Type is present; if any are missing, raises `ValueError` naming all missing `type_id`s.
     - Inserts deep-copied envelopes into `catalog["types"]` in exact `registered_types` order.
     - Returns canonical 5-key catalog dict with `schema_version = "3.0"`.
   - **Errors**: Raises `ValueError` on invalid metadata, invalid/empty/duplicate `registered_types`, invalid `envelopes` container, any envelope/budget error, duplicate `type`, unregistered `type`, or missing registered `type`.

### Private Helper Functions

4. **`_extract_type_label(envelope: dict[str, object]) -> str`**
   - **Lock**: `visibility = "helper"`, `cc <= 3`, `nesting <= 1`, `lines <= 8`.
   - **Behavior**: Returns `raw` if `envelope.get("type")` is a non-empty, non-whitespace `str`; otherwise returns `"<unknown>"`.

5. **`_require_non_empty_str(value: object, field_name: str, type_id: str | None = None) -> str`**
   - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 1`, `lines <= 10`.
   - **Behavior**: Returns `value` if `isinstance(value, str) and bool(value.strip())`; otherwise raises `ValueError` prefixed with `Type '{type_id}': ` when `type_id` is provided.

6. **`_require_positive_int(value: object, field_name: str, type_id: str) -> int`**
   - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 1`, `lines <= 8`.
   - **Behavior**: Rejects `bool`, non-`int`, or `value <= 0` with `ValueError` naming `type_id`; otherwise returns `value`.

7. **`_validate_unchecked_list(type_id: str, unchecked: object) -> None`**
   - **Lock**: `visibility = "helper"`, `cc <= 3`, `nesting <= 1`, `lines <= 10`.
   - **Behavior**: Rejects non-`list` `unchecked` with `ValueError` naming `type_id`, then validates each entry via `_validate_unchecked_entry`.

8. **`_validate_unchecked_entry(type_id: str, entry: object, index: int) -> None`**
   - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 1`, `lines <= 12`.
   - **Behavior**: Rejects non-`dict` entry or keys != `_UNCHECKED_KEYS`, then validates `entry["item"]` and `entry["reason"]` as non-empty strings via `_require_non_empty_str` naming `type_id`.

9. **`_validate_facts_list(type_id: str, facts: object) -> None`**
   - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 2`, `lines <= 14`.
   - **Behavior**: Rejects non-`list` `facts` with `ValueError` naming `type_id`. Iterates entries, delegates per-entry validation to `_validate_fact_entry`, and tracks `seen_ids` to reject duplicate `fact_id` values with `ValueError` naming `type_id` and the duplicate `fact_id`.

10. **`_validate_fact_entry(type_id: str, fact: object, index: int) -> str`**
    - **Lock**: `visibility = "helper"`, `cc <= 6`, `nesting <= 1`, `lines <= 18`.
    - **Behavior**: Rejects non-`dict` fact or keys != `_FACT_KEYS`; validates `fact["fact_id"]` is a non-empty string with no `:` character; validates `fact["source_ref"]` is `str` and `fact["data"]` is `dict`; returns `fact_id`. All errors raise `ValueError` naming `type_id`.

11. **`_validate_pack_bytes(type_id: str, pack: dict[str, object], max_pack_bytes: int) -> None`**
    - **Lock**: `visibility = "helper"`, `cc <= 3`, `nesting <= 1`, `lines <= 14`.
    - **Behavior**: Serializes `pack` via `json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")`. Wraps `(TypeError, ValueError)` from `json.dumps` as `ValueError` naming `type_id`. Fails closed with `ValueError` naming `type_id` if `len(encoded) > max_pack_bytes`.

12. **`_check_pack_lists(type_id: str, node: object, max_list_items: int, path: str) -> None`**
    - **Lock**: `visibility = "helper"`, `cc <= 6`, `nesting <= 2`, `lines <= 16`.
    - **Behavior**: Recursively walks `dict` values and `list`/`tuple` elements. Whenever a `list` or `tuple` has `len(node) > max_list_items`, raises `ValueError` naming `type_id`, `path`, actual length, and `max_list_items`.

13. **`_validate_registered_types(registered_types: object) -> list[str]`**
    - **Lock**: `visibility = "helper"`, `cc <= 5`, `nesting <= 2`, `lines <= 16`.
    - **Behavior**: Rejects non-`(list, tuple)` or empty `registered_types`; validates every item via `_require_non_empty_str`; rejects duplicates; returns normalized `list[str]` in original order.

14. **`_index_envelopes(envelopes: object, registered_set: frozenset[str]) -> dict[str, dict[str, object]]`**
    - **Lock**: `visibility = "helper"`, `cc <= 5`, `nesting <= 2`, `lines <= 18`.
    - **Behavior**: Rejects non-`(list, tuple)` `envelopes`. For each envelope, runs `validate_type_envelope` and `validate_pack_budget`, rejects unregistered or duplicate `type_id`s with `ValueError`, and stores `copy.deepcopy(validated)` keyed by `type_id`.

## Spec Traceability Matrix

| Spec ID | Functions | Key Verification Points |
|---|---|---|
| `SPEC-CCC-01` | `validate_type_envelope`, `_extract_type_label`, `_require_non_empty_str`, `_validate_unchecked_list`, `_validate_unchecked_entry`, `_validate_facts_list`, `_validate_fact_entry` | Exact 6 keys, valid status enum, non-empty `type`/`provider`, valid `unchecked` items, dict `pack`, valid `facts` with unique colon-free `fact_id`, `str` `source_ref`, `dict` `data`; `ValueError` names offending `type_id` when known. |
| `SPEC-CCC-02` | `validate_pack_budget`, `_require_positive_int`, `_validate_pack_bytes`, `_check_pack_lists` | Rejects non-positive/`bool` limits, non-dict `pack`, non-JSON-serializable `pack`, compact UTF-8 JSON `> max_pack_bytes`, and any recursive list `> max_list_items`; never silently truncates. |
| `SPEC-CCC-03` | `assemble_catalog`, `_validate_registered_types`, `_index_envelopes` | Validates `registered_types`/`repo_name`/`generated_at`, rejects duplicate/unregistered/missing types, normalizes `registered_types` to `list[str]`, deep-copies envelopes verbatim in `registered_types` order (aliasing-safe). |
| `SPEC-CCC-04` | `assemble_catalog` | Exact 5 top-level keys with `schema_version == "3.0"`, 0-fact registered Types preserved in `catalog["types"]`, zero `reconcile`/blocker/`decisions`/capability-override fields. |
