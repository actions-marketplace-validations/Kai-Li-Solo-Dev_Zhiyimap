# Unit Spec: `specs_type` (v3.0 — KP1)

- **Unit**: `specs_type` (Layer 1 — Domain Type #11 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/specs_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`, `re`)
- **Dependencies**: Consumes `files` envelope (Layer 1 #1) read-only
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Collect structured specification files (`structure_map.md`, `units/*/spec.md`, `units/*/acceptance.json`, `specs/**/*.md`, `adr/**/*.md`) and their canonical numbered spec/acceptance/ADR IDs without scanning for heuristic `TODO`/`FIXME` comments or emitting spec-drift blocker verdicts (which belong to `Zhiyilink`).

## Numbered Requirements
- **SPEC-SP-01 (Top-Down Read-Only Consumption & Envelope)**: `collect_specs(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]` MUST validate `repo_root` (existing directory, else `ValueError`) and `files_envelope` (`type == "files"`), never re-walk the filesystem, never mutate `files_envelope`, and return a valid v3 Type envelope with `type == "specs"` and `provider == "structured_spec_reader"`.
- **SPEC-SP-02 (Structured Spec File & Canonical ID Extraction)**: Identify non-symlink structured spec files from `files_envelope["facts"]`: `structure_map.md`, `units/<unit>/spec.md`, `units/<unit>/acceptance.json`, or `.md` files under `specs/` or `adr/` (or `docs/specs/`, `docs/adr/`).
  1. For matched `.md` files, extract canonical numbered IDs matching `\b(?:SPEC|REQ|ACC|ADR)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b` (deduplicated per file with first-seen line number).
  2. For matched `acceptance.json` files, parse via `json.loads` and extract `id` and `spec_id` string values from `cases` entries.
  Emit one `spec_file` fact per matched file (`fact_id = sha1(f"file:{path}")[:12]`, `data = {"kind": "spec_file", "path": path, "id_count": count}`) and one `spec_id` fact per `(path, spec_id)` (`fact_id = sha1(f"id:{path}:{spec_id}")[:12]`, `data = {"kind": "spec_id", "path": path, "spec_id": spec_id, "line": line}`). Sort deterministically by `(path, kind, line, spec_id_or_empty)`. All `fact_id` values are lowercase UTF-8 `sha1[:12]` (unprefixed, colon-free).
- **SPEC-SP-03 (Error Disclosure & Zero Drift/TODO Noise)**: Unreadable files or malformed JSON MUST NOT crash—record `{"item": path, "reason": "<error_summary>"}` in `unchecked`. NEVER scan source code for `TODO`/`FIXME` comments and NEVER emit spec-drift or missing-implementation verdicts. Set `status = "unavailable"` if zero spec files succeeded and `len(unchecked) > 0`; `"partial"` if `len(unchecked) > 0` otherwise; `"ok"` if `len(unchecked) == 0`.
- **SPEC-SP-04 (Bounded Self-Controlled `pack`)**: `pack` MUST obey `K <= 10` per list field and `<= 4096` bytes compact UTF-8 JSON (with deterministic tail backoff on `sample_spec_ids` then `top_spec_files` if needed), containing: `total_spec_files`, `total_spec_ids`, `top_spec_files` (`<= 10` `[path, id_count]` sorted by `(-id_count, path)`), `sample_spec_ids` (`<= 10` sorted unique IDs).

## Boundaries & Non-Goals
- Pure Python 3.11+ stdlib only; zero `TODO`/`FIXME` heuristic scanning; zero spec-drift blocker verdicts (reserved for `Zhiyilink`).
