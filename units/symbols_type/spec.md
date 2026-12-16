# Unit Spec: `symbols_type` (v3.0 — KP1)

- **Unit**: `symbols_type` (Layer 1 — Domain Type #2 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/symbols_type.py`
- **Language**: Python 3.11+ (stdlib only: `ast`, `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope read-only (Layer 1 #1)
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Extract top-level and class-level symbol declarations (`class`, `def`, `async def`) using Python's stdlib `ast` from `.py` files listed in the upstream `files` envelope, and honestly disclose non-Python source files or syntax/read failures in `unchecked` without any regex guessing.

## Numbered Requirements
- **SPEC-ST-01 (Top-Down Read-Only Consumption & Envelope)**: `collect_symbols(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]` MUST consume `files_envelope["facts"]` read-only (never re-walk the filesystem, never mutate `files_envelope`), validate `repo_root` and `files_envelope` (`type == "files"`), and return a valid v3 Type envelope with `type == "symbols"` and `provider == "python.ast"`.
- **SPEC-ST-02 (Python AST Symbol Extraction)**: For each non-symlink `.py` file in `files_envelope["facts"]`, parse with `ast.parse` and emit one fact per top-level `ClassDef`, `FunctionDef`, `AsyncFunctionDef`, and direct class method (`ClassDef` child `FunctionDef`/`AsyncFunctionDef`). Each fact MUST be `{"fact_id": "<sha1_12_of_path_colon_qualname_colon_line>", "source_ref": "<posix_path>", "data": {"path": "<posix_path>", "name": "<symbol_name>", "qualname": "<qualname>", "kind": "class" | "function" | "async_function" | "method" | "async_method", "line": <int>, "args": [<arg_names>]}}`, sorted deterministically by `(path, line, qualname)`. `fact_id` is lowercase UTF-8 `sha1[:12]` (unprefixed, colon-free).
- **SPEC-ST-03 (Zero Regex Guessing & Honest `unchecked` Disclosure)**: Non-symlink files with non-Python code extensions (`.c`, `.h`, `.cc`, `.cpp`, `.hpp`, `.cu`, `.cuh`, `.rs`, `.go`, `.js`, `.ts`, `.tsx`, `.jsx`, `.cs`, `.java`, `.gd`, `.glsl`, `.hlsl`) MUST NOT be regex-parsed; record each as `{"item": "<posix_path>", "reason": "no_language_provider:<ext>"}` in `unchecked`. SyntaxError or OSError on a `.py` file MUST NOT crash the scan—record `{"item": "<posix_path>", "reason": "<error_summary>"}` in `unchecked`. Set `status = "unavailable"` if `len(facts) == 0` and `len(unchecked) > 0` and zero `.py` files succeeded; `"partial"` if `len(unchecked) > 0` otherwise; `"ok"` if `len(unchecked) == 0`.
- **SPEC-ST-04 (Bounded Self-Controlled `pack`)**: `pack` MUST obey `K <= 10` per list field and `<= 4096` bytes compact UTF-8 JSON (with deterministic tail backoff on `top_files` if needed), containing exact totals: `total_symbols`, `parsed_files`, `classes_count`, `functions_count`, `methods_count`, and `top_files` (top `<= 10` `[posix_path, symbol_count]` sorted by `(-symbol_count, posix_path)`).

## Boundaries & Non-Goals
- Pure Python 3.11+ stdlib only; zero regex guessing for non-Python languages.
- Does NOT re-walk the filesystem or emit unused/dead-code conclusions.
