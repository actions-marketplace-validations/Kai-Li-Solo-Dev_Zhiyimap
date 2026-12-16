# Unit Design: `git_status_type` (v3.0 — KP2a)

- **Unit**: `git_status_type` (Layer 1 — Domain Type #7 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/git_status_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `pathlib`, `shutil`, `subprocess`)
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-GS-01`, `SPEC-GS-02`, `SPEC-GS-03`

## 1. Module Constants

- `TYPE_ID: str = "git_status"`
- `PROVIDER: str = "git.cli"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `GIT_TIMEOUT_SECONDS: int = 15`
- `CONFLICT_XY: frozenset[str] = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})`
- `RENAME_COPY_CODES: frozenset[str] = frozenset({"R", "C"})`

## 2. Pinned KP2a Invariants

### 2.1 Unambiguous Porcelain v1 NUL-Delimited Parsing (`SPEC-GS-02`)
`git_status_type` MUST invoke `git status --porcelain=v1 -z -uall` (read-only, `cwd=root`, `encoding="utf-8"`, `errors="replace"`).
- Using `-z` terminates every record with a NUL byte (`\0`) and disables C-style path quoting, so paths containing spaces, quotes, tabs, or non-ASCII UTF-8 characters parse verbatim without regex guessing or unescaping.
- In porcelain v1 `-z` format:
  - Standard record: `XY <path>\0` where `xy = token[:2]`, `token[2] == " "`, and `path = token[3:].replace("\\", "/")`.
  - Rename/Copy record (`xy[0] in {"R", "C"}` or `xy[1] in {"R", "C"}`): `XY <new_path>\0<orig_path>\0`. `_parse_porcelain_z` records `(new_path, xy)` and immediately advances the token cursor by `1` to consume `<orig_path>` so `<orig_path>` is never parsed as a separate status entry.
- Empty tokens (including the trailing `""` produced by `raw.split("\0")`) and malformed tokens shorter than 4 characters are skipped safely.

### 2.2 Status Classification & Canonical `fact_id` Formula (`SPEC-GS-02`)
For every parsed `(path, xy)` entry:
- `untracked = (xy == "??")`
- `conflicted = (xy in CONFLICT_XY)` where `CONFLICT_XY = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}`
- `regular = (not untracked) and (not conflicted)`
- `staged = regular and (xy[0] != " ")`
- `modified = regular and (xy[1] != " ")`
- `fact_id` MUST be computed by `_compute_fact_id(xy, posix_path)` as:
  ```python
  hashlib.sha1(f"{xy}:{posix_path}".encode("utf-8")).hexdigest()[:12]
  ```
  - Deterministic 12-character lowercase hexadecimal string, unprefixed and colon-free, so downstream `[type:fact_id]` citations resolve cleanly to `[git_status:<sha1_12>]`.
- `source_ref` equals `posix_path`.
- `facts` are sorted deterministically ascending by `(fact["data"]["path"], fact["data"]["xy"])`.

### 2.3 Unavailable Fallback Contract (`SPEC-GS-01`)
- Invalid `repo_root` (non-`str`/`Path`, empty/whitespace `str`, missing path, or non-directory) raises `ValueError` immediately before any subprocess call.
- Once `repo_root` is validated, any unavailable condition—`git` executable missing from `PATH`, `repo_root` not inside a git work tree (`git rev-parse --is-inside-work-tree` returns non-zero or non-`"true"`), `subprocess.TimeoutExpired`, `OSError`, or non-zero `git status` exit code—MUST return a valid v3 envelope without raising:
  - `type == "git_status"`, `status == "unavailable"`, `provider == "git.cli"`
  - `unchecked == [{"item": "<git|repo_root|git_status>", "reason": "<clear_summary>"}]`
  - `facts == []`
  - zeroed `pack`: `{"is_clean": False, "total_entries": 0, "staged_count": 0, "modified_count": 0, "untracked_count": 0, "conflicted_count": 0, "sample_paths": []}`

### 2.4 Bounded `pack` Serialization & Deterministic Byte-Budget Backoff (`SPEC-GS-03`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals (`is_clean`, `total_entries`, `staged_count`, `modified_count`, `untracked_count`, `conflicted_count`) are computed once from `facts` (`is_clean = (len(facts) == 0)` for `status == "ok"`) and never altered during backoff.
- `sample_paths` holds up to `PACK_TOP_K` (`10`) ascending sorted unique POSIX paths from `facts`.
- If serialized `pack` exceeds `4096` bytes, `_trim_pack_to_budget` pops tail entries from `sample_paths` until `_pack_byte_size(pack) <= 4096` bytes.

## 3. Function Decomposition (Locked in `function_lock.json`)

All cyclomatic complexity (`CC`) budgets below explicitly count Python boolean operators (`and`/`or`) in addition to branching/looping/exception nodes.

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_git_status` | `public` | 5 | 1 | 24 | Entrypoint orchestrating `repo_root` validation, `git` lookup, work-tree check, porcelain `-z` run, fact building, `pack` building, and v3 envelope return (`SPEC-GS-01`..`SPEC-GS-03`). |
| `_resolve_repo_root` | `helper` | 5 | 1 | 10 | Validate `repo_root` is a non-empty `str` or `Path` pointing to an existing directory; raise `ValueError` otherwise (`SPEC-GS-01`). |
| `_find_git_executable` | `helper` | 1 | 0 | 3 | Locate `git` binary via `shutil.which("git")` (`SPEC-GS-01`). |
| `_run_git_command` | `helper` | 2 | 1 | 16 | Execute read-only `git` subprocess with `GIT_TIMEOUT_SECONDS`, UTF-8 decoding, and `TimeoutExpired`/`OSError` capture (`SPEC-GS-01`). |
| `_check_git_work_tree` | `helper` | 5 | 1 | 10 | Run `git rev-parse --is-inside-work-tree` and return `None` when `"true"`, else a concise unavailability reason (`SPEC-GS-01`). |
| `_run_git_status` | `helper` | 4 | 1 | 11 | Run `git status --porcelain=v1 -z -uall` and return `(stdout, None)` on exit 0 or `("", reason)` on error (`SPEC-GS-01`, `SPEC-GS-02`). |
| `_is_rename_or_copy` | `helper` | 2 | 0 | 3 | Return `True` if `xy[0]` or `xy[1]` is in `RENAME_COPY_CODES` (`{"R", "C"}`) (`SPEC-GS-02`). |
| `_parse_porcelain_z` | `helper` | 4 | 2 | 16 | Parse NUL-delimited porcelain v1 output into `(posix_path, xy)` pairs, consuming `ORIG_PATH` tokens for renames/copies (`SPEC-GS-02`). |
| `_classify_xy` | `helper` | 5 | 0 | 9 | Derive `(staged, modified, untracked, conflicted)` boolean flags from a 2-char `xy` status code (`SPEC-GS-02`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 4 | Compute `hashlib.sha1(f"{xy}:{posix_path}".encode("utf-8")).hexdigest()[:12]` (`SPEC-GS-02`). |
| `_make_fact` | `helper` | 1 | 0 | 15 | Assemble canonical fact dict `{fact_id, source_ref, data: {path, xy, staged, modified, untracked, conflicted}}` (`SPEC-GS-02`). |
| `_build_facts` | `helper` | 2 | 1 | 5 | Sort `(path, xy)` entries deterministically and convert each into a canonical fact dict (`SPEC-GS-02`). |
| `_count_flags` | `helper` | 2 | 1 | 13 | Single-pass tally of `(staged_count, modified_count, untracked_count, conflicted_count)` across `facts` without branchy comprehensions (`SPEC-GS-03`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 5 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-GS-03`). |
| `_trim_pack_to_budget` | `helper` | 3 | 1 | 8 | Deterministically pop tail entries from `pack["sample_paths"]` until `_pack_byte_size(pack) <= max_bytes` (`SPEC-GS-03`). |
| `_build_pack` | `helper` | 2 | 1 | 15 | Assemble `pack` with `is_clean`, exact totals, top-10 sorted unique `sample_paths`, and enforce `PACK_MAX_BYTES` via `_trim_pack_to_budget` (`SPEC-GS-03`). |
| `_make_unavailable_envelope` | `helper` | 1 | 0 | 20 | Build canonical `"unavailable"` v3 envelope with zeroed `pack`, empty `facts`, and single `unchecked` entry (`SPEC-GS-01`, `SPEC-GS-03`). |

