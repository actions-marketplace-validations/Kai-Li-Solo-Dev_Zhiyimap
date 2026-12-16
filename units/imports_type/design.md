# Unit Design: `imports_type` (v3.0 — KP2a)

- **Unit**: `imports_type` (Layer 1 — Domain Type #3 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/imports_type.py`
- **Language**: Python 3.11+ (stdlib only: `ast`, `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope read-only (Layer 1 #1)
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-IT-01`, `SPEC-IT-02`, `SPEC-IT-03`, `SPEC-IT-04`

## 1. Module Constants

- `TYPE_ID: str = "imports"`
- `PROVIDER: str = "python.ast"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `NON_PY_CODE_EXTS: frozenset[str] = frozenset({".c", ".h", ".cc", ".cpp", ".hpp", ".cu", ".cuh", ".rs", ".go", ".js", ".ts", ".tsx", ".jsx", ".cs", ".java", ".gd", ".glsl", ".hlsl"})`

## 2. Pinned KP2a Invariants

### 2.1 Strict Read-Only Consumption of `files_envelope` (`SPEC-IT-01`)
- `collect_imports(repo_root, files_envelope)` NEVER walks the filesystem (`os.walk`, `Path.glob`, `Path.rglob`, `os.listdir`) and NEVER mutates `files_envelope` or any nested list/dict within it.
- Validation fails closed with `ValueError` when:
  - `repo_root` is not a non-empty `str` or `Path`, or does not resolve to an existing directory.
  - `files_envelope` is not a `dict`, `files_envelope.get("type") != "files"`, or `files_envelope.get("facts")` is not a `list`.
  - Any element in `files_envelope["facts"]` is not a `dict`, lacks a `dict` `data` field, or lacks a non-empty string `data["path"]`.

### 2.2 Canonical Forward Edge Extraction & `find_importers` Compatibility (`SPEC-IT-02`)
- Only non-symlink `.py` files (`is_symlink is False` and lowercase `ext == ".py"`) are parsed via `ast.parse(raw_bytes, filename=posix_path)`.
- Symlinks (`is_symlink is True`) are skipped without reading or recording in `unchecked`.
- Non-symlink files whose lowercase extension is neither `.py` nor in `NON_PY_CODE_EXTS` (e.g. `.md`, `.json`, `.txt`, `""`) are ignored cleanly.
- AST edge extraction walks `ast.walk(tree)`:
  - `ast.Import`: emits one candidate edge per `alias` in `node.names` with `target = alias.name`, `kind = "import"`, `line = node.lineno`.
  - `ast.ImportFrom`: emits one candidate edge with `target = ("." * node.level) + (node.module or "")`, `kind = "from_import"`, `line = node.lineno`.
- Within a single file, duplicate `(source_path, target)` edges are deduplicated deterministically by keeping the earliest `line` (breaking same-line ties deterministically via `(line, kind)`).
- Every emitted fact has `data["target"]` set to the canonical module target string so `catalog_query_core.find_importers` matches directly.
- Canonical `fact_id` formula:
  ```python
  hashlib.sha1(f"{posix_path}->{target}".encode("utf-8")).hexdigest()[:12]
  ```
  - Lowercase 12-character hex string derived from UTF-8 bytes of `f"{posix_path}->{target}"`, strictly unprefixed and colon-free.
- `facts` are sorted ascending by `(fact["data"]["path"], fact["data"]["target"])`.

### 2.3 Zero Regex Guessing & Honest `unchecked` Disclosure (`SPEC-IT-03`)
- Non-symlink files with lowercase extension in `NON_PY_CODE_EXTS` are NEVER opened or regex-parsed; each is recorded in `unchecked` as:
  ```json
  {"item": "<posix_path>", "reason": "no_language_provider:<ext>"}
  ```
- Any `.py` file raising `OSError` (unreadable/missing on disk) or `SyntaxError` (invalid syntax or encoding) during `read_bytes()` / `ast.parse()` is recorded in `unchecked` as `{"item": "<posix_path>", "reason": "<ExcType>: <msg>"}` without crashing, and is NOT counted in `parsed_files`.
- `unchecked` is sorted ascending by `(entry["item"], entry["reason"])`.
- Status determination (`_determine_status`):
  - `"ok"` when `len(unchecked) == 0`.
  - `"unavailable"` when `len(unchecked) > 0` and `parsed_files == 0`.
  - `"partial"` when `len(unchecked) > 0` and `parsed_files > 0`.

### 2.4 Bounded `pack` Serialization & Deterministic Backoff (`SPEC-IT-04`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals (`total_edges`, `parsed_files`, `unique_targets`) are computed once and never altered.
- `top_fan_in`: up to `PACK_TOP_K` (`10`) `[target, importer_count]` pairs sorted by `(-importer_count, target)`.
- `top_fan_out`: up to `PACK_TOP_K` (`10`) `[posix_path, edge_count]` pairs sorted by `(-edge_count, posix_path)`.
- If serialized `pack` exceeds `4096` bytes, `_trim_pack_to_budget` pops tail entries from `top_fan_out` first, then from `top_fan_in`, until `len(serialized) <= 4096` bytes.

## 3. Function Decomposition (Locked in `function_lock.json`)

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_imports` | `public` | 2 | 1 | 22 | Entrypoint orchestrating validation, read-only iteration over `files_envelope["facts"]`, deterministic sorting, `pack` build, and v3 envelope return (`SPEC-IT-01`..`SPEC-IT-04`). |
| `_resolve_repo_root` | `helper` | 5 | 1 | 12 | Validate `repo_root` is a non-empty `str` or `Path` resolving to an existing directory; raise `ValueError` otherwise (`SPEC-IT-01`). |
| `_validate_files_envelope` | `helper` | 4 | 1 | 11 | Validate `files_envelope` is a dict with `type == "files"` and list `facts`; raise `ValueError` otherwise (`SPEC-IT-01`). |
| `_extract_file_entry` | `helper` | 4 | 1 | 14 | Validate a single `files` fact dict and return `(posix_path, lowercase_ext, is_symlink)` read-only (`SPEC-IT-01`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 4 | Compute lowercase UTF-8 `sha1(f"{posix_path}->{target}".encode("utf-8")).hexdigest()[:12]` (`SPEC-IT-02`). |
| `_record_edge` | `helper` | 3 | 1 | 6 | Insert or update `edges[target]` keeping the earliest `(line, kind)` for duplicate targets within one file (`SPEC-IT-02`). |
| `_collect_import_aliases` | `helper` | 2 | 1 | 5 | Record each `alias.name` from an `ast.Import` node via `_record_edge` (`SPEC-IT-02`). |
| `_extract_edges_from_tree` | `helper` | 4 | 2 | 14 | Walk `ast.walk(tree)` to collect deduplicated `ast.Import` and `ast.ImportFrom` targets (`SPEC-IT-02`). |
| `_make_fact` | `helper` | 1 | 0 | 14 | Assemble canonical fact dict `{fact_id, source_ref, data: {path, target, kind, line}}` (`SPEC-IT-02`). |
| `_parse_python_file` | `helper` | 3 | 1 | 16 | Read and `ast.parse` a `.py` file, append sorted facts, or record `OSError`/`SyntaxError` in `unchecked`; return `1` on success else `0` (`SPEC-IT-02`, `SPEC-IT-03`). |
| `_process_file_fact` | `helper` | 4 | 1 | 13 | Route one `files` fact: skip symlinks, parse `.py`, disclose `NON_PY_CODE_EXTS` in `unchecked`, ignore other files (`SPEC-IT-01`, `SPEC-IT-03`). |
| `_determine_status` | `helper` | 3 | 1 | 7 | Return `"ok"`, `"unavailable"`, or `"partial"` from `(parsed_files, unchecked)` (`SPEC-IT-03`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 5 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-IT-04`). |
| `_trim_pack_to_budget` | `helper` | 4 | 2 | 8 | Deterministically pop tail entries from `top_fan_out` first, then `top_fan_in`, until `_pack_byte_size(pack) <= max_bytes` (`SPEC-IT-04`). |
| `_build_pack` | `helper` | 2 | 1 | 20 | Compute exact totals (`total_edges`, `parsed_files`, `unique_targets`) and sorted top-10 `top_fan_in`/`top_fan_out`, then run `_trim_pack_to_budget` (`SPEC-IT-04`). |

## 4. Detailed Contracts

### 4.1 `collect_imports(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]`
- **Inputs**:
  - `repo_root`: existing directory path (`str` or `Path`). Invalid type, empty/whitespace string, missing path, or non-directory raises `ValueError`.
  - `files_envelope`: read-only v3 `files` Type envelope (`type == "files"`, `facts` list of canonical file facts).
- **Output Envelope**:
  ```json
  {
    "type": "imports",
    "status": "ok | partial | unavailable",
    "provider": "python.ast",
    "unchecked": [{"item": "<posix_path>", "reason": "<reason>"}],
    "pack": {
      "total_edges": 0,
      "parsed_files": 0,
      "unique_targets": 0,
      "top_fan_in": [],
      "top_fan_out": []
    },
    "facts": [
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "path": "<posix_path>",
          "target": "<module_target>",
          "kind": "import | from_import",
          "line": 1
        }
      }
    ]
  }
  ```

## 5. Non-Goals & Boundary Guarantees
- Pure Python 3.11+ stdlib only (`ast`, `hashlib`, `json`, `pathlib`).
- Zero filesystem walking and zero mutation of `files_envelope`.
- Zero regex guessing for C `#include` or any non-Python language.
- Never emits unreferenced-module, cycle-risk, or dead-code conclusions.
