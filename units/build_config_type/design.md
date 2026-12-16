# Unit Design: `build_config_type` (v3.0 — KP2a)

- **Unit**: `build_config_type` (Layer 1 — Domain Type #9 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/build_config_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`, `tomllib`)
- **Dependencies**: Consumes `files` envelope read-only (Layer 1 #1)
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-BC-01`, `SPEC-BC-02`, `SPEC-BC-03`, `SPEC-BC-04`

## 1. Module Constants

- `TYPE_ID: str = "build_config"`
- `PROVIDER: str = "stdlib:tomllib+json"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `PACK_BACKOFF_FIELDS: tuple[str, ...] = ("sample_dependencies", "sample_entrypoints", "detected_systems")`
- `UNSTRUCTURED_BUILD_FILENAMES: dict[str, str]`:
  - `"CMakeLists.txt": "cmake"`
  - `"Makefile": "make"`
  - `"GNUmakefile": "make"`
  - `"go.mod": "go"`
  - `"build.gradle": "gradle"`
  - `"pom.xml": "maven"`
  - `"project.godot": "godot"`
  - `"setup.cfg": "python_setup_cfg"`
- `UNSTRUCTURED_BUILD_EXTS: dict[str, str]`:
  - `".csproj": "dotnet"`
  - `".sln": "dotnet"`
  - `".uproject": "unreal"`

## 2. Pinned KP2a Invariants

### 2.1 Strict Read-Only Consumption of `files_envelope` (`SPEC-BC-01`)
- `collect_build_config(repo_root, files_envelope)` NEVER walks the filesystem (`os.walk`, `Path.glob`, `Path.rglob`, `os.listdir`) and NEVER mutates `files_envelope` or any nested list/dict within it.
- Validation fails closed with `ValueError` when:
  - `repo_root` is not a non-empty `str` or `Path`, or does not resolve to an existing directory.
  - `files_envelope` is not a `dict`, `files_envelope.get("type") != "files"`, or `files_envelope.get("facts")` is not a `list`.
  - Any element in `files_envelope["facts"]` is not a `dict`, lacks a `dict` `data` field, or lacks a non-empty string `data["path"]`.
- Returned envelope has exact 6 keys: `type` (`"build_config"`), `status`, `provider` (`"stdlib:tomllib+json"`), `unchecked`, `pack`, `facts`.

### 2.2 Structured Manifest & Entrypoint Extraction (`SPEC-BC-02`)
- Symlink entries (`is_symlink is True`) are skipped without reading or recording in `unchecked`.
- Non-symlink entries are matched by basename (`posix_path.rsplit("/", 1)[-1]`) and lowercase `ext`:
  1. `pyproject.toml`: parsed via `tomllib.loads` (UTF-8):
     - `manifest` fact: `{"kind": "manifest", "path": posix_path, "name": project_name, "system": "python", "version": version, "build_backend": build_backend}`
     - `dependency` facts for `project.dependencies` (`group: "main"`) and each group in `project.optional-dependencies` (`group: f"optional:{extra}"`), extracting the base package name without regex via `_extract_pep508_name`: `{"kind": "dependency", "path": posix_path, "name": dep_name, "system": "python", "group": group, "spec": raw_spec}`
     - `entrypoint` facts for `project.scripts`: `{"kind": "entrypoint", "path": posix_path, "name": script_name, "system": "python", "entrypoint_kind": "console_script", "target": str(target)}`
  2. `package.json`: parsed via `json.loads` (UTF-8; top-level value must be a `dict`):
     - `manifest` fact: `{"kind": "manifest", "path": posix_path, "name": pkg_name, "system": "node", "version": version}`
     - `dependency` facts for `dependencies` (`group: "main"`) and `devDependencies` (`group: "dev"`) keys: `{"kind": "dependency", "path": posix_path, "name": dep_name, "system": "node", "group": group}`
     - `entrypoint` facts for `bin` entries (supporting both `str` using `pkg_name or "bin"` and `dict[str, str]`): `{"kind": "entrypoint", "path": posix_path, "name": bin_name, "system": "node", "entrypoint_kind": "node_bin", "target": str(target)}`
  3. `Cargo.toml`: parsed via `tomllib.loads` (UTF-8):
     - `manifest` fact: `{"kind": "manifest", "path": posix_path, "name": pkg_name, "system": "rust", "version": version}`
     - `dependency` facts for `dependencies` (`group: "main"`) and `dev-dependencies` (`group: "dev"`) keys: `{"kind": "dependency", "path": posix_path, "name": dep_name, "system": "rust", "group": group}`
  4. `__main__.py`: recorded directly without opening/parsing:
     - `entrypoint` fact: `{"kind": "entrypoint", "path": posix_path, "name": posix_path, "system": "python", "entrypoint_kind": "python_main"}`
- Canonical `fact_id` formula:
  ```python
  hashlib.sha1(f"{kind}|{path}|{name}".encode("utf-8")).hexdigest()[:12]
  ```
  - Lowercase 12-character hex string derived from UTF-8 bytes, strictly unprefixed and colon-free (`name` is `str(data.get("name", ""))`).
- Duplicate `fact_id` entries (e.g., same dependency listed in both main and optional/dev groups in one manifest) deduplicate deterministically keeping the first occurrence (`main` before `dev`/`optional`).
- `facts` are sorted ascending by `(data["kind"], data["path"], str(data.get("name", "")))`.

### 2.3 Zero Regex Guessing & Honest `unchecked` Disclosure (`SPEC-BC-03`)
- Non-symlink unstructured build files matching `UNSTRUCTURED_BUILD_FILENAMES` or `UNSTRUCTURED_BUILD_EXTS` are NEVER opened or regex-parsed; each emits:
  - Fact `data`: `{"kind": "build_file", "path": posix_path, "system": system}`
  - `unchecked` entry: `{"item": posix_path, "reason": f"no_build_parser:{system}"}`
- Malformed or unreadable `pyproject.toml`, `package.json`, or `Cargo.toml` (raising `OSError`, `UnicodeDecodeError`, `tomllib.TOMLDecodeError`, `json.JSONDecodeError`, or `ValueError` for non-object JSON root) MUST NOT crash; each is recorded in `unchecked` as `{"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"}` and does NOT increment `parsed_count`.
- `unchecked` is sorted ascending by `(entry["item"], entry["reason"])`.
- Status determination (`_determine_status`):
  - `"ok"` when `len(unchecked) == 0`.
  - `"unavailable"` when `len(unchecked) > 0` and `parsed_count == 0` (zero structured manifests or `__main__.py` entrypoints parsed).
  - `"partial"` when `len(unchecked) > 0` and `parsed_count > 0`.

### 2.4 Bounded `pack` Serialization & Deterministic Backoff (`SPEC-BC-04`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals (`manifests_count`, `dependencies_count`, `entrypoints_count`) are computed once from finalized `facts` and never altered.
- List fields in `pack` are capped at `PACK_TOP_K` (`10`) sorted unique items:
  - `detected_systems`: sorted unique `data["system"]` across all emitted facts (`<= 10`).
  - `sample_dependencies`: sorted unique `data["name"]` across `dependency` facts (`<= 10`).
  - `sample_entrypoints`: sorted unique `data["name"]` across `entrypoint` facts (`<= 10`).
- If serialized `pack` exceeds `4096` bytes, `_trim_pack_to_budget` pops tail entries deterministically in strict order: `sample_dependencies` first, then `sample_entrypoints`, then `detected_systems`, until `len(serialized) <= 4096` bytes.

## 3. Function Decomposition (Locked in `function_lock.json`)

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_build_config` | `public` | 2 | 1 | 22 | Entrypoint orchestrating validation, read-only iteration over `files_envelope["facts"]`, deterministic sorting, `pack` build, and v3 envelope return (`SPEC-BC-01`..`SPEC-BC-04`). |
| `_resolve_repo_root` | `helper` | 5 | 1 | 12 | Validate `repo_root` is a non-empty `str` or `Path` resolving to an existing directory; raise `ValueError` otherwise (`SPEC-BC-01`). |
| `_validate_files_envelope` | `helper` | 4 | 1 | 11 | Validate `files_envelope` is a dict with `type == "files"` and list `facts`; raise `ValueError` otherwise (`SPEC-BC-01`). |
| `_extract_file_entry` | `helper` | 5 | 1 | 14 | Validate a single `files` fact dict and return `(posix_path, lowercase_ext, is_symlink)` read-only (`SPEC-BC-01`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 4 | Compute lowercase UTF-8 `sha1(f"{kind}|{path}|{name}".encode("utf-8")).hexdigest()[:12]` (`SPEC-BC-02`). |
| `_make_fact` | `helper` | 1 | 0 | 8 | Assemble canonical fact dict `{fact_id, source_ref, data}` (`SPEC-BC-02`). |
| `_str_field` | `helper` | 2 | 0 | 4 | Extract a string value from a parsed manifest dict, defaulting to `""` (`SPEC-BC-02`). |
| `_extract_pep508_name` | `helper` | 3 | 2 | 8 | Extract package name prefix from a PEP 508 dependency string without regex (`SPEC-BC-02`). |
| `_read_toml_manifest` | `helper` | 2 | 1 | 11 | Read and `tomllib.loads` a TOML manifest, recording `OSError`/`UnicodeDecodeError`/`TOMLDecodeError` in `unchecked` (`SPEC-BC-02`, `SPEC-BC-03`). |
| `_read_json_manifest` | `helper` | 3 | 2 | 13 | Read and `json.loads` a JSON manifest ensuring dict root, recording errors in `unchecked` (`SPEC-BC-02`, `SPEC-BC-03`). |
| `_append_python_dep_list` | `helper` | 5 | 2 | 14 | Append `dependency` facts for a Python PEP 508 dependency list under a given group (`SPEC-BC-02`). |
| `_append_python_optional_deps` | `helper` | 3 | 1 | 8 | Iterate `project.optional-dependencies` groups and delegate to `_append_python_dep_list` (`SPEC-BC-02`). |
| `_append_python_scripts` | `helper` | 5 | 2 | 14 | Append `entrypoint` facts (`console_script`) for `project.scripts` entries (`SPEC-BC-02`). |
| `_parse_pyproject` | `helper` | 4 | 1 | 20 | Parse `pyproject.toml` into `manifest`, `dependency`, and `entrypoint` facts; return `1` on success else `0` (`SPEC-BC-02`, `SPEC-BC-03`). |
| `_append_mapping_deps` | `helper` | 5 | 2 | 14 | Append `dependency` facts from a dict mapping of dependency names (used by `package.json` and `Cargo.toml`) (`SPEC-BC-02`). |
| `_append_node_bins` | `helper` | 5 | 1 | 16 | Append `entrypoint` facts (`node_bin`) from `package.json` `bin` (string or dict) using `default_name` (`SPEC-BC-02`). |
| `_parse_package_json` | `helper` | 3 | 1 | 18 | Parse `package.json` into `manifest`, `dependency`, and `entrypoint` facts; return `1` on success else `0` (`SPEC-BC-02`, `SPEC-BC-03`). |
| `_parse_cargo_toml` | `helper` | 3 | 1 | 18 | Parse `Cargo.toml` into `manifest` and `dependency` facts; return `1` on success else `0` (`SPEC-BC-02`, `SPEC-BC-03`). |
| `_detect_unstructured_system` | `helper` | 2 | 1 | 6 | Map exact unstructured build filenames or extensions to their system identifier without opening files (`SPEC-BC-03`). |
| `_process_structured_file` | `helper` | 5 | 1 | 18 | Dispatch `pyproject.toml`, `package.json`, `Cargo.toml`, and `__main__.py`; return `int` if handled else `None` (`SPEC-BC-02`). |
| `_process_file_fact` | `helper` | 4 | 1 | 18 | Route one `files` fact: skip symlinks, dispatch structured files, disclose unstructured build files in `facts` + `unchecked` (`SPEC-BC-01`..`SPEC-BC-03`). |
| `_finalize_facts` | `helper` | 2 | 1 | 10 | Deduplicate by `fact_id` and sort ascending by `(kind, path, name)` (`SPEC-BC-02`). |
| `_determine_status` | `helper` | 3 | 1 | 7 | Return `"ok"`, `"unavailable"`, or `"partial"` from `(parsed_count, unchecked)` (`SPEC-BC-03`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 5 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-BC-04`). |
| `_trim_pack_to_budget` | `helper` | 4 | 2 | 8 | Pop tail entries in strict order (`sample_dependencies`, `sample_entrypoints`, `detected_systems`) until `_pack_byte_size(pack) <= max_bytes` (`SPEC-BC-04`). |
| `_accumulate_pack_fact` | `helper` | 5 | 1 | 14 | Accumulate system names, exact counts, dependency names, and entrypoint names for one fact (`SPEC-BC-04`). |
| `_build_pack` | `helper` | 2 | 1 | 18 | Build `pack` with exact totals and top-10 sorted unique lists, then enforce `<= 4096` bytes via `_trim_pack_to_budget` (`SPEC-BC-04`). |

## 4. Detailed Contracts

### 4.1 `collect_build_config(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]`
- **Inputs**:
  - `repo_root`: existing directory path (`str` or `Path`). Invalid type, empty/whitespace string, missing path, or non-directory raises `ValueError`.
  - `files_envelope`: read-only v3 `files` Type envelope (`type == "files"`, `facts` list of canonical file facts).
- **Output Envelope**:
  ```json
  {
    "type": "build_config",
    "status": "ok | partial | unavailable",
    "provider": "stdlib:tomllib+json",
    "unchecked": [{"item": "<posix_path>", "reason": "<reason>"}],
    "pack": {
      "detected_systems": [],
      "manifests_count": 0,
      "dependencies_count": 0,
      "entrypoints_count": 0,
      "sample_dependencies": [],
      "sample_entrypoints": []
    },
    "facts": [
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "kind": "manifest | dependency | entrypoint | build_file",
          "path": "<posix_path>",
          "system": "<system>"
        }
      }
    ]
  }
  ```

## 5. Non-Goals & Boundary Guarantees
- Pure Python 3.11+ stdlib only (`hashlib`, `json`, `pathlib`, `tomllib`).
- Zero filesystem walking and zero mutation of `files_envelope`.
- Zero regex parsing of unstructured build files (`CMakeLists.txt`, `Makefile`, `GNUmakefile`, `go.mod`, `build.gradle`, `pom.xml`, `project.godot`, `setup.cfg`, `.csproj`, `.sln`, `.uproject`).
- Zero outdated-package, vulnerability, or license conclusions.
