# Unit Spec: `git_status_type` (v3.0 — KP1)

- **Unit**: `git_status_type` (Layer 1 — Domain Type #7 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/git_status_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`, `shutil`, `subprocess`)
- **Dependencies**: Consumes `git` CLI read-only (`rev-parse`, `status --porcelain=v1 -uall`)
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Collect exact working-tree status facts (staged, modified, untracked, conflicted paths) directly from `git status --porcelain=v1 -uall` without mutating git state.

## Numbered Requirements
- **SPEC-GS-01 (Input Validation & Unavailable Fallback)**: `collect_git_status(repo_root: str | Path) -> dict[str, object]` MUST validate `repo_root` (existing directory, else `ValueError`) and return a valid v3 Type envelope with `type == "git_status"` and `provider == "git.cli"`. If `git` is not installed or `repo_root` is not inside a git work tree (or subprocess fails/times out), NEVER crash—return `status = "unavailable"`, `facts = []`, zeroed `pack`, and a clear entry in `unchecked`.
- **SPEC-GS-02 (Porcelain v1 Parsing & Fact Schema)**: Run `git status --porcelain=v1 -uall` (`-z` optional or standard line-based with rename `old -> new` handling; using `-z` avoids quoting issues!). Parse each NUL-delimited entry cleanly into POSIX path, `index_status` (`X`), `worktree_status` (`Y`), and boolean flags `staged`, `modified`, `untracked`, `conflicted` (where `untracked = (xy == "??")`, `conflicted = (xy in {"DD", "AU", "UD", "UA", "DU", "AA", "UU"})`, `staged = (not untracked and not conflicted and X != " ")`, `modified = (not untracked and not conflicted and Y != " ")`). Emit one fact per entry: `fact_id = sha1(f"{xy}:{path}")[:12]`, `source_ref = path`, `data = {"path": path, "xy": xy, "staged": bool, "modified": bool, "untracked": bool, "conflicted": bool}`, sorted deterministically by `(path, xy)`. All `fact_id` values are lowercase UTF-8 `sha1[:12]` (unprefixed, colon-free).
- **SPEC-GS-03 (Bounded Self-Controlled `pack`)**: `pack` MUST obey `K <= 10` per list field and `<= 4096` bytes compact UTF-8 JSON (with deterministic tail backoff on `sample_paths` if needed), containing: `is_clean` (`bool`), `total_entries`, `staged_count`, `modified_count`, `untracked_count`, `conflicted_count`, and `sample_paths` (top `<= 10` sorted unique POSIX paths).

## Boundaries & Non-Goals
- Read-only `git` CLI invocations only.
- Never judges whether dirty state is good or bad.
