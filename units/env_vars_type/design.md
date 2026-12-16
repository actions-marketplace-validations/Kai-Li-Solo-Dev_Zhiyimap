# Unit Design: `env_vars_type` (v3.0 — KP2a)

- **Unit**: `env_vars_type` (Layer 1 — Domain Type #8 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/env_vars_type.py`
- **Language**: Python 3.11+ (stdlib only: `ast`, `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope read-only (Layer 1 #1)
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-EV-01`, `SPEC-EV-02`, `SPEC-EV-03`, `SPEC-EV-04`

## 1. Module Constants

- `TYPE_ID: str = "env_vars"`
- `PROVIDER: str = "python.ast+dotenv"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `NON_PY_CODE_EXTS: frozenset[str] = frozenset({".c", ".h", ".cc", ".cpp", ".hpp", ".cu", ".cuh", ".rs", ".go", ".js", ".ts", ".tsx", ".jsx", ".cs", ".java", ".gd", ".glsl", ".hlsl"})`

## 2. Pinned KP2a Invariants

### 2.1 Strict Read-Only Consumption of `files_envelope` (`SPEC-EV-01`)
- `collect_env_vars(repo_root, files_envelope)` NEVER walks the filesystem (`os.walk`, `Path.glob`, `Path.rglob`, `os.listdir`) and NEVER mutates `files_envelope` or any nested list/dict within it.
- Validation fails closed with `ValueError` when:
  - `repo_root` is not a non-empty `str` or `Path`, or does not resolve to an existing directory.
  - `files_envelope` is not a `dict`, `files_envelope.get("type") != "files"`, or `files_envelope.get("facts")` is not a `list`.
  - Any element in `files_envelope["facts"]` is not a `dict`, lacks a `dict` `data` field, or lacks a non-empty string `data["path"]`.

### 2.2 Dotenv Declaration & Python AST Reference Extraction — Names Only (`SPEC-EV-02`)
- **Symlinks skipped**: Entries with `is_symlink is True` are skipped without reading or recording in `unchecked`.
- **Dotenv files (`.env` or `.env.*`)**:
  - Matched when `Path(posix_path).name == ".env"` or `Path(posix_path).name.startswith(".env.")` (checked before extension dispatch).
  - Read via `(root / posix_path).read_text(encoding="utf-8")`, catching `(OSError, UnicodeDecodeError)` into `unchecked`.
  - For each 1-based line: strip surrounding whitespace, skip blank lines and `#` comments, strip optional leading `export ` / `export\t` prefix, partition once on `"="`, and keep ONLY the stripped left-hand key name when `sep == "="` and `name.isidentifier()`.
  - **NEVER store or emit right-hand values** anywhere in `facts`, `pack`, or `unchecked`.
  - Emit fact with `fact_id = sha1(f"declared:{name}:{posix_path}:{line}".encode("utf-8")).hexdigest()[:12]`, `source_ref = posix_path`, `data = {"kind": "declared", "name": name, "path": posix_path, "line": line}`.
- **Python files (`.py`)**:
  - Read via `raw_bytes = (root / posix_path).read_bytes()` and parsed via `ast.parse(raw_bytes, filename=posix_path)` catching `(OSError, SyntaxError, ValueError)` (handles missing/unreadable files, syntax errors, PEP-263 encoding errors, and NUL bytes consistently with `symbols_type`, `imports_type`, and `complexity_type`).
  - Walk `ast.walk(tree)` and extract non-empty string-literal keys (`ast.Constant` with `isinstance(value, str) and value`) from:
    - `os.getenv("KEY", ...)` (positional `args[0]` or keyword `key="KEY"`)
    - `os.environ.get("KEY", ...)` (positional `args[0]` or keyword `key="KEY"`)
    - `os.environ.pop("KEY", ...)` (positional `args[0]` or keyword `key="KEY"`)
    - `os.environ["KEY"]` (`ast.Subscript` with `os.environ` value and string-literal slice)
  - Deduplicate `(name, line)` pairs within a single file so identical same-line calls never produce duplicate `fact_id`s.
  - Emit fact with `fact_id = sha1(f"referenced:{name}:{posix_path}:{line}".encode("utf-8")).hexdigest()[:12]`, `source_ref = posix_path`, `data = {"kind": "referenced", "name": name, "path": posix_path, "line": line}`.
- **Canonical Ordering & IDs**:
  - All `fact_id` values are lowercase 12-character UTF-8 `sha1[:12]` hex strings (unprefixed, colon-free).
  - All `facts` are sorted ascending by `(fact["data"]["name"], fact["data"]["kind"], fact["data"]["path"], fact["data"]["line"])`.

### 2.3 Zero Regex Guessing & Honest `unchecked` Disclosure (`SPEC-EV-03`)
- Non-symlink files with lowercase extension in `NON_PY_CODE_EXTS` are NEVER opened or regex-parsed; each is recorded in `unchecked` as:
  ```json
  {"item": "<posix_path>", "reason": "no_env_provider:<ext>"}
  ```
- Non-symlink files that are neither `.env*`, `.py`, nor in `NON_PY_CODE_EXTS` (e.g., `.md`, `.json`, `.toml`, `.txt`) are ignored cleanly without recording in `unchecked`.
- Any unreadable `.env*` (`OSError`, `UnicodeDecodeError`) or failed `.py` (`OSError`, `SyntaxError`, `ValueError`) is recorded in `unchecked` as `{"item": "<posix_path>", "reason": "<ExcType>: <msg>"}` without crashing, and is NOT counted in `succeeded_files` or `declared_files_count`.
- `unchecked` is sorted ascending by `(entry["item"], entry["reason"])`.
- Status determination (`_determine_status`):
  - `"ok"` when `len(unchecked) == 0`.
  - `"unavailable"` when `len(unchecked) > 0` and `succeeded_files == 0`.
  - `"partial"` when `len(unchecked) > 0` and `succeeded_files > 0`.

### 2.4 Bounded `pack` Serialization & Deterministic Backoff (`SPEC-EV-04`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals (`declared_files_count`, `declared_keys_count`, `referenced_keys_count`) are computed once and never altered:
  - `declared_files_count`: count of non-symlink `.env*` files successfully read.
  - `declared_keys_count`: total number of `declared` facts.
  - `referenced_keys_count`: total number of `referenced` facts.
- Bounded list fields (`K <= 10` each):
  - `unique_declared_keys`: up to `PACK_TOP_K` (`10`) ascending sorted unique declared variable names.
  - `unique_referenced_keys`: up to `PACK_TOP_K` (`10`) ascending sorted unique referenced variable names.
- If serialized `pack` exceeds `4096` bytes, `_trim_pack_to_budget` pops tail entries from `unique_referenced_keys` first, then from `unique_declared_keys`, until `len(serialized) <= 4096` bytes.
- Zero secret values and zero missing-env, unused-env, or blocker verdicts.

## 3. Function Decomposition (Locked in `function_lock.json`)

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_env_vars` | `public` | 2 | 1 | 24 | Entrypoint orchestrating validation, read-only iteration over `files_envelope["facts"]`, deterministic sorting, `pack` build, and v3 envelope return (`SPEC-EV-01`..`SPEC-EV-04`). |
| `_resolve_repo_root` | `helper` | 5 | 1 | 12 | Validate `repo_root` is a non-empty `str` or `Path` resolving to an existing directory; raise `ValueError` otherwise (`SPEC-EV-01`). |
| `_validate_files_envelope` | `helper` | 4 | 1 | 11 | Validate `files_envelope` is a dict with `type == "files"` and list `facts`; raise `ValueError` otherwise (`SPEC-EV-01`). |
| `_extract_file_entry` | `helper` | 5 | 1 | 14 | Validate a single `files` fact dict and return `(posix_path, lowercase_ext, is_symlink)` read-only (`SPEC-EV-01`). |
| `_is_dotenv_path` | `helper` | 2 | 0 | 5 | Return `True` when `Path(posix_path).name` is `".env"` or starts with `".env."` (`SPEC-EV-02`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 4 | Compute lowercase UTF-8 `sha1(f"{kind}:{name}:{posix_path}:{line}".encode("utf-8")).hexdigest()[:12]` (`SPEC-EV-02`). |
| `_make_fact` | `helper` | 1 | 0 | 14 | Assemble canonical fact dict `{fact_id, source_ref, data: {kind, name, path, line}}` (`SPEC-EV-02`). |
| `_parse_dotenv_line` | `helper` | 6 | 1 | 12 | Extract valid identifier key name from a non-comment `KEY=VALUE` or `export KEY=VALUE` line, discarding value (`SPEC-EV-02`). |
| `_parse_dotenv_file` | `helper` | 4 | 2 | 16 | Read `.env*` file as UTF-8, emit `declared` name-only facts, or record `OSError`/`UnicodeDecodeError` in `unchecked`; return `1` on success else `0` (`SPEC-EV-02`, `SPEC-EV-03`). |
| `_is_os_environ_attr` | `helper` | 4 | 0 | 8 | Return `True` if AST node is `os.environ` (`ast.Attribute` on `ast.Name("os")`) (`SPEC-EV-02`). |
| `_is_os_getenv_call` | `helper` | 4 | 0 | 8 | Return `True` if AST callee is `os.getenv` (`SPEC-EV-02`). |
| `_is_os_environ_method_call` | `helper` | 3 | 0 | 7 | Return `True` if AST callee is `os.environ.get` or `os.environ.pop` (`SPEC-EV-02`). |
| `_extract_string_literal` | `helper` | 4 | 1 | 6 | Return non-empty `str` from an `ast.Constant` node, else `None` (`SPEC-EV-02`). |
| `_extract_call_key_arg` | `helper` | 4 | 2 | 10 | Extract string-literal env key from positional `args[0]` or keyword `key=...` of an `ast.Call` (`SPEC-EV-02`). |
| `_extract_call_env_name` | `helper` | 3 | 1 | 6 | Dispatch `os.getenv` / `os.environ.get` / `os.environ.pop` calls to `_extract_call_key_arg` (`SPEC-EV-02`). |
| `_extract_node_env_ref` | `helper` | 5 | 1 | 11 | Extract `(name, lineno)` from an `ast.Call` or `ast.Subscript` (`os.environ["KEY"]`) node (`SPEC-EV-02`). |
| `_extract_refs_from_tree` | `helper` | 3 | 2 | 9 | Walk `ast.walk(tree)` and return sorted unique `(name, lineno)` env references (`SPEC-EV-02`). |
| `_parse_python_file` | `helper` | 3 | 1 | 14 | Read `.py` via `read_bytes()`, `ast.parse(..., filename=posix_path)` catching `(OSError, SyntaxError, ValueError)`, append `referenced` facts or `unchecked`; return `1` on success else `0` (`SPEC-EV-02`, `SPEC-EV-03`). |
| `_process_file_fact` | `helper` | 5 | 1 | 16 | Route one `files` fact: skip symlinks, parse `.env*`, parse `.py`, disclose `NON_PY_CODE_EXTS` as `no_env_provider:<ext>`, ignore other files; return `(succeeded_delta, declared_file_delta)` (`SPEC-EV-01`..`SPEC-EV-03`). |
| `_determine_status` | `helper` | 3 | 1 | 7 | Return `"ok"`, `"unavailable"`, or `"partial"` from `(succeeded_files, unchecked)` (`SPEC-EV-03`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 5 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-EV-04`). |
| `_trim_pack_to_budget` | `helper` | 4 | 2 | 8 | Deterministically pop tail entries from `unique_referenced_keys` first, then `unique_declared_keys`, until `_pack_byte_size(pack) <= max_bytes` (`SPEC-EV-04`). |
| `_build_pack` | `helper` | 3 | 2 | 20 | Compute exact totals and sorted top-10 `unique_declared_keys` / `unique_referenced_keys`, then run `_trim_pack_to_budget` (`SPEC-EV-04`). |

## 4. Detailed Contracts

### 4.1 `collect_env_vars(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]`
- **Inputs**:
  - `repo_root`: existing directory path (`str` or `Path`). Invalid type, empty/whitespace string, missing path, or non-directory raises `ValueError`.
  - `files_envelope`: read-only v3 `files` Type envelope (`type == "files"`, `facts` list of canonical file facts).
- **Output Envelope**:
  ```json
  {
    "type": "env_vars",
    "status": "ok | partial | unavailable",
    "provider": "python.ast+dotenv",
    "unchecked": [{"item": "<posix_path>", "reason": "<reason>"}],
    "pack": {
      "declared_files_count": 0,
      "declared_keys_count": 0,
      "referenced_keys_count": 0,
      "unique_declared_keys": [],
      "unique_referenced_keys": []
    },
    "facts": [
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "kind": "declared | referenced",
          "name": "<ENV_VAR_NAME>",
          "path": "<posix_path>",
          "line": 1
        }
      }
    ]
  }
  ```

## 5. Non-Goals & Boundary Guarantees
- Pure Python 3.11+ stdlib only (`ast`, `hashlib`, `json`, `pathlib`).
- Zero filesystem walking and zero mutation of `files_envelope`.
- NEVER stores or outputs `.env*` secret values (names only).
- NEVER regex-parses non-Python code files (`no_env_provider:<ext>` in `unchecked`).
- NEVER emits missing-env, unused-env, or blocker verdicts (reserved for `Zhiyienv`).
