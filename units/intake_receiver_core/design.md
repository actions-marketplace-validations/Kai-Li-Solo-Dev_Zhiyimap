# Unit Design: `intake_receiver_core` (v3.0 — KP2a)

- **Unit**: `intake_receiver_core` (Layer 0.5 — Single Top-Level Data Receiver)
- **Target Module**: `zhiyimap/core/intake_receiver_core.py`
- **Spec Version**: `v3.0` (`SPEC-IR-01` through `SPEC-IR-04`)
- **Decision References**: `d_v3_single_data_receiver`, `d_v3_per_type_envelope`, `d_v3_pack_budget_fail_closed`, `d_v3_no_regex_guessing`
- **Language**: Python 3.11+ (stdlib only: `collections`, `hashlib`, `json`; zero filesystem/network/subprocess I/O)
- **Dependencies**: None
- **Complexity & Size Ceilings**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function

## File Scope
- `zhiyimap/core/intake_receiver_core.py` (only product file in scope)

## Non-Goals
- Does NOT perform any filesystem, subprocess, environment, or network I/O.
- Does NOT parse source code with regexes or hand-rolled grammars; consumes only structured JSON outputs from upstream providers.
- Does NOT synthesize cross-type conclusions, severity verdicts, or `rule` blocker findings.
- Does NOT omit 0-record registered Types from routed buckets or materialized envelopes.
- Does NOT depend on third-party packages or other `zhiyimap` modules (its output conforms directly to `catalog_collect_core.assemble_catalog`).

## Constants
- `DEFAULT_REGISTERED_TYPES: tuple[str, ...]` (11 base Types in topological DAG order):
  ```python
  (
      "files",
      "symbols",
      "imports",
      "complexity",
      "tests",
      "git_history",
      "git_status",
      "env_vars",
      "build_config",
      "ci_workflows",
      "specs",
  )
  ```
- `MAX_PACK_LIST_ITEMS: int = 10`
- `MAX_PACK_BYTES: int = 4096`

## Canonical Data Shapes

### Accepted Upstream Intake Shapes (`SPEC-IR-01`)
1. **Bucketed multi-type bundle** (`dict` with `"provider"` and `"sources"`, without `"records"`):
   ```python
   {
       "provider": str,                        # non-empty, non-whitespace-only
       "sources": {type_id: [record, ...]},    # every type_id must be in registered_types
       "unchecked": [                          # optional, default []
           {"type": type_id, "item": str, "reason": str},
       ],
   }
   ```
2. **Flat tagged record stream** (`dict` with `"provider"` and `"records"`, without `"sources"`):
   ```python
   {
       "provider": str,                        # non-empty, non-whitespace-only
       "records": [
           {"type": type_id, "source_ref": str, "data": dict},  # optional "fact_id": str
       ],
       "unchecked": [                          # optional, default []
           {"type": type_id, "item": str, "reason": str},
       ],
   }
   ```
3. **Direct upstream toolchain JSON arrays** (non-empty `list` of `dict`s):
   - **`compile_commands.json` array**: entries contain non-empty `str` `"directory"`, non-empty `str` `"file"`, and either non-empty `str` `"command"` or non-empty `list` `"arguments"`. Routed to `"build_config"` with `provider = "compile_commands.json"`, `source_ref = entry["file"]`, `data = dict(entry)`.
   - **Universal `ctags --output-format=json` tag array**: entries contain `"_type": "tag"`, non-empty `str` `"name"`, non-empty `str` `"path"`, and non-empty `str` `"kind"`. Routed to `"symbols"` with `provider = "ctags.json"`, `source_ref = entry["path"]`, `data = dict(entry)`.
- Empty lists `[]`, non-`dict`/non-`list` values, ambiguous dicts containing both or neither of `"sources"`/`"records"`, unknown `type_id`s, or malformed entries fail closed with `ValueError`.

