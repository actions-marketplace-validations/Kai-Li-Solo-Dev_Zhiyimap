# Unit Design: `specs_type` (v3.0 — KP2a)

- **Unit**: `specs_type` (Layer 1 — Domain Type #11 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/specs_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`, `re`)
- **Dependencies**: Consumes `files` envelope read-only (Layer 1 #1)
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-SP-01`, `SPEC-SP-02`, `SPEC-SP-03`, `SPEC-SP-04`

## 1. Module Constants

- `TYPE_ID: str = "specs"`
- `PROVIDER: str = "structured_spec_reader"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `SPEC_DIR_PREFIXES: tuple[str, ...] = ("specs/", "adr/", "docs/specs/", "docs/adr/")`
- `SPEC_ID_RE: re.Pattern[str] = re.compile(r"\b(?:SPEC|REQ|ACC|ADR)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")`

## 2. Pinned KP2a Invariants

### 2.1 Strict Read-Only Consumption of `files_envelope` (`SPEC-SP-01`)
- `collect_specs(repo_root, files_envelope)` NEVER walks the filesystem (`os.walk`, `Path.glob`, `Path.rglob`, `os.listdir`) and NEVER mutates `files_envelope` or any nested list/dict within it.
- Validation fails closed with `ValueError` when:
  - `repo_root` is not a non-empty `str` or `Path`, or does not resolve to an existing directory.
  - `files_envelope` is not a `dict`, `files_envelope.get("type") != "files"`, or `files_envelope.get("facts")` is not a `list`.
  - Any element in `files_envelope["facts"]` is not a `dict`, lacks a `dict` `data` field, or lacks a non-empty string `data["path"]`.

### 2.2 Structured Spec File Matching & Canonical ID Extraction (`SPEC-SP-02`)
- Symlinks (`bool(data.get("is_symlink", False)) is True`) are skipped without reading or recording in `unchecked`.
- Non-symlink entries from `files_envelope["facts"]` are matched exclusively against these structured spec path rules:
  - `structure_map.md` → `"markdown"`
  - `units/<unit>/spec.md` (3-segment path with `parts[0] == "units"`, non-empty `parts[1]`, `parts[2] == "spec.md"`) → `"markdown"`
  - `units/<unit>/acceptance.json` (3-segment path with `parts[0] == "units"`, non-empty `parts[1]`, `parts[2] == "acceptance.json"`) → `"acceptance"`
  - `.md` files starting with any prefix in `SPEC_DIR_PREFIXES` (`specs/`, `adr/`, `docs/specs/`, `docs/adr/`) → `"markdown"`
  - All other paths (including source code files, `README.md`, `units/*/design.md`, `units/*/cases.json`) are ignored cleanly.
- Markdown extraction (`_extract_markdown_ids`):
  - Scans lines with 1-based line numbers (`enumerate(text.splitlines(), start=1)`) using `SPEC_ID_RE.findall(line)`.
  - Deduplicates per file using `seen.setdefault(spec_id, lineno)` to preserve the first-seen line number.
- Acceptance JSON extraction (`_extract_acceptance_ids`):
  - Parses UTF-8 text via `json.loads(text)`.
  - Validates that the parsed root is a `dict` and optional `"cases"` (default `[]`) is a `list` (raising `ValueError` otherwise so it is disclosed in `unchecked`).
  - For each dict entry in `cases`, extracts non-empty string values from `"id"` and `"spec_id"`, deduplicated per file with `line = 0` (`seen.setdefault(value, 0)`).
- Canonical `fact_id` formulas (lowercase 12-char UTF-8 hex, unprefixed, colon-free):
  - `spec_file` fact: `hashlib.sha1(f"file:{posix_path}".encode("utf-8")).hexdigest()[:12]`
  - `spec_id` fact: `hashlib.sha1(f"id:{posix_path}:{spec_id}".encode("utf-8")).hexdigest()[:12]`
- Deterministic sorting:
  - `facts` are sorted ascending by `(data["path"], data["kind"], int(data.get("line", 0)), str(data.get("spec_id", "")))`.

### 2.3 Error Disclosure & Zero Drift / TODO Noise (`SPEC-SP-03`)
- Unreadable files (`OSError`, `UnicodeDecodeError`) and malformed JSON (`json.JSONDecodeError`, `ValueError`) MUST NOT crash; each failure is recorded in `unchecked` as:
  ```json
  {"item": "<posix_path>", "reason": "<ExcType>: <msg>"}
  ```
- Failed files emit zero `spec_file` / `spec_id` facts and are excluded from `succeeded_files` and `total_spec_files`.
- `unchecked` is sorted ascending by `(entry["item"], entry["reason"])`.
- NEVER scans source code for `TODO` or `FIXME` comments and NEVER emits spec-drift or missing-implementation blocker verdicts (reserved for `Zhiyilink`).
- Status determination (`_determine_status`):
  - `"ok"` when `len(unchecked) == 0`.
  - `"unavailable"` when `len(unchecked) > 0` and `succeeded_files == 0`.
  - `"partial"` when `len(unchecked) > 0` and `succeeded_files > 0`.

### 2.4 Bounded `pack` Serialization & Deterministic Backoff (`SPEC-SP-04`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals (`total_spec_files`, `total_spec_ids`) are computed once and never altered.
- `top_spec_files`: up to `PACK_TOP_K` (`10`) `[path, id_count]` pairs sorted by `(-id_count, path)`.
- `sample_spec_ids`: up to `PACK_TOP_K` (`10`) sorted unique canonical IDs across all successfully parsed spec files.
- If serialized `pack` exceeds `4096` bytes, `_trim_pack_to_budget` pops tail entries from `sample_spec_ids` first, then from `top_spec_files`, until `_pack_byte_size(pack) <= 4096`.

## 3. Function Decomposition (Locked in `function_lock.json`)

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_specs` | `public` | 3 | 1 | 24 | Entrypoint orchestrating validation, read-only iteration over `files_envelope["facts"]`, deterministic sorting, `pack` build, and v3 envelope return (`SPEC-SP-01`..`SPEC-SP-04`). |
| `_resolve_repo_root` | `helper` | 5 | 1 | 12 | Validate `repo_root` is a non-empty `str` or `Path` resolving to an existing directory; raise `ValueError` otherwise (`SPEC-SP-01`). |
| `_validate_files_envelope` | `helper` | 4 | 1 | 11 | Validate `files_envelope` is a dict with `type == "files"` and list `facts`; raise `ValueError` otherwise (`SPEC-SP-01`). |
| `_extract_file_entry` | `helper` | 5 | 1 | 14 | Validate a single `files` fact dict and return `(posix_path, is_symlink)` read-only (`SPEC-SP-01`). |
| `_classify_unit_path` | `helper` | 6 | 1 | 10 | Match `units/<unit>/spec.md` (`"markdown"`) or `units/<unit>/acceptance.json` (`"acceptance"`), else `None` (`SPEC-SP-02`). |
| `_classify_spec_path` | `helper` | 4 | 1 | 7 | Route structured spec paths (`structure_map.md`, `SPEC_DIR_PREFIXES` `.md`, or `_classify_unit_path`); return `None` for non-spec files (`SPEC-SP-02`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 4 | Compute lowercase UTF-8 `sha1(key.encode("utf-8")).hexdigest()[:12]` (`SPEC-SP-02`). |
| `_extract_markdown_ids` | `helper` | 3 | 2 | 7 | Scan markdown lines for `SPEC_ID_RE` matches and record first-seen 1-based line number per unique ID (`SPEC-SP-02`). |
| `_extract_case_ids` | `helper` | 5 | 2 | 8 | Extract non-empty string `id` and `spec_id` fields from one `acceptance.json` case dict with `line = 0` (`SPEC-SP-02`). |
| `_extract_acceptance_ids` | `helper` | 4 | 1 | 12 | Parse `acceptance.json` via `json.loads`, validate root object and `cases` list, and extract deduplicated IDs (`SPEC-SP-02`, `SPEC-SP-03`). |
| `_make_spec_file_fact` | `helper` | 1 | 0 | 11 | Assemble canonical `spec_file` fact dict `{fact_id, source_ref, data: {kind, path, id_count}}` (`SPEC-SP-02`). |
| `_make_spec_id_fact` | `helper` | 1 | 0 | 12 | Assemble canonical `spec_id` fact dict `{fact_id, source_ref, data: {kind, path, spec_id, line}}` (`SPEC-SP-02`). |
| `_fact_sort_key` | `helper` | 1 | 0 | 9 | Return deterministic sort tuple `(path, kind, line, spec_id_or_empty)` for a spec fact (`SPEC-SP-02`). |
| `_parse_spec_file` | `helper` | 2 | 1 | 6 | Read UTF-8 file text from `root / posix_path` and dispatch to `_extract_acceptance_ids` or `_extract_markdown_ids` (`SPEC-SP-02`). |
| `_process_file_fact` | `helper` | 5 | 1 | 24 | Process one `files` fact: skip symlinks/non-spec files, parse matched spec file, emit facts or disclose error in `unchecked`, return `1` on success else `0` (`SPEC-SP-01`..`SPEC-SP-03`). |
| `_determine_status` | `helper` | 3 | 1 | 7 | Return `"ok"`, `"unavailable"`, or `"partial"` from `(succeeded_files, unchecked)` (`SPEC-SP-03`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 5 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-SP-04`). |
| `_trim_pack_to_budget` | `helper` | 4 | 2 | 7 | Deterministically pop tail entries from `sample_spec_ids` first, then `top_spec_files`, until `_pack_byte_size(pack) <= max_bytes` (`SPEC-SP-04`). |
| `_build_pack` | `helper` | 2 | 1 | 16 | Compute exact totals (`total_spec_files`, `total_spec_ids`), top-10 `top_spec_files`, and sorted top-10 `sample_spec_ids`, then run `_trim_pack_to_budget` (`SPEC-SP-04`). |

## 4. Detailed Contracts

### 4.1 `collect_specs(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]`
- **Inputs**:
  - `repo_root`: existing directory path (`str` or `Path`). Invalid type, empty/whitespace string, missing path, or non-directory raises `ValueError`.
  - `files_envelope`: read-only v3 `files` Type envelope (`type == "files"`, `facts` list of canonical file facts).
- **Output Envelope**:
  ```json
  {
    "type": "specs",
    "status": "ok | partial | unavailable",
    "provider": "structured_spec_reader",
    "unchecked": [{"item": "<posix_path>", "reason": "<reason>"}],
    "pack": {
      "total_spec_files": 0,
      "total_spec_ids": 0,
      "top_spec_files": [["<posix_path>", 0]],
      "sample_spec_ids": ["SPEC-SP-01"]
    },
    "facts": [
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "kind": "spec_file",
          "path": "<posix_path>",
          "id_count": 1
        }
      },
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "kind": "spec_id",
          "path": "<posix_path>",
          "spec_id": "SPEC-SP-01",
          "line": 1
        }
      }
    ]
  }
  ```

## 5. Non-Goals & Boundary Guarantees
- Pure Python 3.11+ stdlib only (`hashlib`, `json`, `pathlib`, `re`).
- Zero filesystem walking and zero mutation of `files_envelope`.
- Zero `TODO`/`FIXME` heuristic scanning of source code.
- Zero spec-drift or missing-implementation blocker verdicts (strictly reserved for `Zhiyilink`).
