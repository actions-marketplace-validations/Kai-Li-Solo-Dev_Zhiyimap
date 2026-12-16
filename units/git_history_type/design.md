# Unit Design: `git_history_type` (v3.0 — KP2a)

- **Unit**: `git_history_type` (Layer 1 — Domain Type #6 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/git_history_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`, `shutil`, `subprocess`)
- **Dependencies**: Consumes `git` CLI read-only (`rev-parse`, `rev-list`, `log`)
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-GH-01`, `SPEC-GH-02`, `SPEC-GH-03`, `SPEC-GH-04`

## 1. Module Constants

- `TYPE_ID: str = "git_history"`
- `PROVIDER: str = "git.cli"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `DEFAULT_MAX_COMMITS: int = 200`
- `COCHANGE_MIN_FILES: int = 2`
- `COCHANGE_MAX_FILES: int = 20`
- `COCHANGE_MIN_COUNT: int = 2`
- `GIT_TIMEOUT_SECONDS: int = 30`
- `COMMIT_MARKER: str = "COMMIT:"`

## 2. Pinned KP2a Invariants

### 2.1 Input Validation, `git` Detection & Unavailable Fallback (`SPEC-GH-01`)
- `collect_git_history(repo_root: str | Path, *, max_commits: int = 200) -> dict[str, object]` fails closed with `ValueError` when:
  - `repo_root` is not a `str` or `Path`, is empty/whitespace, or does not point to an existing directory;
  - `max_commits` is a `bool`, is not an `int`, or is `< 1`.
- Every successful or fallback return is a canonical 6-key v3 Type envelope with `type == "git_history"` and `provider == "git.cli"`.
- Read-only `git` CLI invocations only (`subprocess.run(..., capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_SECONDS, check=False)`). Never mutates git state.
- Unavailable fallback conditions (never crash; return `status = "unavailable"`, `facts = []`, zeroed `pack`, and one `unchecked` entry `{"item": "git_history", "reason": <reason>}`):
  - `shutil.which("git") is None` → `reason = "git_not_installed"`
  - `git rev-parse --is-inside-work-tree` returns non-zero, times out, or stdout stripped lower != `"true"` → `reason = "not_a_git_repository"`
  - `git rev-list --count HEAD` fails or parses to `<= 0` (unborn `HEAD` / zero commits) → `reason = "no_commits"`
  - `git log` returns non-zero or times out → `reason = "git_log_failed"`

### 2.2 Deterministic Churn & Co-Change Fact Extraction (`SPEC-GH-02`)
- Commit history is retrieved via:
  ```text
  git log -n <max_commits> --name-only --format=COMMIT:%H
  ```
- Each non-empty line is normalized to POSIX separators (`raw.strip().replace("\\", "/")`).
- Lines starting with `COMMIT:` start a new commit's unique file set (`set[str]`). Subsequent non-empty path lines are added to the current commit's `set[str]`, deduplicating repeated paths within the same commit.
- `observed_commits` is the exact count of parsed `COMMIT:` records.
- **Churn (`file_churn`)**:
  - For every commit's unique file set, each `path` increments `churn[path]` by `1`.
  - Sorted deterministically by `(-commit_count, path)`.
  - `fact_id = hashlib.sha1(f"churn:{path}".encode("utf-8")).hexdigest()[:12]`
  - `source_ref = path`
  - `data = {"kind": "file_churn", "path": path, "commit_count": n}`
- **Co-Change (`cochange_pair`)**:
  - Only commits touching between `2` and `20` unique files inclusive (`COCHANGE_MIN_FILES <= len(unique_files) <= COCHANGE_MAX_FILES`) contribute to co-change pair counts. Commits with `< 2` or `> 20` unique files are skipped for co-change (while still counted in `file_churn`).
  - Within each eligible commit, sort `unique_files` lexicographically and increment `cochange[(file_a, file_b)]` for every ordered index pair `i < j` (guaranteeing `file_a < file_b`).
  - Emit only pairs with `cochange_count >= 2` (`COCHANGE_MIN_COUNT`), sorted deterministically by `(-cochange_count, file_a, file_b)`.
  - `fact_id = hashlib.sha1(f"cochange:{file_a}:{file_b}".encode("utf-8")).hexdigest()[:12]`
  - `source_ref = file_a`
  - `data = {"kind": "cochange_pair", "file_a": file_a, "file_b": file_b, "cochange_count": n}`
- **Combined Ordering & `fact_id` Format**:
  - Emit all `file_churn` facts followed by all `cochange_pair` facts.
  - Every `fact_id` is a 12-character lowercase UTF-8 `sha1[:12]` hex string, strictly unprefixed and colon-free, so downstream citations resolve to `[git_history:<sha1_12>]`.

### 2.3 Honest Depth & Truncation Disclosure (`SPEC-GH-03`)
- `is_shallow` is queried via `git rev-parse --is-shallow-repository` (`rc == 0 and stdout.strip().lower() == "true"`).
- `total_commits` is queried via `git rev-list --count HEAD`.
- `unchecked` entries (in deterministic order):
  1. If `is_shallow`: `{"item": "git_history", "reason": "shallow_repository"}`
  2. If `observed_commits < total_commits`: `{"item": "git_history", "reason": "commit_window_capped"}`
- **Status Rule**:
  - `"unavailable"` when preflight or `git log` fails (or `observed_commits == 0`);
  - `"partial"` when commits were observed and `len(unchecked) > 0`;
  - `"ok"` when commits were observed and `len(unchecked) == 0`.

### 2.4 Bounded Self-Controlled `pack` (`SPEC-GH-04`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals (`total_commits`, `observed_commits`, `is_shallow`, `total_churn_files`, `total_cochange_pairs`) are computed once from all observed data and never altered during backoff.
- List caps:
  - `top_churn_files`: up to `10` entries `[path, commit_count]` in sorted `file_churn` order.
  - `top_cochange_pairs`: up to `10` entries `[file_a, file_b, cochange_count]` in sorted `cochange_pair` order.
- Deterministic tail backoff: if `_pack_byte_size(pack) > 4096`, pop tail entries from `top_cochange_pairs` first; if still `> 4096`, pop tail entries from `top_churn_files` until `_pack_byte_size(pack) <= 4096`.
- Zero risk, hotspot, severity, or small-repo alarm labels anywhere in `pack` or `facts`.

## 3. Function Decomposition (Locked in `function_lock.json`)

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_git_history` | `public` | 5 | 1 | 24 | Entrypoint orchestrating validation, preflight, shallow/log queries, churn/co-change extraction, status, `pack` build, and canonical v3 envelope return (`SPEC-GH-01`..`SPEC-GH-04`). |
| `_resolve_repo_root` | `helper` | 6 | 1 | 12 | Validate `repo_root` is a non-empty `str` or `Path` pointing to an existing directory; return resolved `Path` or raise `ValueError` (`SPEC-GH-01`). |
| `_validate_max_commits` | `helper` | 4 | 1 | 6 | Validate `max_commits` is an `int >= 1` and not `bool`; raise `ValueError` otherwise (`SPEC-GH-01`). |
| `_run_git` | `helper` | 2 | 1 | 16 | Execute a read-only `git` subprocess with timeout and UTF-8 replacement; return `(returncode, stdout)` or `(-1, "")` on error (`SPEC-GH-01`, `SPEC-GH-02`). |
| `_preflight_git_repo` | `helper` | 5 | 1 | 14 | Check `git` installation, work-tree membership, and positive commit count; return `(total_commits, unavailable_reason)` (`SPEC-GH-01`, `SPEC-GH-03`). |
| `_count_total_commits` | `helper` | 3 | 1 | 10 | Query `git rev-list --count HEAD` and parse non-negative integer commit count (`SPEC-GH-01`, `SPEC-GH-03`). |
| `_is_shallow_repo` | `helper` | 2 | 0 | 4 | Query `git rev-parse --is-shallow-repository` and return boolean (`SPEC-GH-03`). |
| `_fetch_git_log` | `helper` | 2 | 0 | 8 | Query `git log -n <max_commits> --name-only --format=COMMIT:%H` and return stdout or `None` on failure (`SPEC-GH-02`). |
| `_normalize_posix_path` | `helper` | 1 | 0 | 3 | Strip whitespace and normalize path separators to POSIX `/` (`SPEC-GH-02`). |
| `_parse_commit_files` | `helper` | 5 | 2 | 14 | Parse `git log` stdout into a list of per-commit unique normalized POSIX path sets (`SPEC-GH-02`). |
| `_record_commit_pairs` | `helper` | 5 | 2 | 11 | For commits with `2 <= len(unique_files) <= 20`, increment unordered `(file_a, file_b)` (`file_a < file_b`) co-change counts (`SPEC-GH-02`). |
| `_count_churn_and_cochange` | `helper` | 3 | 2 | 11 | Aggregate per-file churn counts and eligible co-change pair counts across all parsed commits (`SPEC-GH-02`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 3 | Compute lowercase UTF-8 `hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]` (`SPEC-GH-02`). |
| `_build_churn_facts` | `helper` | 2 | 1 | 16 | Build deterministically sorted `file_churn` fact dicts (`(-commit_count, path)`) (`SPEC-GH-02`). |
| `_build_cochange_facts` | `helper` | 3 | 1 | 18 | Filter `cochange_count >= 2` and build deterministically sorted `cochange_pair` fact dicts (`(-cochange_count, file_a, file_b)`) (`SPEC-GH-02`). |
| `_build_unchecked` | `helper` | 3 | 1 | 9 | Build deterministic `unchecked` list disclosing `shallow_repository` and/or `commit_window_capped` (`SPEC-GH-03`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 4 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-GH-04`). |
| `_trim_pack_to_budget` | `helper` | 4 | 2 | 8 | Deterministically pop tail entries from `top_cochange_pairs` then `top_churn_files` until `_pack_byte_size(pack) <= max_bytes` (`SPEC-GH-04`). |
| `_build_pack` | `helper` | 3 | 1 | 22 | Assemble exact `pack` totals and top-10 lists from sorted facts, then enforce `<= 4096` byte budget (`SPEC-GH-04`). |
| `_unavailable_envelope` | `helper` | 1 | 0 | 19 | Construct canonical unavailable v3 envelope with zeroed `pack`, empty `facts`, and single `unchecked` reason (`SPEC-GH-01`). |

