# Unit Spec: `env_vars_type` (v3.0 — KP1)

- **Unit**: `env_vars_type` (Layer 1 — Domain Type #8 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/env_vars_type.py`
- **Language**: Python 3.11+ (stdlib only: `ast`, `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope (Layer 1 #1) read-only
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Collect objective environment variable **names** declared in `.env*` files and referenced in Python code via `ast` (`os.getenv`, `os.environ.get`, `os.environ[...]`) without ever storing secret values, without regex-guessing non-Python code files, and without emitting missing-env blocker verdicts (which belong to `Zhiyienv`).

## Numbered Requirements
- **SPEC-EV-01 (Top-Down Read-Only Consumption & Envelope)**: `collect_env_vars(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]` MUST validate `repo_root` (existing directory, else `ValueError`) and `files_envelope` (`type == "files"`), never re-walk the filesystem, never mutate `files_envelope`, and return a valid v3 Type envelope with `type == "env_vars"` and `provider == "python.ast+dotenv"`.
- **SPEC-EV-02 (Dotenv Declaration & Python AST Reference Extraction — Names Only)**:
  1. For each non-symlink file in `files_envelope["facts"]` whose basename is `.env` or starts with `.env.` (e.g., `.env.example`, `.env.local`), parse non-comment `KEY=VALUE` (or `export KEY=VALUE`) lines and emit a `declared` fact with **only the variable name** (NEVER store values): `fact_id = sha1(f"declared:{name}:{path}:{line}")[:12]`, `source_ref = path`, `data = {"kind": "declared", "name": name, "path": path, "line": line}`.
  2. For each non-symlink `.py` file in `files_envelope["facts"]`, read bytes (`read_bytes()`) and parse with `ast.parse` (catching `(OSError, SyntaxError, ValueError)`). Extract string-literal key arguments from `os.getenv("KEY", ...)`, `os.environ.get("KEY", ...)`, `os.environ.pop("KEY", ...)`, and `os.environ["KEY"]` subscript accesses, emitting `referenced` facts: `fact_id = sha1(f"referenced:{name}:{path}:{line}")[:12]`, `source_ref = path`, `data = {"kind": "referenced", "name": name, "path": path, "line": line}`.
  Sort all facts deterministically by `(name, kind, path, line)`. All `fact_id` values are lowercase UTF-8 `sha1[:12]` (unprefixed, colon-free).
- **SPEC-EV-03 (Zero Regex Guessing & Honest `unchecked` Disclosure)**: Non-symlink files with non-Python code extensions (`.c`, `.h`, `.cc`, `.cpp`, `.hpp`, `.cu`, `.cuh`, `.rs`, `.go`, `.js`, `.ts`, `.tsx`, `.jsx`, `.cs`, `.java`, `.gd`, `.glsl`, `.hlsl`) MUST NOT be regex-parsed; record `{"item": path, "reason": "no_env_provider:<ext>"}` in `unchecked`. Unreadable `.env*` or `.py` parse failures MUST be recorded in `unchecked` without crashing. Set `status = "unavailable"` if zero files succeeded and `len(unchecked) > 0`; `"partial"` if `len(unchecked) > 0` otherwise; `"ok"` if `len(unchecked) == 0`.
- **SPEC-EV-04 (Bounded Self-Controlled `pack`)**: `pack` MUST obey `K <= 10` per list field and `<= 4096` bytes compact UTF-8 JSON (with deterministic tail backoff on `unique_referenced_keys` then `unique_declared_keys` if needed), containing: `declared_files_count`, `declared_keys_count`, `referenced_keys_count`, `unique_declared_keys` (`<= 10` sorted unique names), `unique_referenced_keys` (`<= 10` sorted unique names). Zero secret values and zero missing-env/blocker verdicts.

## Boundaries & Non-Goals
- NEVER stores or outputs `.env` values (names only).
- NEVER emits missing-env, unused-env, or blocker verdicts (reserved for `Zhiyienv`).
- Pure Python 3.11+ stdlib only; zero regex guessing for non-Python code.