### Routed Type Bucket (`SPEC-IR-02`)
```python
{
    "type": str,          # registered type_id
    "provider": str,      # non-empty upstream provider name
    "records": [          # normalized records (empty list when 0 records received)
        {"source_ref": str, "data": dict},  # optional "fact_id": str if supplied
    ],
    "unchecked": [        # normalized unchecked disclosures
        {"item": str, "reason": str},
    ],
}
```

### Materialized v3.0 Type Envelope (`SPEC-IR-03`, `SPEC-IR-04`)
```python
{
    "type": str,          # non-empty registered type_id
    "status": str,        # "unavailable" (empty facts & non-empty unchecked),
                          # "partial" (non-empty facts & non-empty unchecked),
                          # "ok" (empty unchecked)
    "provider": str,      # non-empty provider
    "unchecked": [{"item": str, "reason": str}],
    "pack": {
        "total_facts": int,
        "unchecked_count": int,
        "top_sources": [{"source_ref": str, "count": int}],       # K <= 10, sorted (-count, source_ref)
        "sample_items": [{"fact_id": str, "source_ref": str}],    # K <= 10
    },
    "facts": [
        {"fact_id": str, "source_ref": str, "data": dict},        # unique colon-free fact_id
    ],
}
```
- Compact UTF-8 JSON of `pack` (`ensure_ascii=False, separators=(",", ":"), sort_keys=True`) is guaranteed `<= 4096` bytes via deterministic backoff (`sample_items` popped first, then `top_sources`).

## Function List Lock

Every function below is locked in `units/intake_receiver_core/function_lock.json` with matching `name`, `visibility`, `cc`, `nesting`, and `lines` ceilings (all strictly within `CC <= 6`, `nesting <= 2`, `lines <= 25`, accounting for `and`/`or` boolean-operator CC counting).

### Public Functions

1. **`route_intake(raw_payload: object, registered_types: tuple[str, ...] | list[str] = DEFAULT_REGISTERED_TYPES) -> dict[str, dict[str, object]]`**
   - **Lock**: `visibility = "public"`, `cc <= 4`, `nesting <= 1`, `lines <= 14`, zero I/O, stdlib only.
   - **Spec**: `SPEC-IR-01`, `SPEC-IR-02`.
   - **Behavior**:
     - Normalizes and validates `registered_types` via `_normalize_registered_types`.
     - Dispatches `dict` payloads to `_route_dict_payload` and `list` payloads to `_route_list_payload`.
     - Fails closed with `ValueError` on any other top-level type.
     - Returns a `dict` keyed by every `type_id` in `registered_types` in exact deterministic order.

2. **`materialize_type_envelope(bucket: dict[str, object]) -> dict[str, object]`**
   - **Lock**: `visibility = "public"`, `cc <= 3`, `nesting <= 1`, `lines <= 18`, zero I/O, stdlib only.
   - **Spec**: `SPEC-IR-03`.
   - **Behavior**:
     - Validates bucket structure via `_validate_bucket`.
     - Normalizes `unchecked` via `_normalize_bucket_unchecked`.
     - Materializes and deduplicates `facts` with colon-free `sha1[:12]` (or valid supplied) `fact_id`s via `_materialize_facts`.
     - Computes `status` (`"ok"`, `"partial"`, `"unavailable"`) via `_determine_status`.
     - Builds byte-bounded `pack` (`K <= 10`, `<= 4096` UTF-8 bytes) via `_build_bounded_pack`.
     - Returns the strict 6-key v3.0 envelope dict compatible with `catalog_collect_core.validate_type_envelope` and `validate_pack_budget`.

3. **`receive_and_route(raw_payload: object, registered_types: tuple[str, ...] | list[str] = DEFAULT_REGISTERED_TYPES) -> list[dict[str, object]]`**
   - **Lock**: `visibility = "public"`, `cc <= 3`, `nesting <= 1`, `lines <= 10`, zero I/O, stdlib only.
   - **Spec**: `SPEC-IR-04`.
   - **Behavior**:
     - Calls `route_intake(raw_payload, registered_types=registered_types)`.
     - Materializes every bucket in `registered_types` order via `materialize_type_envelope`.
     - Returns `list[dict]` directly consumable by `catalog_collect_core.assemble_catalog`.