## 4. Detailed Contract: `collect_git_history`

- **Signature**: `collect_git_history(repo_root: str | Path, *, max_commits: int = 200) -> dict[str, object]`
- **Output Envelope**:
  ```json
  {
    "type": "git_history",
    "status": "ok | partial | unavailable",
    "provider": "git.cli",
    "unchecked": [
      {"item": "git_history", "reason": "shallow_repository | commit_window_capped | git_not_installed | not_a_git_repository | no_commits | git_log_failed"}
    ],
    "pack": {
      "total_commits": 0,
      "observed_commits": 0,
      "is_shallow": false,
      "total_churn_files": 0,
      "total_cochange_pairs": 0,
      "top_churn_files": [["<posix_path>", 3]],
      "top_cochange_pairs": [["<file_a>", "<file_b>", 2]]
    },
    "facts": [
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "kind": "file_churn",
          "path": "<posix_path>",
          "commit_count": 3
        }
      },
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<file_a>",
        "data": {
          "kind": "cochange_pair",
          "file_a": "<file_a>",
          "file_b": "<file_b>",
          "cochange_count": 2
        }
      }
    ]
  }
  ```

## 5. Non-Goals & Boundary Guarantees
- Pure Python 3.11+ stdlib only; zero third-party dependencies.
- Strictly read-only `git` CLI invocations; never writes or mutates repository state.
- Zero risk, hotspot, severity, or small-repo alarm verdicts.
