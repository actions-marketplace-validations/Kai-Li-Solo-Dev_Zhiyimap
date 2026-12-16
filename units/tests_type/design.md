# Unit Design: `tests_type` (v3.0 — KP2a)

- **Unit**: `tests_type` (Layer 1 — Domain Type #5 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/tests_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope (Layer 1 #1) and `symbols` envelope (Layer 1 #2) read-only; zero filesystem I/O
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-TT-01`, `SPEC-TT-02`, `SPEC-TT-03`, `SPEC-TT-04`

## 1. Module Constants

- `TYPE_ID: str = "tests"`
- `PROVIDER: str = "top_down:files+symbols"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `EXCLUDED_BASENAMES: frozenset[str] = frozenset({"__init__.py", "conftest.py"})`
- `TEST_DIR_SEGMENTS: frozenset[str] = frozenset({"tests", "test"})`
- `TEST_STEM_SUFFIXES: tuple[str, ...] = ("_test", ".test", ".spec")`
- `TEST_SYMBOL_KINDS: frozenset[str] = frozenset({"function", "async_function", "method", "async_method"})`

## 2. Pinned KP2a Invariants

### 2.1 Top-Down Read-Only Consumption & Zero Filesystem I/O (`SPEC-TT-01`)
- `collect_tests(files_envelope, symbols_envelope)` MUST perform zero filesystem I/O (only `pathlib.PurePosixPath` for pure string path parsing; never `os.walk`, `Path.exists`, `open`, `read_text`, or `read_bytes`).
- Neither `files_envelope` nor `symbols_envelope` (nor any nested dicts/lists inside them) may be mutated.
- Validation fails closed with `ValueError` when:
  - `files_envelope` is not a `dict`, `files_envelope.get("type") != "files"`, or `files_envelope.get("facts")` is not a `list`;
  - `symbols_envelope` is not a `dict`, `symbols_envelope.get("type") != "symbols"`, or `symbols_envelope.get("facts")` is not a `list`;
  - any entry in `files_envelope["facts"]` or `symbols_envelope["facts"]` is not a `dict` with a `dict` `"data"` containing a non-empty `str` `"path"`.
- Output envelope ALWAYS contains the exact 6 canonical v3 keys: `type`, `status`, `provider`, `unchecked`, `pack`, `facts`, with `type == "tests"` and `provider == "top_down:files+symbols"`.

### 2.2 Deterministic Test File & Test Case Classification (`SPEC-TT-02`)
- Entries in `files_envelope["facts"]` with `is_symlink == True` are skipped completely (neither classified as test files nor recorded in `unchecked`).
- For non-symlink file entries with normalized POSIX `path`, lowercase `ext` (`data.get("ext", PurePosixPath(path).suffix)` lowercased), `basename = PurePosixPath(path).name`, and `stem = PurePosixPath(path).stem`:
  - Basenames in `EXCLUDED_BASENAMES` (`"__init__.py"`, `"conftest.py"`) are NEVER classified as test files, even when located inside `tests/` or `test/`.
  - A file is classified as a test file if and only if:
    1. **Filename match**: `ext` is a non-empty extension (not `""` or `"."`) and either `(ext == ".py" and basename.startswith("test_"))` or `stem.endswith(("_test", ".test", ".spec"))`; OR
    2. **Test-directory Python match**: `ext == ".py"` and any parent directory segment in `PurePosixPath(path).parts[:-1]` is in `{"tests", "test"}`.
- **Test Symbol Indexing**:
  - From `symbols_envelope["facts"]`, collect symbols where `kind in TEST_SYMBOL_KINDS` (`{"function", "async_function", "method", "async_method"}`) and `name.startswith("test_")`, indexed by `data["path"]`.
  - Symbols on paths that are NOT classified Python test files (e.g., `src/helper.py`, symlinks, or excluded basenames) are ignored.
  - Non-test symbols (such as `class` definitions or helper functions not starting with `"test_"`) are ignored.
- **Emitted Facts & Canonical `fact_id` Formulas**:
  - One `test_file` fact per classified test file:
    - `fact_id = hashlib.sha1(f"file:{path}".encode("utf-8")).hexdigest()[:12]`
    - `source_ref = path`
    - `data = {"kind": "test_file", "path": path, "ext": ext, "test_case_count": count}`
  - One `test_case` fact per matching test symbol on a classified Python test file:
    - `fact_id = hashlib.sha1(f"case:{path}:{qualname}".encode("utf-8")).hexdigest()[:12]`
    - `source_ref = path`
    - `data = {"kind": "test_case", "path": path, "name": name, "qualname": qualname, "line": line}`
  - Every `fact_id` is a 12-character lowercase hexadecimal UTF-8 SHA-1 prefix (unprefixed, colon-free) so downstream citations resolve cleanly to `[tests:<sha1_12>]`.
- **Deterministic Fact Ordering**:
  - `facts` are sorted deterministically by `(data["path"], data["kind"], data.get("line", 0), data.get("qualname", ""))`.

### 2.3 Honest `unchecked` Disclosure & Status (`SPEC-TT-03`)
- Non-Python test files (`ext != ".py"`) are NEVER regex-parsed:
  - Emit a `test_file` fact with `test_case_count: 0`.
  - Append `{"item": path, "reason": f"no_test_symbol_provider:{ext}"}` to `unchecked`.
- `unchecked` is sorted deterministically by `(entry["item"], entry["reason"])`.
- **Status Rule**:
  - `"partial"` when `len(unchecked) > 0`;
  - `"ok"` when `len(unchecked) == 0` (including zero-test repositories).

### 2.4 Bounded Self-Controlled `pack` & Deterministic Backoff (`SPEC-TT-04`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals computed once from all classified test files and test cases (never modified by backoff):
  - `total_test_files`: exact count of all `test_file` facts (Python and non-Python).
  - `total_test_cases`: exact count of all `test_case` facts.
- `top_test_files`: up to `PACK_TOP_K` (`10`) `[posix_path, test_case_count]` entries sorted by `(-test_case_count, posix_path)`.
- If compact UTF-8 JSON exceeds `PACK_MAX_BYTES` (`4096`), `_trim_pack_to_budget` pops tail entries from `pack["top_test_files"]` until serialized size is `<= 4096` bytes.

## 3. Function Decomposition (Locked in `function_lock.json`)

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_tests` | `public` | 3 | 1 | 24 | Entrypoint orchestrating envelope validation, test symbol indexing, file classification, deterministic sorting, status, `pack` build, and canonical v3 envelope return (`SPEC-TT-01`..`SPEC-TT-04`). |
| `_validate_envelope` | `helper` | 4 | 1 | 12 | Validate an upstream envelope dict (`type == expected_type` and `facts` is a `list`) read-only or raise `ValueError` (`SPEC-TT-01`). |
| `_extract_file_meta` | `helper` | 5 | 1 | 14 | Validate one `files` fact entry and return `(posix_path, lowercase_ext, is_symlink)` (`SPEC-TT-01`, `SPEC-TT-02`). |
| `_extract_symbol_meta` | `helper` | 6 | 1 | 16 | Validate one `symbols` fact entry and return `(posix_path, name, qualname, kind, line)` (`SPEC-TT-01`, `SPEC-TT-02`). |
| `_is_test_filename` | `helper` | 5 | 1 | 10 | Check filename patterns `test_*.py`, `*_test.<ext>`, `*.test.<ext>`, and `*.spec.<ext>` (`SPEC-TT-02`). |
| `_is_test_file` | `helper` | 5 | 1 | 12 | Classify a non-symlink file path as a test file via excluded basenames, `_is_test_filename`, or `.py` under `tests`/`test` segments (`SPEC-TT-02`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 4 | Compute lowercase UTF-8 `hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]` (`SPEC-TT-02`). |
| `_index_test_symbols` | `helper` | 4 | 2 | 12 | Filter `symbols_envelope["facts"]` for `TEST_SYMBOL_KINDS` with `name.startswith("test_")` and group by `posix_path` (`SPEC-TT-02`). |
| `_make_test_file_fact` | `helper` | 1 | 0 | 14 | Assemble canonical `test_file` fact dict with `sha1("file:{path}")[:12]` (`SPEC-TT-02`). |
| `_make_test_case_fact` | `helper` | 1 | 0 | 15 | Assemble canonical `test_case` fact dict with `sha1("case:{path}:{qualname}")[:12]` (`SPEC-TT-02`). |
| `_process_file_entry` | `helper` | 5 | 1 | 22 | Process one `files` entry: skip symlinks/non-tests, disclose non-Python test files in `unchecked`, emit `test_file` and Python `test_case` facts (`SPEC-TT-02`, `SPEC-TT-03`). |
| `_fact_sort_key` | `helper` | 1 | 0 | 10 | Return deterministic sort tuple `(path, kind, line_or_0, qualname_or_empty)` for a fact (`SPEC-TT-02`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 6 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-TT-04`). |
| `_trim_pack_to_budget` | `helper` | 3 | 1 | 8 | Deterministically pop tail entries from `pack["top_test_files"]` until `_pack_byte_size(pack) <= max_bytes` (`SPEC-TT-04`). |
| `_build_pack` | `helper` | 2 | 1 | 16 | Build exact `pack` totals and `top_test_files` (`<= 10`) sorted by `(-count, path)`, then run `_trim_pack_to_budget` (`SPEC-TT-04`). |

## 4. Detailed Contract: `collect_tests`

- **Signature**: `collect_tests(files_envelope: dict[str, object], symbols_envelope: dict[str, object]) -> dict[str, object]`
- **Output Envelope**:
  ```json
  {
    "type": "tests",
    "status": "ok | partial",
    "provider": "top_down:files+symbols",
    "unchecked": [
      {"item": "<posix_path>", "reason": "no_test_symbol_provider:<ext>"}
    ],
    "pack": {
      "total_test_files": 0,
      "total_test_cases": 0,
      "top_test_files": [["<posix_path>", 0]]
    },
    "facts": [
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "kind": "test_case",
          "path": "<posix_path>",
          "name": "test_example",
          "qualname": "TestSuite.test_example",
          "line": 12
        }
      },
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "kind": "test_file",
          "path": "<posix_path>",
          "ext": ".py",
          "test_case_count": 1
        }
      }
    ]
  }
  ```

## 5. Non-Goals & Boundary Guarantees
- Pure Python 3.11+ stdlib only; zero third-party dependencies.
- Zero filesystem I/O, zero `pytest` execution, zero coverage or pass/fail verdicts.
- Zero regex parsing of non-Python test files; gaps are disclosed honestly in `unchecked`.