### Private Helper Functions

4. **`_require_non_empty_str(value: object, field_name: str) -> str`**
   - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 1`, `lines <= 8`.
   - **Behavior**: Returns `value` if `isinstance(value, str) and bool(value.strip())`; otherwise raises `ValueError` naming `field_name`.

5. **`_normalize_registered_types(registered_types: object) -> list[str]`**
   - **Lock**: `visibility = "helper"`, `cc <= 5`, `nesting <= 2`, `lines <= 16`.
   - **Behavior**: Rejects non-`(list, tuple)` or empty `registered_types`; validates every item via `_require_non_empty_str`; rejects duplicates; returns normalized `list[str]` in original order.

6. **`_validate_target_type(value: object, reg_set: frozenset[str], label: str) -> str`**
   - **Lock**: `visibility = "helper"`, `cc <= 3`, `nesting <= 1`, `lines <= 8`.
   - **Behavior**: Validates `isinstance(value, str)` and `value in reg_set`; raises `ValueError` naming `label` and `value` otherwise.

7. **`_init_buckets(registered_types: list[str], provider: str) -> dict[str, dict[str, object]]`**
   - **Lock**: `visibility = "helper"`, `cc <= 3`, `nesting <= 1`, `lines <= 10`.
   - **Behavior**: Initializes one empty bucket `{"type": t, "provider": provider, "records": [], "unchecked": []}` for every `t` in `registered_types` in exact order.

8. **`_route_dict_payload(payload: dict[str, object], reg_list: list[str], reg_set: frozenset[str]) -> dict[str, dict[str, object]]`**
   - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 1`, `lines <= 18`.
   - **Behavior**: Validates `"provider"` via `_require_non_empty_str`; requires exactly one of `"sources"` or `"records"` (XOR fail-closed); initializes buckets; populates via `_populate_from_sources` or `_populate_from_records`; attaches optional `"unchecked"` via `_attach_unchecked`.

9. **`_normalize_record(record: object, label: str) -> dict[str, object]`**
   - **Lock**: `visibility = "helper"`, `cc <= 5`, `nesting <= 1`, `lines <= 16`.
   - **Behavior**: Validates `record` is a `dict`, `source_ref` (default `""`) is `str`, and `data` is `dict`. Returns `{"source_ref": source_ref, "data": dict(data)}` plus `"fact_id"` if present in `record`.

10. **`_populate_from_sources(sources: object, buckets: dict[str, dict[str, object]], reg_set: frozenset[str]) -> None`**
    - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 2`, `lines <= 12`.
    - **Behavior**: Validates `sources` is a `dict`; for each `(type_id, items)`, validates `type_id` via `_validate_target_type` and delegates record normalization to `_append_bucket_records`.

11. **`_append_bucket_records(type_id: str, items: object, target: list[dict[str, object]]) -> None`**
    - **Lock**: `visibility = "helper"`, `cc <= 3`, `nesting <= 1`, `lines <= 10`.
    - **Behavior**: Validates `items` is a `list` and appends `_normalize_record(item, ...)` for each item into `target`.

12. **`_populate_from_records(records: object, buckets: dict[str, dict[str, object]], reg_set: frozenset[str]) -> None`**
    - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 2`, `lines <= 12`.
    - **Behavior**: Validates `records` is a `list`; for each `dict` entry, validates `entry.get("type")` via `_validate_target_type` and appends `_normalize_record(entry, ...)` to `buckets[type_id]["records"]`.

