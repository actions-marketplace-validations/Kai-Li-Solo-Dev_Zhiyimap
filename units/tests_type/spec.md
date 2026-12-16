# Unit Spec: `tests_type` (v3.0 — KP1)

- **Unit**: `tests_type` (Layer 1 — Domain Type #5 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/tests_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope (Layer 1 #1) and `symbols` envelope (Layer 1 #2) read-only; zero filesystem I/O
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Build a deterministic inventory of test files and declared test cases purely from the upstream `files` and `symbols` envelopes without re-walking the filesystem or regex-parsing non-Python test files.

## Numbered Requirements
- **SPEC-TT-01 (Top-Down Read-Only Consumption & Envelope)**: `collect_tests(files_envelope: dict[str, object], symbols_envelope: dict[str, object]) -> dict[str, object]` MUST validate both inputs (`files_envelope["type"] == "files"`, `symbols_envelope["type"] == "symbols"`), never mutate either input, perform zero filesystem I/O, and return a valid v3 Type envelope with `type == "tests"` and `provider == "top_down:files+symbols"`.
- **SPEC-TT-02 (Deterministic Test File & Test Case Classification)**: Identify non-symlink test files from `files_envelope["facts"]` when: (a) basename is not `__init__.py` or `conftest.py` and matches `test_*.py`, `*_test.<ext>`, `*.test.<ext>`, or `*.spec.<ext>`, OR (b) a `.py` file resides under a `tests` or `test` directory segment (excluding `__init__.py` and `conftest.py`). For each Python test file, extract matching test symbols from `symbols_envelope["facts"]` on that `path` where `kind in {"function", "async_function", "method", "async_method"}` and `name.startswith("test_")`. Emit one `test_file` fact (`fact_id = sha1(f"file:{path}")[:12]`, `data = {"kind": "test_file", "path": path, "ext": ext, "test_case_count": count}`) per test file and one `test_case` fact (`fact_id = sha1(f"case:{path}:{qualname}")[:12]`, `data = {"kind": "test_case", "path": path, "name": name, "qualname": qualname, "line": line}`) per test case, sorted deterministically by `(path, kind, line_or_0, qualname_or_empty)`. All `fact_id` values are lowercase UTF-8 `sha1[:12]` (unprefixed, colon-free).
- **SPEC-TT-03 (Honest `unchecked` Disclosure & Status)**: Non-Python test files (ext != `.py`) MUST NOT be regex-parsed; emit their `test_file` fact with `test_case_count: 0` and record `{"item": path, "reason": "no_test_symbol_provider:<ext>"}` in `unchecked`. Set `status = "partial"` when `len(unchecked) > 0`, otherwise `"ok"`.
- **SPEC-TT-04 (Bounded Self-Controlled `pack`)**: `pack` MUST obey `K <= 10` per list field and `<= 4096` bytes compact UTF-8 JSON (with deterministic tail backoff on `top_test_files` if needed), containing exact totals: `total_test_files`, `total_test_cases`, and `top_test_files` (top `<= 10` `[posix_path, test_case_count]` sorted by `(-test_case_count, posix_path)`).

## Boundaries & Non-Goals
- Zero filesystem I/O, zero `pytest` execution, zero coverage or pass/fail verdicts.
- Pure Python 3.11+ stdlib only.
