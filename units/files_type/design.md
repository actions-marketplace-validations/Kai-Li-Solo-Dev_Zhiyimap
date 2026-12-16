# Unit Design: `files_type` (v3.0 — KP2a)

- **Unit**: `files_type` (Layer 1 — Root Domain Type #1 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/files_type.py`
- **Language**: Python 3.11+ (stdlib only: `hashlib`, `json`, `os`, `posixpath`, `pathlib`, `typing`)
- **Complexity Ceiling**: `CC <= 6`, `nesting <= 2`, `lines <= 25` per function
- **Spec Coverage**: `SPEC-FT-01`, `SPEC-FT-02`, `SPEC-FT-03`, `SPEC-FT-04`, `SPEC-FT-05`

## 1. Module Constants

- `TYPE_ID: str = "files"`
- `PROVIDER: str = "os.walk"`
- `PACK_MAX_BYTES: int = 4096`
- `PACK_TOP_K: int = 10`
- `DEFAULT_IGNORE_DIRS: frozenset[str] = frozenset({".git", "__pycache__", ".venv", "venv", "node_modules", ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build"})`

## 2. Pinned KP2a Invariants

### 2.1 Ignore-Before-Symlink Precedence (`SPEC-FT-02`)
Inside `_partition_dirnames`, every directory entry in `sorted(dirnames)` MUST be evaluated in strict order:
1. **Ignore check first**: If `name in ignore_set` (where `ignore_set = DEFAULT_IGNORE_DIRS | extra_ignores`), prune `name` from `dirnames`, increment `ignored_dirs_count` by `1`, and `continue` **before** calling `os.path.islink`. Consequently, an ignored symlinked directory (e.g., a symlink named `node_modules` or a name passed in `extra_ignores`) is counted in `ignored_dirs_count` and is **never** emitted as a fact or recursed.
2. **Symlink check second**: If `os.path.islink(os.path.join(dirpath, name))`, prune `name` from `dirnames` (never recurse), emit a fact with `is_symlink: True`, `size_bytes: 0`, and `ext: ""`, and do **not** increment `total_dirs`.
3. **Normal directory**: Retain `name` in `dirnames` and increment `total_dirs` by `1`.

### 2.2 Canonical `fact_id` Formula (`SPEC-FT-03`)
Every fact's `fact_id` MUST be computed by `_compute_fact_id(posix_path)` as:
```python
hashlib.sha1(posix_path.encode("utf-8")).hexdigest()[:12]
```
- Deterministic 12-character lowercase hexadecimal string derived from the UTF-8 encoding of the normalized relative POSIX path (`data["path"]`).
- Strictly unprefixed and colon-free (never contains `:`), so downstream `[type:fact_id]` citations resolve cleanly to `[files:<sha1_12>]`.

### 2.3 Bounded `pack` Serialization & Deterministic Byte-Budget Backoff (`SPEC-FT-04`)
- Compact UTF-8 serialization formula:
  ```python
  json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
  ```
- Exact totals (`total_files`, `total_dirs`, `total_bytes`, `ignored_dirs_count`) are computed once and never altered.
- `top_extensions` holds up to `PACK_TOP_K` (`10`) `[ext, count]` pairs sorted by `(-count, ext)`.
- `top_dirs` holds up to `PACK_TOP_K` (`10`) `[dir, file_count]` pairs sorted by `(-file_count, dir)`.
- If serialized `pack` exceeds `4096` bytes, `_trim_pack_to_budget` pops tail entries from `top_dirs` first, then from `top_extensions`, until `len(serialized) <= 4096` bytes.

## 3. Function Decomposition (Locked in `function_lock.json`)

| Function | Visibility | CC | Nesting | Lines | Responsibility |
|---|---|---|---|---|---|
| `collect_files` | `public` | 3 | 1 | 22 | Entrypoint orchestrating validation, `os.walk(..., followlinks=False)`, sorting, `pack` build, and v3 envelope return (`SPEC-FT-01`..`SPEC-FT-05`). |
| `_resolve_repo_root` | `helper` | 5 | 1 | 10 | Validate `repo_root` is a non-empty `str` or `Path` pointing to an existing directory; raise `ValueError` otherwise (`SPEC-FT-05`). |
| `_build_ignore_set` | `helper` | 3 | 1 | 8 | Validate `extra_ignores` entries are strings and merge with `DEFAULT_IGNORE_DIRS` (`SPEC-FT-02`). |
| `_to_posix_rel` | `helper` | 2 | 1 | 7 | Convert an absolute/OS path under `root` into a normalized POSIX relative path (`"/"` separators; `"."` for root) (`SPEC-FT-03`). |
| `_compute_fact_id` | `helper` | 1 | 0 | 3 | Compute `hashlib.sha1(posix_path.encode("utf-8")).hexdigest()[:12]` (`SPEC-FT-03`). |
| `_extract_ext` | `helper` | 1 | 0 | 3 | Return `Path(filename).suffix.lower()` (empty string `""` when no extension or dotfile) (`SPEC-FT-03`). |
| `_make_fact` | `helper` | 2 | 0 | 14 | Assemble canonical fact dict `{fact_id, source_ref, data: {path, dir, ext, size_bytes, is_symlink}}` (`SPEC-FT-03`). |
| `_make_walk_error_handler` | `helper` | 3 | 1 | 9 | Build `os.walk` `onerror` callback recording `{"item": posix_rel, "reason": "<ExcType>: <msg>"}` into `unchecked` (`SPEC-FT-05`). |
| `_partition_dirnames` | `helper` | 4 | 2 | 16 | Sort `dirnames`, apply ignore-before-symlink pruning, emit symlink-dir facts, mutate `dirnames[:]`, update `ignored_dirs_count` and `total_dirs` (`SPEC-FT-02`). |
| `_collect_file_entry` | `helper` | 4 | 1 | 16 | Emit symlink-file fact (`size_bytes=0`, `is_symlink=True`) or `os.lstat` regular file; on `OSError`, record in `unchecked` without crashing (`SPEC-FT-02`, `SPEC-FT-03`, `SPEC-FT-05`). |
| `_process_filenames` | `helper` | 2 | 1 | 4 | Iterate `sorted(filenames)` and delegate each entry to `_collect_file_entry` (`SPEC-FT-02`). |
| `_pack_byte_size` | `helper` | 1 | 0 | 4 | Measure UTF-8 byte length of compact sorted JSON serialization of `pack` (`SPEC-FT-04`). |
| `_trim_pack_to_budget` | `helper` | 4 | 2 | 7 | Deterministically pop tail entries from `top_dirs` first, then `top_extensions`, until `_pack_byte_size(pack) <= max_bytes` (`SPEC-FT-04`). |
| `_build_pack` | `helper` | 4 | 1 | 18 | Aggregate `ext_counts` and `dir_counts` from `facts`, build sorted top-10 lists and exact totals, and run `_trim_pack_to_budget` (`SPEC-FT-04`). |

## 4. Detailed Contracts

### 4.1 `collect_files(repo_root: str | Path, *, extra_ignores: tuple[str, ...] = ()) -> dict[str, object]`
- **Inputs**:
  - `repo_root`: existing directory path (`str` or `Path`). Invalid type, empty/whitespace string, missing path, or non-directory raises `ValueError`.
  - `extra_ignores`: optional tuple of directory basenames to ignore in addition to `DEFAULT_IGNORE_DIRS`.
- **Traversal**:
  - `os.walk(root, topdown=True, onerror=on_error, followlinks=False)`.
  - Every directory level processes `_partition_dirnames` before `_process_filenames`.
- **Sorting & Determinism**:
  - `facts` sorted ascending by `fact["data"]["path"]`.
  - `unchecked` sorted ascending by `(entry["item"], entry["reason"])`.
- **Output Envelope**:
  ```json
  {
    "type": "files",
    "status": "ok | partial",
    "provider": "os.walk",
    "unchecked": [{"item": "<posix_rel_path>", "reason": "<error_summary>"}],
    "pack": {
      "total_files": 0,
      "total_dirs": 0,
      "total_bytes": 0,
      "ignored_dirs_count": 0,
      "top_extensions": [],
      "top_dirs": []
    },
    "facts": [
      {
        "fact_id": "<sha1_12>",
        "source_ref": "<posix_rel_path>",
        "data": {
          "path": "<posix_rel_path>",
          "dir": "<posix_parent_or_dot>",
          "ext": "<lowercase_ext_or_empty>",
          "size_bytes": 0,
          "is_symlink": false
        }
      }
    ]
  }
  ```
- **Status Rule**: `status` is `"partial"` if `unchecked` is non-empty, otherwise `"ok"`.

## 5. Non-Goals & Boundary Guarantees
- Zero third-party dependencies (Python 3.11+ stdlib only).
- Read-only filesystem inspection; never mutates `repo_root`.
- Never reads file contents, parses code, or emits heuristic classifications/conclusions.
