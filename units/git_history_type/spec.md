# Unit Spec: `git_history_type` (v3.0 — KP1)

- **Unit**: `git_history_type` (Layer 1 — Domain Type #6 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/git_history_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`, `shutil`, `subprocess`)
- **Dependencies**: Consumes `git` CLI read-only (`rev-parse`, `rev-list`, `log`)
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Collect objective repository commit depth, per-file churn counts, and co-change pair counts directly from `git` CLI, disclosing shallow or truncated history honestly in `unchecked` without emitting hotspot/risk verdicts.

## Numbered Requirements
- **SPEC-GH-01 (Input Validation, `git` Detection & Unavailable Fallback)**: `collect_git_history(repo_root: str | Path, *, max_commits: int = 200) -> dict[str, object]` MUST validate `repo_root` (existing directory, else `ValueError`) and `max_commits` (`int >= 1` and not `bool`, else `ValueError`). Return a valid v3 Type envelope with `type == "git_history"` and `provider == "git.cli"`. If `git` is not installed, `repo_root` is not inside a git work tree, or `HEAD` has zero commits, NEVER crash—return `status = "unavailable"`, `facts = []`, zeroed `pack`, and a clear entry in `unchecked`.
- **SPEC-GH-02 (Deterministic Churn & Co-Change Fact Extraction)**: Inspect up to `max_commits` commits from `git log -n <max_commits> --name-only --format=COMMIT:%H` (with subprocess timeout and UTF-8 replacement). Normalize paths to POSIX (`/`). Emit:
  1. `file_churn` facts: `fact_id = sha1(f"churn:{path}")[:12]`, `source_ref = path`, `data = {"kind": "file_churn", "path": path, "commit_count": n}` sorted by `(-commit_count, path)`.
  2. `cochange_pair` facts: for commits touching between `2` and `20` unique files inclusive, count unordered pairs `(a, b)` with `a < b`; emit facts for pairs with `cochange_count >= 2`: `fact_id = sha1(f"cochange:{a}:{b}")[:12]`, `source_ref = a`, `data = {"kind": "cochange_pair", "file_a": a, "file_b": b, "cochange_count": n}` sorted by `(-cochange_count, file_a, file_b)`.
  Emit all `file_churn` facts followed by all `cochange_pair` facts. All `fact_id` values are lowercase UTF-8 `sha1[:12]` (unprefixed, colon-free).
- **SPEC-GH-03 (Honest Depth & Truncation Disclosure)**: Query `git rev-parse --is-shallow-repository` and `git rev-list --count HEAD`. Record `{"item": "git_history", "reason": "shallow_repository"}` if shallow, and `{"item": "git_history", "reason": "commit_window_capped"}` if `observed_commits < total_commits`. Set `status = "partial"` when `len(unchecked) > 0` (and commits were observed), `"ok"` when `len(unchecked) == 0`.
- **SPEC-GH-04 (Bounded Self-Controlled `pack`)**: `pack` MUST obey `K <= 10` per list field and `<= 4096` bytes compact UTF-8 JSON (with deterministic tail backoff on `top_cochange_pairs` then `top_churn_files` if needed), containing: `total_commits`, `observed_commits`, `is_shallow`, `total_churn_files`, `total_cochange_pairs`, `top_churn_files` (`<= 10` `[path, commit_count]`), `top_cochange_pairs` (`<= 10` `[file_a, file_b, cochange_count]`). Zero risk/hotspot labels.

## Boundaries & Non-Goals
- Read-only `git` CLI invocations only (never mutates git state).
- Zero risk/hotspot verdicts or small-repo false alarms.
