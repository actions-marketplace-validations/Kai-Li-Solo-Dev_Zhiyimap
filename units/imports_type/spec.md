# Unit Spec: `imports_type` (v3.0 — KP1)

- **Unit**: `imports_type` (Layer 1 — Domain Type #3 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/imports_type.py`
- **Language**: Python 3.11+ (stdlib only: `ast`, `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope read-only (Layer 1 #1)
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Extract deterministic forward import edges from `.py` files listed in the upstream `files` envelope using Python's stdlib `ast` (compatible with `catalog_query_core.find_importers`), and honestly disclose non-Python source files or syntax/read failures in `unchecked` without regex guessing.

## Numbered Requirements
- **SPEC-IT-01 (Top-Down Read-Only Consumption & Envelope)**: `collect_imports(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]` MUST consume `files_envelope["facts"]` read-only (never re-walk filesystem, never mutate `files_envelope`), validate `repo_root` and `files_envelope` (`type == "files"`), and return a valid v3 Type envelope with `type == "imports"` and `provider == "python.ast"`.
- **SPEC-IT-02 (Canonical Forward Edge Facts Compatible with `find_importers`)**: For each non-symlink `.py` file, parse with `ast.parse` and extract unique sorted imported module targets from `ast.Import` (`alias.name`) and `ast.ImportFrom` (`"." * node.level + (node.module or "")`). Emit one fact per `(source_path, target)` edge: `{"fact_id": "<sha1_12_of_path_arrow_target>", "source_ref": "<posix_path>", "data": {"path": "<posix_path>", "target": "<module_target>", "kind": "import" | "from_import", "line": <int>}}`, sorted deterministically by `(path, target)`. `fact_id` is lowercase UTF-8 `sha1[:12]` (unprefixed, colon-free). Note: `data["target"]` matches `catalog_query_core.find_importers` directly.
- **SPEC-IT-03 (Zero Regex Guessing & Honest `unchecked` Disclosure)**: Non-symlink files with non-Python code extensions (`.c`, `.h`, `.cc`, `.cpp`, `.hpp`, `.cu`, `.cuh`, `.rs`, `.go`, `.js`, `.ts`, `.tsx`, `.jsx`, `.cs`, `.java`, `.gd`, `.glsl`, `.hlsl`) MUST NOT be regex-parsed; record each as `{"item": "<posix_path>", "reason": "no_language_provider:<ext>"}` in `unchecked`. SyntaxError or OSError on a `.py` file MUST be recorded in `unchecked` without crashing. Set `status = "unavailable"` if zero `.py` files succeeded and `len(unchecked) > 0`; `"partial"` if `len(unchecked) > 0` otherwise; `"ok"` if `len(unchecked) == 0`.
- **SPEC-IT-04 (Bounded Self-Controlled `pack`)**: `pack` MUST obey `K <= 10` per list field and `<= 4096` bytes compact UTF-8 JSON (with deterministic tail backoff on `top_fan_out` then `top_fan_in`), containing exact totals: `total_edges`, `parsed_files`, `unique_targets`, `top_fan_in` (top `<= 10` `[target, importer_count]` sorted by `(-importer_count, target)`), and `top_fan_out` (top `<= 10` `[posix_path, edge_count]` sorted by `(-edge_count, posix_path)`).

## Boundaries & Non-Goals
- Pure Python 3.11+ stdlib only; zero regex guessing for C `#include` or non-Python imports.
- Does NOT emit unreferenced-module or dead-code conclusions.