13. **`_attach_unchecked(unchecked: object, buckets: dict[str, dict[str, object]], reg_set: frozenset[str]) -> None`**
    - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 2`, `lines <= 14`.
    - **Behavior**: Validates `unchecked` is a `list`; for each `dict` entry, validates `type`, `item`, and `reason`, then appends `{"item": item, "reason": reason}` to `buckets[type_id]["unchecked"]`.

14. **`_route_list_payload(payload: list[object], reg_list: list[str], reg_set: frozenset[str]) -> dict[str, dict[str, object]]`**
    - **Lock**: `visibility = "helper"`, `cc <= 6`, `nesting <= 1`, `lines <= 14`.
    - **Behavior**: Rejects empty lists or non-dict first elements with `ValueError`. Routes `_type == "tag"` arrays to `_route_ctags` and `directory`+`file` arrays to `_route_compile_commands`; raises `ValueError` for any other list shape.

15. **`_route_compile_commands(entries: list[object], reg_list: list[str], reg_set: frozenset[str]) -> dict[str, dict[str, object]]`**
    - **Lock**: `visibility = "helper"`, `cc <= 3`, `nesting <= 1`, `lines <= 12`.
    - **Behavior**: Verifies `"build_config"` is registered via `_validate_target_type`, initializes buckets with `provider = "compile_commands.json"`, and appends `_normalize_compile_entry(entry, index)` for every entry into `buckets["build_config"]["records"]`.

16. **`_normalize_compile_entry(entry: object, index: int) -> dict[str, object]`**
    - **Lock**: `visibility = "helper"`, `cc <= 6`, `nesting <= 1`, `lines <= 16`.
    - **Behavior**: Validates `entry` is a `dict` with non-empty `str` `"directory"`, non-empty `str` `"file"`, and either non-empty `str` `"command"` or non-empty `list` `"arguments"`. Returns `{"source_ref": file_path, "data": dict(entry)}`.

17. **`_route_ctags(entries: list[object], reg_list: list[str], reg_set: frozenset[str]) -> dict[str, dict[str, object]]`**
    - **Lock**: `visibility = "helper"`, `cc <= 3`, `nesting <= 1`, `lines <= 12`.
    - **Behavior**: Verifies `"symbols"` is registered via `_validate_target_type`, initializes buckets with `provider = "ctags.json"`, and appends `_normalize_ctags_entry(entry, index)` for every entry into `buckets["symbols"]["records"]`.

18. **`_normalize_ctags_entry(entry: object, index: int) -> dict[str, object]`**
    - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 1`, `lines <= 12`.
    - **Behavior**: Validates `entry` is a `dict` with `entry.get("_type") == "tag"` and non-empty `str` `"name"`, `"path"`, `"kind"`. Returns `{"source_ref": path, "data": dict(entry)}`.

19. **`_validate_bucket(bucket: object) -> tuple[str, str, list[object], list[object]]`**
    - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 1`, `lines <= 14`.
    - **Behavior**: Validates `bucket` is a `dict` with non-empty `str` `"type"`, non-empty `str` `"provider"`, `list` `"records"`, and `list` `"unchecked"`; returns `(type_id, provider, records, unchecked)`.

20. **`_normalize_bucket_unchecked(type_id: str, raw_unchecked: list[object]) -> list[dict[str, str]]`**
    - **Lock**: `visibility = "helper"`, `cc <= 3`, `nesting <= 2`, `lines <= 14`.
    - **Behavior**: Validates each entry is a `dict` with non-empty `str` `"item"` and `"reason"`, returning clean `{"item": item, "reason": reason}` dicts.

21. **`_compute_fact_id(type_id: str, source_ref: str, data: dict[str, object], supplied: object) -> str`**
    - **Lock**: `visibility = "helper"`, `cc <= 5`, `nesting <= 1`, `lines <= 14`.
    - **Behavior**: Preserves `supplied` verbatim when it is a non-empty, non-whitespace `str` containing no `":"`. Otherwise serializes `data` with compact sorted UTF-8 JSON (wrapping `(TypeError, ValueError)` as `ValueError`) and returns `hashlib.sha1(f"{type_id}\0{source_ref}\0{canonical}".encode("utf-8")).hexdigest()[:12]`.

22. **`_materialize_facts(type_id: str, records: list[object]) -> list[dict[str, object]]`**
    - **Lock**: `visibility = "helper"`, `cc <= 4`, `nesting <= 2`, `lines <= 16`.
    - **Behavior**: Normalizes each record via `_normalize_record`, computes `fact_id` via `_compute_fact_id`, deduplicates deterministically (first-seen `fact_id` wins), and returns canonical `{"fact_id", "source_ref", "data"}` dicts.

23. **`_determine_status(facts: list[dict[str, object]], unchecked: list[dict[str, str]]) -> str`**
    - **Lock**: `visibility = "helper"`, `cc <= 3`, `nesting <= 1`, `lines <= 8`.
    - **Behavior**: Returns `"ok"` when `unchecked` is empty, `"unavailable"` when `facts` is empty and `unchecked` is non-empty, and `"partial"` when both are non-empty.

24. **`_pack_byte_size(pack: dict[str, object]) -> int`**
    - **Lock**: `visibility = "helper"`, `cc <= 1`, `nesting <= 1`, `lines <= 6`.
    - **Behavior**: Returns compact UTF-8 byte length of `json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")`.

