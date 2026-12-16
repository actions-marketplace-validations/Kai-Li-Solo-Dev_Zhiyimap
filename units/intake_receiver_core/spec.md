# Unit Spec: `intake_receiver_core`

- **Unit ID**: `intake_receiver_core`
- **Target Module**: `zhiyimap/core/intake_receiver_core.py`
- **Layer**: Layer 0.5 — Single Top-Level Data Receiver (Pure Python 3.11+ stdlib only, zero filesystem/network/subprocess I/O, `CC <= 6`, `nesting <= 2`, `lines <= 25` per function)
- **Purpose**: Single top-level Data Receiver ("Acceptation Layer") sitting above all registered Types. Its ONLY job is **Data In → Separate into registered Type buckets → Materialize language-agnostic Type envelopes** ready for `catalog_collect_core.assemble_catalog`.

## Requirements

- **SPEC-IR-01 (Universal Raw Data Intake)**:
  `route_intake(raw_payload, registered_types=DEFAULT_REGISTERED_TYPES)` accepts any of 3 deterministic JSON shapes without regex guessing:
  1. **Bucketed multi-type bundle**: `{"provider": str, "sources": {type_id: [record, ...]}, "unchecked": [{"type": type_id, "item": str, "reason": str}, ...]}`
  2. **Flat tagged record stream**: `{"provider": str, "records": [{"type": type_id, "source_ref": str, "data": dict}, ...], "unchecked": [...]}`
  3. **Direct upstream toolchain JSON arrays**:
     - `compile_commands.json` list (`[{"directory": str, "file": str, "command"|"arguments": ...}]`) → routed to `"build_config"` with `provider="compile_commands.json"`.
     - Universal `ctags --output-format=json` tag list (`[{"_type": "tag", "name": str, "path": str, "kind": str, ...}]`) → routed to `"symbols"` with `provider="ctags.json"`.
  Invalid top-level shapes or unknown `type_id` keys fail closed with `ValueError`.

- **SPEC-IR-02 (Complete Registered Type Separation)**:
  `route_intake` returns a dict mapping EVERY `type_id` in `registered_types` (in deterministic order) to a clean bucket:
  `{"type": type_id, "provider": str, "records": list[dict], "unchecked": list[dict]}`.
  Types that received zero records still exist with `records: []`.

- **SPEC-IR-03 (Pure Type Envelope Materialization & Pack Budget)**:
  `materialize_type_envelope(bucket)` converts any routed bucket into a strict v3.0 Type envelope `{type, status, provider, unchecked, pack, facts}`:
  - Each fact gets a deterministic, unprefixed, colon-free `sha1[:12]` `fact_id` (preserving a valid supplied `fact_id` if colon-free non-empty string, otherwise hashing `type + source_ref + canonical JSON(data)`). Duplicate `fact_id`s are deduplicated deterministically so `catalog_collect_core.validate_type_envelope` always passes.
  - `status` is `"unavailable"` when `facts` is empty and `unchecked` is non-empty, `"partial"` when both `facts` and `unchecked` are non-empty, and `"ok"` when `unchecked` is empty.
  - `pack` includes exact `total_facts`, `unchecked_count`, `top_sources` (`K <= 10`), and `sample_items` (`K <= 10`), with deterministic byte-budget backoff guaranteeing compact UTF-8 JSON `<= 4096` bytes.

- **SPEC-IR-04 (End-to-End Batch Materialization)**:
  `receive_and_route(raw_payload, registered_types=DEFAULT_REGISTERED_TYPES)` chains `route_intake` → `materialize_type_envelope` for every registered Type and returns `list[dict]` (in `registered_types` order) directly consumable by `catalog_collect_core.assemble_catalog`.
