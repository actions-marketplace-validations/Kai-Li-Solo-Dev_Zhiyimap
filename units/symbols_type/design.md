# Unit Design: `symbols_type` (v3.0 — KP2a)

- **Unit**: `symbols_type` (Layer 1 — Domain Type #2 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/symbols_type.py`
- **Language**: Python 3.11+ (stdlib only: `ast`, `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope read-only (Layer 1 #1)
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-ST-01`, `SPEC-ST-02`, `SPEC-ST-03`, `SPEC-ST-04`

## 1. Module Constants

- `TYPE_ID: str = "symbols"`
- `PROVIDER: str = "python.ast"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `NON_PYTHON_CODE_EXTS: frozenset[str] = frozenset({".c", ".h", ".cc", ".cpp", ".hpp", ".cu", ".cuh", ".rs", ".go", ".js", ".ts", ".tsx", ".jsx", ".cs", ".java", ".gd", ".glsl", ".hlsl"})`

## 2. Pinned KP2a Invariants

### 2.1 Top-Down Read-Only Consumption (`SPEC-ST-01`)
- `collect_symbols(repo_root, files_envelope)` NEVER re-walks the filesystem (no `os.walk`, `Path.rglob`, `Path.glob`, or `Path.iterdir`) and NEVER mutates `files_envelope` or any nested list/dict inside it.
- `_resolve_repo_root` validates that `repo_root` is a non-empty, non-whitespace `str` or `Path` pointing to an existing directory; otherwise raises `ValueError`.
- `_validate_files_envelope` validates that `files_envelope` is a `dict` with `files_envelope.get("type") == "files"` and `isinstance(files_envelope.get("facts"), list)`; otherwise raises `ValueError`.
- Each element of `files_envelope["facts"]` is validated by `_extract_file_meta` to be a `dict` whose `"data"` value is a `dict` with a non-empty `str` `"path"`; malformed entries raise `ValueError`.

### 2.2 Python AST Symbol Extraction & Canonical `fact_id` (`SPEC-ST-02`)
- Only non-symlink entries (`bool(data.get("is_symlink", False))` is `False`) with lowercase extension `".py"` are parsed.
- Each `.py` file is read as raw bytes (`(root / posix_path).read_bytes()`) and parsed with `ast.parse(source, filename=posix_path)` so Python PEP 263 encoding declarations are respected natively without regex.
- Extraction scope from `tree.body`:
  - Top-level `ast.ClassDef`: `kind = "class"`, `name = node.name`, `qualname = node.name`, `line = node.lineno`, `args = []`.
  - Direct children of top-level `ast.ClassDef` (`child in node.body`):
    - `ast.FunctionDef`: `kind = "method"`, `name = child.name`, `qualname = f"{node.name}.{child.name}"`, `line = child.lineno`, `args = _extract_arg_names(child.args)`.
    - `ast.AsyncFunctionDef`: `kind = "async_method"`, `name = child.name`, `qualname = f"{node.name}.{child.name}"`, `line = child.lineno`, `args = _extract_arg_names(child.args)`.
  - Top-level `ast.FunctionDef`: `kind = "function"`, `name = node.name`, `qualname = node.name`, `line = node.lineno`, `args = _extract_arg_names(node.args)`.
  - Top-level `ast.AsyncFunctionDef`: `kind = "async_function"`, `name = node.name`, `qualname = node.name`, `line = node.lineno`, `args = _extract_arg_names(node.args)`.
  - Nested classes or nested functions inside functions are NOT extracted.
- Parameter name extraction (`_extract_arg_names`): plain `arg.arg` strings in signature order: `posonlyargs`, `args`, optional `vararg`, `kwonlyargs`, optional `kwarg`.
- Canonical `fact_id` formula (`_compute_fact_id`):
  ```python
  hashlib.sha1(f"{posix_path}:{qualname}".encode("utf-8")).hexdigest()[:12]
  ```
  Strictly 12 lowercase hexadecimal characters, unprefixed, and colon-free so downstream `[symbols:<sha1_12>]` citations resolve cleanly.
- Sorting:
  - `facts` sorted ascending by `(fact["data"]["path"], fact["data"]["line"], fact["data"]["qualname"])`.
  - `unchecked` sorted ascending by `(entry["item"], entry["reason"])`.

### 2.3 Zero Regex Guessing & Honest `unchecked` Disclosure (`SPEC-ST-03`)
- Symlink entries (`is_symlink is True`) are skipped regardless of extension (neither parsed nor recorded in `unchecked`).
- Non-symlink entries whose lowercase extension is in `NON_PYTHON_CODE_EXTS` are NEVER opened or regex-parsed; each is recorded in `unchecked` as:
  `{"item": posix_path, "reason": f"no_language_provider:{ext}"}`.
- Non-symlink entries with non-code extensions (e.g., `.md`, `.txt`, `.json`, `.toml`, `""`) are ignored (neither parsed nor recorded in `unchecked`).
- `.py` files raising `SyntaxError`, `OSError`, or `ValueError` (e.g., null bytes) do NOT crash the scan; each is recorded in `unchecked` as `{"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"}` and does not increment `parsed_files`.
- Status determination (`_resolve_status`):
  - `"ok"` when `len(unchecked) == 0`.
  - `"unavailable"` when `len(unchecked) > 0` and `len(facts) == 0` and `parsed_files == 0`.
  - `"partial"` when `len(unchecked) > 0` otherwise.

### 2.4 Bounded `pack` Serialization & Deterministic Byte-Budget Backoff (`SPEC-ST-04`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals preserved unconditionally:
  - `total_symbols`: `len(facts)`
  - `parsed_files`: count of `.py` files successfully parsed by `ast.parse` (including valid `.py` files with 0 symbols)
  - `classes_count`: count of facts with `kind == "class"`
  - `functions_count`: count of facts with `kind in ("function", "async_function")`
  - `methods_count`: count of facts with `kind in ("method", "async_method")`
- `top_files`: up to `PACK_TOP_K` (`10`) `[posix_path, symbol_count]` pairs for files with `symbol_count > 0`, sorted by `(-symbol_count, posix_path)`.
- If serialized `pack` exceeds `4096` bytes, `_trim_pack_to_budget` pops tail entries from `top_files` until `_pack_byte_size(pack) <= 4096` bytes while keeping all exact totals intact.

## 3. Function Decomposition (Locked in `function_lock.json`)

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_symbols` | `public` | 2 | 1 | 24 | Entrypoint orchestrating validation, read-only iteration over `files_envelope["facts"]`, deterministic sorting, status resolution, `pack` build, and v3 envelope return (`SPEC-ST-01`..`SPEC-ST-04`). |
| `_resolve_repo_root` | `helper` | 5 | 1 | 12 | Validate `repo_root` is a non-empty `str` or `Path` pointing to an existing directory; raise `ValueError` otherwise (`SPEC-ST-01`). |
| `_validate_files_envelope` | `helper` | 4 | 1 | 10 | Validate `files_envelope` is a `dict` with `type == "files"` and `facts` is a `list`; return `facts` read-only (`SPEC-ST-01`). |
| `_extract_file_meta` | `helper` | 4 | 1 | 14 | Validate a single file fact entry and extract `(posix_path, lowercase_ext, is_symlink)` without mutating input (`SPEC-ST-01`, `SPEC-ST-02`, `SPEC-ST-03`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 4 | Compute `hashlib.sha1(f"{posix_path}:{qualname}".encode("utf-8")).hexdigest()[:12]` (`SPEC-ST-02`). |
| `_extract_arg_names` | `helper` | 3 | 1 | 11 | Extract parameter names from `ast.arguments` in signature order (`posonlyargs`, `args`, `vararg`, `kwonlyargs`, `kwarg`) (`SPEC-ST-02`). |
| `_make_symbol_fact` | `helper` | 1 | 0 | 18 | Assemble canonical symbol fact dict `{fact_id, source_ref, data: {path, name, qualname, kind, line, args}}` (`SPEC-ST-02`). |
| `_extract_class_symbols` | `helper` | 4 | 2 | 16 | Emit fact for a top-level `ClassDef` and each direct `FunctionDef`/`AsyncFunctionDef` method in `cls_node.body` (`SPEC-ST-02`). |
| `_extract_module_symbols` | `helper` | 4 | 2 | 16 | Traverse `tree.body` to extract top-level classes, functions, async functions, and direct class methods (`SPEC-ST-02`). |
| `_parse_python_file` | `helper` | 2 | 1 | 12 | Read `.py` bytes and parse with `ast.parse`; return `(symbol_facts, None)` on success or `([], unchecked_entry)` on `OSError`/`SyntaxError`/`ValueError` (`SPEC-ST-02`, `SPEC-ST-03`). |
| `_process_file_entry` | `helper` | 5 | 2 | 18 | Route one file fact entry: skip symlinks, parse `.py`, disclose `NON_PYTHON_CODE_EXTS` in `unchecked`, ignore non-code files; return `1` if a `.py` file succeeded else `0` (`SPEC-ST-02`, `SPEC-ST-03`). |
| `_resolve_status` | `helper` | 4 | 1 | 8 | Compute `"ok"`, `"partial"`, or `"unavailable"` from `(facts_count, unchecked_count, parsed_files)` (`SPEC-ST-03`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 5 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-ST-04`). |
| `_trim_pack_to_budget` | `helper` | 3 | 1 | 6 | Deterministically pop tail entries from `pack["top_files"]` until `_pack_byte_size(pack) <= max_bytes` (`SPEC-ST-04`). |
| `_build_pack` | `helper` | 5 | 2 | 23 | Aggregate symbol counts and per-file counts from `facts`, build sorted `top_files` (`<= 10`), and apply `_trim_pack_to_budget` (`SPEC-ST-04`). |

## 4. Detailed Output Contract

```json
{
  "type": "symbols",
  "status": "ok | partial | unavailable",
  "provider": "python.ast",
  "unchecked": [
    {"item": "<posix_path>", "reason": "no_language_provider:<ext> | <ExcType>: <msg>"}
  ],
  "pack": {
    "total_symbols": 0,
    "parsed_files": 0,
    "classes_count": 0,
    "functions_count": 0,
    "methods_count": 0,
    "top_files": [["<posix_path>", 0]]
  },
  "facts": [
    {
      "fact_id": "<sha1_12>",
      "source_ref": "<posix_path>",
      "data": {
        "path": "<posix_path>",
        "name": "<symbol_name>",
        "qualname": "<qualname>",
        "kind": "class | function | async_function | method | async_method",
        "line": 1,
        "args": ["arg1"]
      }
    }
  ]
}
```

## 5. Non-Goals & Boundary Guarantees
- Pure Python 3.11+ stdlib only (`ast`, `hashlib`, `json`, `pathlib`); zero third-party packages.
- Zero regex guessing for non-Python languages.
- Never re-walks the filesystem, never mutates `files_envelope`, and never emits dead-code or unused-symbol conclusions.
