# Unit Design: `ci_workflows_type` (v3.0 — KP2a)

- **Unit**: `ci_workflows_type` (Layer 1 — Domain Type #10 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/ci_workflows_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope read-only (Layer 1 #1)
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-CW-01`, `SPEC-CW-02`, `SPEC-CW-03`, `SPEC-CW-04`

## 1. Module Constants

- `TYPE_ID: str = "ci_workflows"`
- `PROVIDER: str = "github_actions.structural"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `NON_GITHUB_CI_FILES: dict[str, str] = {".gitlab-ci.yml": "gitlab_ci", "Jenkinsfile": "jenkins", ".circleci/config.yml": "circleci", "azure-pipelines.yml": "azure_pipelines"}`

## 2. Pinned KP2a Invariants

### 2.1 Strict Read-Only Consumption of `files_envelope` (`SPEC-CW-01`)
- `collect_ci_workflows(repo_root, files_envelope)` NEVER walks the filesystem (`os.walk`, `Path.glob`, `Path.rglob`, `os.listdir`) and NEVER mutates `files_envelope` or any nested list/dict within it.
- Validation fails closed with `ValueError` when:
  - `repo_root` is not a non-empty `str` or `Path`, or does not resolve to an existing directory.
  - `files_envelope` is not a `dict`, `files_envelope.get("type") != "files"`, or `files_envelope.get("facts")` is not a `list`.
  - Any element in `files_envelope["facts"]` is not a `dict`, lacks a `dict` `data` field, or lacks a non-empty string `data["path"]`.
- Symlink entries (`is_symlink is True`) are skipped without reading or recording in `unchecked`.

### 2.2 Indentation-Aware Structural Reading of GitHub Actions (`SPEC-CW-02`)
- Target files: non-symlink entries whose `path` starts with `.github/workflows/` and whose lowercase suffix is `.yml` or `.yaml`.
- Structural parsing uses pure line-indentation scanning (zero third-party YAML libraries, zero fragile regex guessing):
  - **Top-level `name:`** (`indent == 0`): extracts cleaned scalar value (stripping inline ` #` comments outside quotes and matching outer `'...'` or `"..."` quotes). If omitted or blank, defaults deterministically to `path`.
  - **Top-level `on:`** (`indent == 0`, matching `on`, `'on'`, or `"on"`):
    - Scalar form (`on: push`) -> `["push"]`.
    - Inline list form (`on: [push, pull_request]`) -> `["pull_request", "push"]`.
    - Indented block form (empty RHS on `on:` line): slices indented lines until the next `indent == 0` line, detects the first content indentation `child_indent`, and extracts only lines at `indent == child_indent` (both mapping keys `push:` and list items `- push`), ignoring deeper sub-keys such as `branches:` or `paths:`.
    - Triggers are deduplicated and sorted ascending.
  - **Top-level `jobs:`** (`indent == 0`): slices indented lines until the next `indent == 0` line, detects `job_indent` from the first non-ignorable line, and splits job blocks on lines at `indent == job_indent` containing `:`.
  - **Step `run:` commands** (inside each job block): matches both `run:` and `- run:` lines.
    - Single-line `run:` extracts `_strip_quotes(rhs)`.
    - Multiline block scalar (`|`/`|-`/`|+` or `>`/`>-`/`>+`) collects all subsequent lines indented deeper than the `run:` line (spanning blank lines until a non-blank line has `indent <= base_indent`), joining non-empty stripped lines with `"\n"` for `|` or `" "` for `>`.
    - Empty commands are omitted.
- Emitted facts:
  - `workflow` fact: `fact_id = sha1(f"workflow:{path}")[:12]`, `source_ref = path`, `data = {"kind": "workflow", "path": path, "name": wf_name, "triggers": sorted_triggers, "job_count": len(jobs)}`.
  - `job` fact per job: `fact_id = sha1(f"job:{path}:{job_id}")[:12]`, `source_ref = path`, `data = {"kind": "job", "path": path, "job_id": job_id, "commands": commands}`.
- All `fact_id` values are lowercase 12-character UTF-8 `sha1` hex digests (unprefixed, colon-free).
- `facts` are sorted ascending by `(data["path"], data["kind"], data.get("job_id", data.get("name", data.get("system", ""))))`.

### 2.3 Non-GitHub CI & Unreadable File Disclosure (`SPEC-CW-03`)
- Non-symlink paths matching `NON_GITHUB_CI_FILES` (`.gitlab-ci.yml`, `Jenkinsfile`, `.circleci/config.yml`, `azure-pipelines.yml`) are NEVER opened or heuristically parsed; each emits:
  - A `ci_file` fact: `fact_id = sha1(f"ci_file:{path}")[:12]`, `source_ref = path`, `data = {"kind": "ci_file", "path": path, "system": system}`.
  - An `unchecked` entry: `{"item": path, "reason": f"no_ci_parser:{system}"}`.
- Any GitHub Actions workflow file raising `OSError` or `UnicodeDecodeError` during UTF-8 read is recorded in `unchecked` as `{"item": path, "reason": f"{type(exc).__name__}: {exc}"}` without crashing, and is NOT counted as a parsed workflow.
- `unchecked` is sorted ascending by `(entry["item"], entry["reason"])`.
- Status determination (`_determine_status`):
  - `"ok"` when `len(unchecked) == 0`.
  - `"unavailable"` when `len(unchecked) > 0` and `parsed_workflows == 0`.
  - `"partial"` when `len(unchecked) > 0` and `parsed_workflows > 0`.

### 2.4 Bounded `pack` Serialization & Deterministic Backoff (`SPEC-CW-04`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals (`total_workflows`, `total_jobs`) are computed from parsed GitHub Actions `workflow` and `job` facts and never altered.
- List fields capped at `PACK_TOP_K` (`10`):
  - `workflow_names`: up to 10 sorted workflow names.
  - `triggers`: up to 10 sorted unique trigger names.
  - `job_names`: up to 10 sorted unique job IDs.
- If serialized `pack` exceeds `4096` bytes, `_trim_pack_to_budget` pops tail entries from `job_names` first, then `triggers`, then `workflow_names`, until `_pack_byte_size(pack) <= 4096`.

## 3. Function Decomposition (Locked in `function_lock.json`)

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_ci_workflows` | `public` | 2 | 1 | 22 | Entrypoint orchestrating validation, read-only iteration over `files_envelope["facts"]`, deterministic sorting, `pack` build, and v3 envelope return (`SPEC-CW-01`..`SPEC-CW-04`). |
| `_resolve_repo_root` | `helper` | 5 | 1 | 12 | Validate `repo_root` is a non-empty `str` or `Path` resolving to an existing directory; raise `ValueError` otherwise (`SPEC-CW-01`). |
| `_validate_files_envelope` | `helper` | 4 | 1 | 11 | Validate `files_envelope` is a dict with `type == "files"` and list `facts`; raise `ValueError` otherwise (`SPEC-CW-01`). |
| `_extract_file_entry` | `helper` | 5 | 1 | 13 | Validate a single `files` fact dict and return `(posix_path, is_symlink)` read-only (`SPEC-CW-01`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 3 | Compute lowercase UTF-8 `sha1(key.encode("utf-8")).hexdigest()[:12]` (`SPEC-CW-02`, `SPEC-CW-03`). |
| `_is_github_workflow` | `helper` | 2 | 0 | 4 | Return `True` if `path` starts with `.github/workflows/` and ends with `.yml` or `.yaml` case-insensitively (`SPEC-CW-02`). |
| `_line_indent` | `helper` | 1 | 0 | 3 | Return leading space count for a raw line (`SPEC-CW-02`). |
| `_is_ignorable_line` | `helper` | 2 | 0 | 3 | Return `True` if stripped line is empty or starts with `#` (`SPEC-CW-02`). |
| `_strip_quotes` | `helper` | 4 | 1 | 6 | Strip whitespace and matching outer single or double quotes (`SPEC-CW-02`). |
| `_clean_scalar` | `helper` | 3 | 1 | 6 | Strip inline ` #` comments outside quotes and unwrap outer quotes (`SPEC-CW-02`). |
| `_split_key_value` | `helper` | 2 | 1 | 6 | Split a stripped YAML line on the first `:` into `(unquoted_key, rest)` or `None` (`SPEC-CW-02`). |
| `_split_inline_list` | `helper` | 3 | 2 | 8 | Split comma-separated inline list interior into non-empty unquoted items (`SPEC-CW-02`). |
| `_parse_inline_triggers` | `helper` | 4 | 1 | 8 | Parse scalar or `[a, b]` inline `on:` triggers (`SPEC-CW-02`). |
| `_extract_trigger_line` | `helper` | 3 | 1 | 7 | Extract a trigger name from a `- item` or `key:` line inside an `on:` block (`SPEC-CW-02`). |
| `_slice_indented_section` | `helper` | 4 | 2 | 9 | Slice raw lines starting at `start` until the next non-ignorable `indent == 0` line (`SPEC-CW-02`). |
| `_first_content_indent` | `helper` | 3 | 2 | 6 | Return indentation of the first non-ignorable line in a section, or `None` (`SPEC-CW-02`). |
| `_parse_block_triggers` | `helper` | 4 | 2 | 10 | Extract trigger names at `child_indent` from an indented `on:` section (`SPEC-CW-02`). |
| `_match_job_header` | `helper` | 4 | 1 | 7 | Return job ID if a line is a mapping key at `job_indent`, else `None` (`SPEC-CW-02`). |
| `_split_jobs_section` | `helper` | 4 | 2 | 11 | Partition a `jobs:` section into `(job_id, job_lines)` blocks (`SPEC-CW-02`). |
| `_match_run_line` | `helper` | 4 | 1 | 9 | Return RHS string if a line is a `run:` or `- run:` step directive, else `None` (`SPEC-CW-02`). |
| `_read_block_scalar` | `helper` | 5 | 2 | 12 | Collect indented lines for a `|` or `>` block scalar and join with `"\n"` or `" "` (`SPEC-CW-02`). |
| `_extract_job_commands` | `helper` | 4 | 2 | 14 | Extract ordered single-line and multiline `run:` commands from one job's lines (`SPEC-CW-02`). |
| `_parse_on_section` | `helper` | 2 | 1 | 7 | Parse inline or block `on:` triggers and return `(triggers, next_idx)` (`SPEC-CW-02`). |
| `_parse_jobs_section` | `helper` | 2 | 1 | 5 | Parse `jobs:` section into `(job_id, commands)` pairs and return `(jobs, next_idx)` (`SPEC-CW-02`). |
| `_dispatch_top_level` | `helper` | 5 | 1 | 15 | Dispatch top-level `name`, `on`, and `jobs` sections to their respective parsers (`SPEC-CW-02`). |
| `_consume_top_level` | `helper` | 4 | 1 | 10 | Advance one top-level line or delegate key-value line at `indent == 0` (`SPEC-CW-02`). |
| `_parse_workflow_text` | `helper` | 3 | 1 | 10 | Structurally read workflow text and return `(wf_name, sorted_triggers, jobs)` (`SPEC-CW-02`). |
| `_make_workflow_fact` | `helper` | 1 | 0 | 13 | Build canonical `workflow` fact dict (`SPEC-CW-02`). |
| `_make_job_fact` | `helper` | 1 | 0 | 12 | Build canonical `job` fact dict (`SPEC-CW-02`). |
| `_make_ci_file_fact` | `helper` | 1 | 0 | 11 | Build canonical `ci_file` fact dict for non-GitHub CI files (`SPEC-CW-03`). |
| `_fact_sort_key` | `helper` | 1 | 0 | 5 | Return deterministic `(path, kind, job_id_or_name_or_system)` sort key (`SPEC-CW-02`). |
| `_parse_github_workflow` | `helper` | 3 | 1 | 15 | Read and parse one GitHub Actions workflow file, emit facts or record `OSError`/`UnicodeDecodeError` in `unchecked`; return `1` on success else `0` (`SPEC-CW-02`, `SPEC-CW-03`). |
| `_process_file_fact` | `helper` | 4 | 1 | 13 | Route one `files` fact: skip symlinks, parse GitHub workflows, disclose non-GitHub CI files, ignore other files (`SPEC-CW-01`..`SPEC-CW-03`). |
| `_determine_status` | `helper` | 3 | 1 | 7 | Return `"ok"`, `"unavailable"`, or `"partial"` from `(parsed_workflows, unchecked)` (`SPEC-CW-03`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 4 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-CW-04`). |
| `_trim_pack_to_budget` | `helper` | 4 | 2 | 7 | Deterministically pop tail entries from `job_names`, then `triggers`, then `workflow_names` until `_pack_byte_size(pack) <= max_bytes` (`SPEC-CW-04`). |
| `_build_pack` | `helper` | 4 | 2 | 23 | Compute exact `total_workflows` / `total_jobs` and sorted top-10 `workflow_names`/`triggers`/`job_names`, then run `_trim_pack_to_budget` (`SPEC-CW-04`). |

## 4. Detailed Contracts

### 4.1 `collect_ci_workflows(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]`
- **Inputs**:
  - `repo_root`: existing directory path (`str` or `Path`). Invalid type, empty/whitespace string, missing path, or non-directory raises `ValueError`.
  - `files_envelope`: read-only v3 `files` Type envelope (`type == "files"`, `facts` list of canonical file facts).
- **Output Envelope**:
  ```json
  {
    "type": "ci_workflows",
    "status": "ok | partial | unavailable",
    "provider": "github_actions.structural",
    "unchecked": [{"item": "<posix_path>", "reason": "<reason>"}],
    "pack": {
      "total_workflows": 0,
      "total_jobs": 0,
      "workflow_names": [],
      "triggers": [],
      "job_names": []
    },
    "facts": [
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "kind": "workflow | job | ci_file",
          "path": "<posix_path>"
        }
      }
    ]
  }
  ```

## 5. Non-Goals & Boundary Guarantees
- Pure Python 3.11+ stdlib only (`hashlib`, `json`, `pathlib`); zero third-party YAML parsers.
- Zero filesystem walking and zero mutation of `files_envelope`.
- Zero heuristic parsing of non-GitHub CI systems (`.gitlab-ci.yml`, `Jenkinsfile`, `.circleci/config.yml`, `azure-pipelines.yml`).
- Zero CI quality, coverage, or security verdicts.
