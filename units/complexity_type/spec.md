# Unit Spec: `complexity_type` (v3.0 — KP1)

- **Unit**: `complexity_type` (Layer 1 — Domain Type #4 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/complexity_type.py`
- **Language**: Python 3.11+ (stdlib only: `ast`, `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope read-only (Layer 1 #1)
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Compute raw deterministic per-function cyclomatic complexity (`cc`), maximum nesting depth (`nesting`), and line count (`lines`) from `.py` files listed in the upstream `files` envelope using Python's stdlib `ast`, without emitting any risk/severity verdicts, and honestly disclose non-Python source files or parse failures in `unchecked`.

## Numbered Requirements
- **SPEC-CT-01 (Top-Down Read-Only Consumption & Envelope)**: `collect_complexity(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]` MUST consume `files_envelope["facts"]` read-only (never re-walk filesystem, never mutate `files_envelope`), validate `repo_root` and `files_envelope` (`type == "files"`), and return a valid v3 Type envelope with `type == "complexity"` and `provider == "python.ast"`.
- **SPEC-CT-02 (Raw Per-Function Metrics)**: For each non-symlink `.py` file, parse with `ast.parse` and inspect every top-level `FunctionDef`/`AsyncFunctionDef` and direct `ClassDef` method (`FunctionDef`/`AsyncFunctionDef`). Compute deterministic `cc` (1 + branch count: `If`, `For`, `AsyncFor`, `While`, `ExceptHandler`, `With`, `AsyncWith`, `IfExp`, `comprehension` `if`s, `MatchCase`, and `BoolOp` `len(values) - 1`), `nesting` (max depth of nested control blocks inside the function body), and `lines` (`end_lineno - lineno + 1`). Emit `{"fact_id": "<sha1_12_of_path_colon_qualname_colon_line>", "source_ref": "<posix_path>", "data": {"path": "<posix_path>", "qualname": "<qualname>", "line": <int>, "cc": <int>, "nesting": <int>, "lines": <int>}}`, sorted deterministically by `(-cc, -lines, path, qualname)`. `fact_id` is lowercase UTF-8 `sha1[:12]` (unprefixed, colon-free).
- **SPEC-CT-03 (Zero Regex Guessing & Honest `unchecked` Disclosure)**: Non-symlink files with non-Python code extensions (`.c`, `.h`, `.cc`, `.cpp`, `.hpp`, `.cu`, `.cuh`, `.rs`, `.go`, `.js`, `.ts`, `.tsx`, `.jsx`, `.cs`, `.java`, `.gd`, `.glsl`, `.hlsl`) MUST NOT be regex-parsed; record each as `{"item": "<posix_path>", "reason": "no_language_provider:<ext>"}` in `unchecked`. SyntaxError or OSError on a `.py` file MUST be recorded in `unchecked` without crashing. Set `status = "unavailable"` if zero `.py` files succeeded and `len(unchecked) > 0`; `"partial"` if `len(unchecked) > 0` otherwise; `"ok"` if `len(unchecked) == 0`.
- **SPEC-CT-04 (Bounded Self-Controlled `pack`)**: `pack` MUST obey `K <= 10` per list field and `<= 4096` bytes compact UTF-8 JSON (with deterministic tail backoff on `top_cc`), containing exact totals: `total_functions`, `parsed_files`, `max_cc`, `max_nesting`, `max_lines`, and `top_cc` (top `<= 10` `[posix_path, qualname, cc, lines]` sorted by `(-cc, -lines, posix_path, qualname)`). Zero risk/severity labels.

## Boundaries & Non-Goals
- Pure Python 3.11+ stdlib only; zero regex guessing for non-Python languages.
- Does NOT emit severity tiers, risk judgments, or hotspot-vs-churn conclusions.