25. **`_build_bounded_pack(facts: list[dict[str, object]], unchecked: list[dict[str, str]]) -> dict[str, object]`**
    - **Lock**: `visibility = "helper"`, `cc <= 6`, `nesting <= 1`, `lines <= 20`.
    - **Behavior**: Computes exact `total_facts` and `unchecked_count`, builds `top_sources` (`Counter` over non-empty `source_ref` sorted by `(-count, source_ref)` capped at `MAX_PACK_LIST_ITEMS`) and `sample_items` (first `MAX_PACK_LIST_ITEMS` facts as `{fact_id, source_ref}`), then enforces `MAX_PACK_BYTES` via `_shrink_pack_to_budget`.

26. **`_shrink_pack_to_budget(pack: dict[str, object]) -> None`**
    - **Lock**: `visibility = "helper"`, `cc <= 5`, `nesting <= 1`, `lines <= 10`.
    - **Behavior**: While `_pack_byte_size(pack) > MAX_PACK_BYTES`, pops from `pack["sample_items"]` first, then pops from `pack["top_sources"]` until compact UTF-8 JSON is `<= MAX_PACK_BYTES`.

## Spec Traceability Matrix

| Spec ID | Functions | Key Verification Points |
|---|---|---|
| `SPEC-IR-01` | `route_intake`, `_route_dict_payload`, `_route_list_payload`, `_populate_from_sources`, `_append_bucket_records`, `_populate_from_records`, `_attach_unchecked`, `_route_compile_commands`, `_normalize_compile_entry`, `_route_ctags`, `_normalize_ctags_entry`, `_normalize_record`, `_validate_target_type`, `_require_non_empty_str` | Accepts bucketed multi-type bundles, flat tagged record streams, `compile_commands.json` arrays (`build_config`), and `ctags --output-format=json` arrays (`symbols`); fails closed with `ValueError` on invalid shapes, empty lists, missing/blank fields, or unknown `type_id`s. |
| `SPEC-IR-02` | `route_intake`, `_normalize_registered_types`, `_init_buckets` | Returns a dict covering every `type_id` in `registered_types` in exact deterministic order; 0-record Types still exist with `records: []` and valid `provider`. |
| `SPEC-IR-03` | `materialize_type_envelope`, `_validate_bucket`, `_normalize_bucket_unchecked`, `_compute_fact_id`, `_materialize_facts`, `_determine_status`, `_pack_byte_size`, `_build_bounded_pack`, `_shrink_pack_to_budget` | Emits strict 6-key v3.0 envelope with colon-free deterministic `sha1[:12]` (or valid supplied) `fact_id`s, deterministic duplicate `fact_id` dedup, exact `ok`/`partial`/`unavailable` status, `K <= 10` pack lists, and deterministic UTF-8 byte backoff `<= 4096` bytes. |
| `SPEC-IR-04` | `receive_and_route`, `route_intake`, `materialize_type_envelope` | Chains `route_intake` → `materialize_type_envelope` in `registered_types` order and returns `list[dict]` accepted verbatim by `catalog_collect_core.assemble_catalog`. |
