# Unit Spec: `build_config_type` (v3.0 — KP1)

- **Unit**: `build_config_type` (Layer 1 — Domain Type #9 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/build_config_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`, `tomllib`)
- **Dependencies**: Consumes `files` envelope (Layer 1 #1) read-only
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Extract deterministic build systems, manifest dependencies, and CLI/`__main__` entrypoints from structured manifest files (`pyproject.toml`, `package.json`, `Cargo.toml`) via Python stdlib parsers (`tomllib`, `json`), while honestly disclosing unstructured build files (`CMakeLists.txt`, `Makefile`, etc.) in `unchecked` without regex guessing.

## Numbered Requirements
- **SPEC-BC-01 (Top-Down Read-Only Consumption & Envelope)**: `collect_build_config(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]` MUST validate `repo_root` (existing directory, else `ValueError`) and `files_envelope` (`type == "files"`), never re-walk the filesystem, never mutate `files_envelope`, and return a valid v3 Type envelope with `type == "build_config"` and `provider == "stdlib:tomllib+json"`.
- **SPEC-BC-02 (Structured Manifest & Entrypoint Extraction)**: From non-symlink entries in `files_envelope["facts"]`:
  1. Parse `pyproject.toml` with `tomllib.loads` (emitting `manifest` fact with `system: "python"`, `name`, `version`, `build_backend`; `dependency` facts for `project.dependencies` and `project.optional-dependencies`; `entrypoint` facts for `project.scripts`).
  2. Parse `package.json` with `json.loads` (emitting `manifest` fact with `system: "node"`, `name`, `version`; `dependency` facts for `dependencies` and `devDependencies` keys; `entrypoint` facts for `bin` entries).
  3. Parse `Cargo.toml` with `tomllib.loads` (emitting `manifest` fact with `system: "rust"`, `name`, `version`; `dependency` facts for `dependencies` and `dev-dependencies` keys).
  4. Record any `__main__.py` file as an `entrypoint` fact (`entrypoint_kind: "python_main"`).
  Sort all facts deterministically by `(kind, path, name)`. All `fact_id` values are lowercase UTF-8 `sha1[:12]` (unprefixed, colon-free).
- **SPEC-BC-03 (Zero Regex Guessing & Honest `unchecked` Disclosure)**: Non-symlink unstructured build/project files (`CMakeLists.txt`, `Makefile`, `GNUmakefile`, `go.mod`, `build.gradle`, `pom.xml`, `project.godot`, `setup.cfg`, or extensions `.csproj`, `.sln`, `.uproject`) MUST NOT be regex-parsed; emit a `build_file` fact (`{"kind": "build_file", "path": path, "system": system}`) AND record `{"item": path, "reason": "no_build_parser:<system>"}` in `unchecked`. Malformed or unreadable `pyproject.toml`/`package.json`/`Cargo.toml` MUST NOT crash—record in `unchecked`. Set `status = "unavailable"` if zero manifests/entrypoints parsed and `len(unchecked) > 0`; `"partial"` if `len(unchecked) > 0` otherwise; `"ok"` if `len(unchecked) == 0`.
- **SPEC-BC-04 (Bounded Self-Controlled `pack`)**: `pack` MUST obey `K <= 10` per list field and `<= 4096` bytes compact UTF-8 JSON (with deterministic tail backoff on `sample_dependencies` then `sample_entrypoints` then `detected_systems` if needed), containing: `detected_systems` (`<= 10` sorted unique), `manifests_count`, `dependencies_count`, `entrypoints_count`, `sample_dependencies` (`<= 10` sorted unique names), `sample_entrypoints` (`<= 10` sorted strings).

## Boundaries & Non-Goals
- Pure Python 3.11+ stdlib only; zero regex parsing of Makefile/CMake/Gradle/Go/C# build files.
- Zero outdated/vulnerability/license conclusions.