## 4. Detailed Contracts

### 4.1 `collect_git_status(repo_root: str | Path) -> dict[str, object]`
- **Inputs**:
  - `repo_root`: existing directory path (`str` or `Path`). Invalid type, empty/whitespace string, missing path, or non-directory raises `ValueError`.
- **Git Invocations (Read-Only)**:
  1. `[git_bin, "rev-parse", "--is-inside-work-tree"]` in `cwd=root`.
  2. `[git_bin, "status", "--porcelain=v1", "-z", "-uall"]` in `cwd=root`.
- **Output Envelope**:
  ```json
  {
    "type": "git_status",
    "status": "ok | unavailable",
    "provider": "git.cli",
    "unchecked": [{"item": "<component>", "reason": "<error_summary>"}],
    "pack": {
      "is_clean": true,
      "total_entries": 0,
      "staged_count": 0,
      "modified_count": 0,
      "untracked_count": 0,
      "conflicted_count": 0,
      "sample_paths": []
    },
    "facts": [
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_path>",
        "data": {
          "path": "<posix_path>",
          "xy": "M ",
          "staged": true,
          "modified": false,
          "untracked": false,
          "conflicted": false
        }
      }
    ]
  }
  ```

## 5. Non-Goals & Boundary Guarantees
- Zero third-party dependencies (Python 3.11+ stdlib only).
- Strictly read-only `git` CLI invocations; never stages, commits, resets, or mutates repository state.
- Zero regex guessing over quoted paths; relies exclusively on `git status --porcelain=v1 -z -uall`.
- Emits objective working-tree facts only; never judges whether dirty state is good or bad.
