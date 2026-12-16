# Unit Spec: `ci_workflows_type` (v3.0 — KP1)

- **Unit**: `ci_workflows_type` (Layer 1 — Domain Type #10 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/ci_workflows_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`)
- **Dependencies**: Consumes `files` envelope (Layer 1 #1) read-only
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Inventory CI workflow files from `files_envelope` and extract GitHub Actions workflow names, triggers, job names, and `run:` commands using a strict indentation-based structural reader, while honestly disclosing non-GitHub CI systems or unreadable files in `unchecked`.

## Numbered Requirements
- **SPEC-CW-01 (Top-Down Read-Only Consumption & Envelope)**: `collect_ci_workflows(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]` MUST validate `repo_root` (existing directory, else `ValueError`) and `files_envelope` (`type == "files"`), never re-walk the filesystem, never mutate `files_envelope`, and return a valid v3 Type envelope with `type == "ci_workflows"` and `provider == "github_actions.structural"`.
- **SPEC-CW-02 (GitHub Actions Workflow, Job & Command Extraction)**: For each non-symlink `.yml` or `.yaml` file under `.github/workflows/` in `files_envelope["facts"]`, structurally read top-level `name:`, `on:` triggers (scalar, inline list `[push, pull_request]`, or indented block keys/list items), `jobs:` job IDs, and step `run:` commands (single-line or `|`/`>` block scalar). Emit:
  1. `workflow` fact: `fact_id = sha1(f"workflow:{path}")[:12]`, `source_ref = path`, `data = {"kind": "workflow", "path": path, "name": wf_name, "triggers": sorted_triggers, "job_count": len(jobs)}`.
  2. `job` fact per job: `fact_id = sha1(f"job:{path}:{job_id}")[:12]`, `source_ref = path`, `data = {"kind": "job", "path": path, "job_id": job_id, "commands": commands}`.
  Sort facts deterministically by `(path, kind, job_id_or_name)`. All `fact_id` values are lowercase UTF-8 `sha1[:12]` (unprefixed, colon-free).
- **SPEC-CW-03 (Non-GitHub CI & Error Disclosure)**: Non-symlink non-GitHub CI files (`.gitlab-ci.yml`, `Jenkinsfile`, `.circleci/config.yml`, `azure-pipelines.yml`) MUST NOT be heuristically parsed; emit a `ci_file` fact (`{"kind": "ci_file", "path": path, "system": system}`) AND record `{"item": path, "reason": "no_ci_parser:<system>"}` in `unchecked`. Unreadable workflow files MUST be recorded in `unchecked` without crashing. Set `status = "unavailable"` if zero workflows parsed and `len(unchecked) > 0`; `"partial"` if `len(unchecked) > 0` otherwise; `"ok"` if `len(unchecked) == 0`.
- **SPEC-CW-04 (Bounded Self-Controlled `pack`)**: `pack` MUST obey `K <= 10` per list field and `<= 4096` bytes compact UTF-8 JSON (with deterministic tail backoff on `job_names` then `triggers` then `workflow_names` if needed), containing: `total_workflows`, `total_jobs`, `workflow_names` (`<= 10` sorted), `triggers` (`<= 10` sorted unique), `job_names` (`<= 10` sorted unique).

## Boundaries & Non-Goals
- Pure Python 3.11+ stdlib only; zero third-party YAML libraries.
- Zero CI quality/security verdicts.
