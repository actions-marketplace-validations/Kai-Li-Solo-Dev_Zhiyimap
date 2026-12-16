# Unit Design: `complexity_type` (v3.0 — KP2a)

- **Unit**: `complexity_type` (Layer 1 — Domain Type #4 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/complexity_type.py`
- **Language**: Python 3.11+ (stdlib only: `ast`, `hashlib`, `json`, `pathlib`, `typing`)
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-CT-01`, `SPEC-CT-02`, `SPEC-CT-03`, `SPEC-CT-04`

## 1. Module Constants

- `TYPE_ID: str = "complexity"`
- `PROVIDER: str = "python.ast"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `NON_PYTHON_CODE_EXTS: frozenset[str] = frozenset({".c", ".h", ".cc", ".cpp", ".hpp", ".cu", ".cuh", ".rs", ".go", ".js", ".ts", ".tsx", ".jsx", ".cs", ".java", ".gd", ".glsl", ".hlsl"})`
- `FUNC_NODES: tuple[type[ast.AST], ...] = (ast.FunctionDef, ast.AsyncFunctionDef)`
- `SKIP_SCOPE_NODES: tuple[type[ast.AST], ...] = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)`
- `BRANCH_NODES: tuple[type[ast.AST], ...] = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp, ast.MatchCase)`
- `NESTING_NODES: tuple[type[ast.AST], ...] = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar, ast.With, ast.AsyncWith, ast.Match)`

## 2. Pinned KP2a Invariants

### 2.1 Top-Down Read-Only Consumption (`SPEC-CT-01`)
- `collect_complexity(repo_root, files_envelope)` MUST NEVER walk the filesystem (`os.walk`, `Path.rglob`, `Path.glob`, `os.scandir`). It reads ONLY files enumerated in `files_envelope["facts"]`.
- `files_envelope` and all nested dicts/lists inside it MUST NEVER be mutated.
- Validation fails closed with `ValueError` when:
  - `repo_root` is not a `str` or `Path`, is empty/whitespace, or does not point to an existing directory;
  - `files_envelope` is not a `dict`, `files_envelope.get("type") != "files"`, or `files_envelope.get("facts")` is not a `list`;
  - any entry in `files_envelope["facts"]` is not a `dict` with a `dict` `"data"` containing a non-empty `str` `"path"`.

### 2.2 Function Scope & Zero Double-Counting (`SPEC-CT-02`)
- Inspected functions per parsed `.py` module (`tree.body`):
  1. Top-level `ast.FunctionDef` and `ast.AsyncFunctionDef`: `qualname = node.name`.
  2. Direct `ast.ClassDef` methods (`ast.FunctionDef` / `ast.AsyncFunctionDef` directly in `class_node.body` for top-level `ClassDef`): `qualname = f"{class_node.name}.{method_node.name}"`.
- Nested functions (defined inside another function or inside a nested class) and nested classes are NOT emitted as separate facts.
- **No Double-Counting Invariant**: Both `_compute_cc` and `_compute_nesting` MUST NOT descend into any nested `ast.FunctionDef`, `ast.AsyncFunctionDef`, or `ast.ClassDef` inside a function's body. Branches and control blocks inside an inner helper function never inflate the enclosing function's `cc` or `nesting`.

### 2.3 Deterministic Metric Formulas (`SPEC-CT-02`)
- **Cyclomatic Complexity (`cc`)**:
  - Starts at `1` per function.
  - Adds `_node_branch_delta(node)` for every AST node reachable from `func_node.body` without crossing `SKIP_SCOPE_NODES`:
    - `+1` for each `ast.If` (including `elif`, represented as `ast.If` in `orelse`), `ast.For`, `ast.AsyncFor`, `ast.While`, `ast.ExceptHandler`, `ast.With`, `ast.AsyncWith`, `ast.IfExp`, `ast.MatchCase`.
    - `+len(node.ifs)` for each `ast.comprehension` (each `if` filter clause).
    - `+max(0, len(node.values) - 1)` for each `ast.BoolOp` (`and` / `or` operand count minus 1).
- **Maximum Nesting Depth (`nesting`)**:
  - Starts at `0` for `func_node.body`.
  - Each control-block node in `NESTING_NODES` (`If`, `For`, `AsyncFor`, `While`, `Try`, `TryStar`, `With`, `AsyncWith`, `Match`) increments depth by `+1` for its child blocks (`body`, `orelse`, `finalbody`, `handlers[*].body`, `cases[*].body`).
  - **Flat `elif` rule**: When `isinstance(stmt, ast.If)` and `len(stmt.orelse) == 1 and isinstance(stmt.orelse[0], ast.If)`, the `elif` branch stays at the same `depth` as its parent `if` (not `depth + 1`).
  - A function with no control blocks has `nesting == 0`.
- **Line Count (`lines`)**:
  - `max(1, (node.end_lineno or node.lineno) - node.lineno + 1)`.
- **Canonical `fact_id` Formula**:
  ```python
  hashlib.sha1(f"{posix_path}:{qualname}".encode("utf-8")).hexdigest()[:12]
  ```
  - Deterministic 12-character lowercase hexadecimal string, strictly unprefixed and colon-free, so downstream citations resolve to `[complexity:<sha1_12>]`.
- **Fact Ordering**:
  - `facts` sorted deterministically by `(-data["cc"], -data["lines"], data["path"], data["qualname"])`.

### 2.4 Zero Regex Guessing, Symlink Skipping & `unchecked` Status (`SPEC-CT-03`)
- Entries with `is_symlink == True` are skipped (neither parsed nor recorded in `unchecked`).
- Non-symlink `.py` files are read as UTF-8 and parsed via `ast.parse(source, filename=posix_path)`:
  - On `OSError`, `SyntaxError`, or `UnicodeDecodeError`, record `{"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"}` in `unchecked` without crashing, and do not increment `parsed_files`.
  - On success, increment `parsed_files` by `1` and append extracted function facts.
- Non-symlink files whose lowercase `ext` is in `NON_PYTHON_CODE_EXTS` are NEVER regex-parsed; each is recorded as `{"item": posix_path, "reason": f"no_language_provider:{ext}"}` in `unchecked`.
- Non-symlink files with any other extension (e.g., `.md`, `.json`, `.txt`, `.toml`, `""`) are ignored (neither facts nor `unchecked`).
- `unchecked` is sorted deterministically by `(entry["item"], entry["reason"])`.
- **Status Rule**:
  - `"ok"` if `len(unchecked) == 0`;
  - `"unavailable"` if `parsed_files == 0` and `len(unchecked) > 0`;
  - `"partial"` if `parsed_files > 0` and `len(unchecked) > 0`.

### 2.5 Bounded `pack` Serialization & Deterministic Backoff (`SPEC-CT-04`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals (`total_functions`, `parsed_files`, `max_cc`, `max_nesting`, `max_lines`) are computed once from all `facts` and never altered (all `0` when `facts` is empty).
- `top_cc` holds up to `PACK_TOP_K` (`10`) items `[posix_path, qualname, cc, lines]` taken in order from `facts` (sorted by `(-cc, -lines, posix_path, qualname)`).
- If compact UTF-8 JSON exceeds `4096` bytes, `_trim_pack_to_budget` pops tail entries from `top_cc` until `len(serialized) <= 4096` bytes.
- Zero risk/severity verdicts or tier labels anywhere in `pack` or `facts`.

## 3. Function Decomposition (Locked in `function_lock.json`)

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_complexity` | `public` | 3 | 1 | 22 | Entrypoint orchestrating validation, read-only iteration over `files_envelope["facts"]`, deterministic sorting, status, `pack` build, and canonical v3 envelope return (`SPEC-CT-01`..`SPEC-CT-04`). |
| `_resolve_repo_root` | `helper` | 5 | 1 | 10 | Validate `repo_root` is a non-empty `str` or `Path` pointing to an existing directory; return resolved `Path` or raise `ValueError` (`SPEC-CT-01`). |
| `_validate_files_envelope` | `helper` | 4 | 1 | 10 | Validate `files_envelope` is a dict with `type == "files"` and `facts` is a list; return `facts` read-only or raise `ValueError` (`SPEC-CT-01`). |
| `_extract_file_entry` | `helper` | 5 | 1 | 10 | Validate one `files` fact entry and return `(posix_path, lowercase_ext, is_symlink)` (`SPEC-CT-01`). |
| `_resolve_file_path` | `helper` | 1 | 0 | 3 | Convert a normalized POSIX relative path into a `Path` under `root` (`SPEC-CT-01`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 3 | Compute `hashlib.sha1(f"{posix_path}:{qualname}".encode("utf-8")).hexdigest()[:12]` (`SPEC-CT-02`). |
| `_process_file_fact` | `helper` | 4 | 1 | 12 | Dispatch one `files` fact: skip symlinks, parse `.py`, record `NON_PYTHON_CODE_EXTS` in `unchecked`, ignore non-code files (`SPEC-CT-02`, `SPEC-CT-03`). |
| `_parse_python_file` | `helper` | 2 | 1 | 14 | Read UTF-8 `.py` file and `ast.parse`; record `OSError`/`SyntaxError`/`UnicodeDecodeError` in `unchecked` without crashing (`SPEC-CT-02`, `SPEC-CT-03`). |
| `_extract_module_functions` | `helper` | 5 | 2 | 12 | Extract top-level `FunctionDef`/`AsyncFunctionDef` and direct `ClassDef` methods from `tree.body` (`SPEC-CT-02`). |
| `_make_function_fact` | `helper` | 2 | 0 | 16 | Compute `cc`, `nesting`, and `lines` and assemble canonical `{fact_id, source_ref, data}` dict (`SPEC-CT-02`). |
| `_node_branch_delta` | `helper` | 4 | 1 | 10 | Compute cyclomatic complexity increment for a single AST node (`BRANCH_NODES`, `comprehension.ifs`, `BoolOp`) (`SPEC-CT-02`). |
| `_compute_cc` | `helper` | 3 | 2 | 12 | Iteratively sum `1 + _node_branch_delta` over `func_node.body` while skipping `SKIP_SCOPE_NODES` (`SPEC-CT-02`). |
| `_is_elif_orelse` | `helper` | 3 | 0 | 3 | Check whether an `ast.If.orelse` represents a chained `elif` (`SPEC-CT-02`). |
| `_child_control_blocks` | `helper` | 5 | 1 | 14 | Return `(child_stmts, child_depth)` pairs for a `NESTING_NODES` statement with flat `elif` depth (`SPEC-CT-02`). |
| `_compute_nesting` | `helper` | 3 | 2 | 11 | Recursively compute maximum nested control-block depth over a statement list, skipping nested functions/classes (`SPEC-CT-02`). |
| `_determine_status` | `helper` | 3 | 1 | 7 | Return `"ok"`, `"partial"`, or `"unavailable"` from `parsed_files` and `unchecked` (`SPEC-CT-03`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 4 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-CT-04`). |
| `_trim_pack_to_budget` | `helper` | 3 | 1 | 6 | Deterministically pop tail entries from `pack["top_cc"]` until `_pack_byte_size(pack) <= max_bytes` (`SPEC-CT-04`). |
| `_build_pack` | `helper` | 2 | 1 | 20 | Build exact `pack` totals and `top_cc` (`<= 10`) from sorted `facts`, then run `_trim_pack_to_budget` (`SPEC-CT-04`). |

## 4. Detailed Contract: `collect_complexity`

- **Signature**: `collect_complexity(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]`
- **Output Envelope**:
  ```json
  {
    "type": "complexity",
    "status": "ok | partial | unavailable",
    "provider": "python.ast",
    "unchecked": [
      {"item": "<posix_path>", "reason": "no_language_provider:<ext> | <ExcType>: <msg>"}
    ],
    "pack": {
      "total_functions": 0,
      "parsed_files": 0,
      "max_cc": 0,
      "max_nesting": 0,
      "max_lines": 0,
      "top_cc": [["<posix_path>", "<qualname>", 1, 3]]
    },
    "facts": [
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "path": "<posix_path>",
          "qualname": "<qualname>",
          "line": 1,
          "cc": 1,
          "nesting": 0,
          "lines": 3
        }
      }
    ]
  }
  ```

## 5. Non-Goals & Boundary Guarantees
- Pure Python 3.11+ stdlib only; zero third-party dependencies.
- Zero filesystem walking (`os.walk`/`rglob`/`glob`); strictly consumes `files_envelope` read-only.
- Zero regex guessing for non-Python languages.
- Zero risk, severity, grade, or hotspot conclusions.
