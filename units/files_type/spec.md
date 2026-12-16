# Unit Spec: `files_type` (v3.0 — KP1)

- **Unit**: `files_type` (Layer 1 — Root Domain Type #1 in Top-Down DAG)
- **Target Module**: `zhiyimap/types/files_type.py`
- **Language**: Python 3.11+ (stdlib only)
- **Dependencies**: None (root of Layer 1 DAG; consumes OS directory tree read-only)
- **Complexity Ceiling**: `CC <= 6` per function (hard cap `<= 10`)

## Goal
Provide the single authoritative repository file-tree inventory Type (`type: "files"`). Own directory traversal, deterministic ignore filtering, normalized POSIX relative paths, file sizes, extensions, and symlink flags once so all downstream Layer 1 Types consume `files` read-only without re-walking the filesystem.

## Numbered Requirements
- **SPEC-FT-01 (Self-Controlled v3 Envelope)**: `collect_files(repo_root: str | Path, *, extra_ignores: tuple[str, ...] = ()) -> dict[str, object]` MUST return a complete v3 Type envelope with exact keys `{"type", "status", "provider", "unchecked", "pack", "facts"}` where `type == "files"` and `provider == "os.walk"`.
- **SPEC-FT-02 (Deterministic Traversal, Ignores & Symlinks)**: Walk `repo_root` deterministically with `os.walk(..., followlinks=False)` in sorted POSIX path order. Exclude default noise directories (`.git`, `__pycache__`, `.venv`, `venv`, `node_modules`, `.mypy_cache`, `.pytest_cache`, `.ruff_cache`, `dist`, `build`) plus any caller-supplied `extra_ignores` (prune them from `dirnames` and increment `ignored_dirs_count`). Never follow symlinks: for both symlinked files and symlinked directories (pruned from `dirnames` so they are never recursed), emit a fact entry with `is_symlink: true`, `size_bytes: 0`, and `ext` derived from filename for symlinked files or `""` for symlinked directories.
- **SPEC-FT-03 (Canonical Unprefixed File Facts)**: Every collected entry in `facts` MUST be `{"fact_id": "<sha1_12_of_posix_path>", "source_ref": "<posix_rel_path>", "data": {"path": "<posix_rel_path>", "dir": "<posix_parent_or_dot>", "ext": "<lowercase_ext_or_empty>", "size_bytes": <int>, "is_symlink": <bool>}}`, sorted ascending by `data["path"]`. `fact_id` MUST be unprefixed (no `:` character) so downstream `[type:fact_id]` citations resolve cleanly to `[files:<sha1_12>]`.
- **SPEC-FT-04 (Bounded Self-Controlled `pack` with Deterministic Byte Backoff)**: `pack` MUST stay within the v3 deterministic budget (every list field `<= 10` items; UTF-8 compact JSON `json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")` `<= 4096` bytes) and include exact totals: `total_files` (count of emitted facts), `total_dirs` (count of traversed non-ignored, non-symlink subdirectories excluding `repo_root` `.`), `total_bytes`, `ignored_dirs_count`, `top_extensions` (top `<= 10` `[ext, count]` sorted by `(-count, ext)`), and `top_dirs` (top `<= 10` `[dir, file_count]` sorted by `(-file_count, dir)`). If serialized `pack` still exceeds `4096` bytes (e.g., very long directory paths), deterministically trim tail entries from `top_dirs` first, then `top_extensions`, until `<= 4096` bytes while keeping all exact totals intact.
- **SPEC-FT-05 (Honest Error & Unchecked Disclosure)**: If `repo_root` does not exist or is not a directory, raise `ValueError`. If individual subdirectories or files fail with `OSError` / `PermissionError`, do not crash the whole scan—record `{"item": "<posix_rel_path>", "reason": "<error_summary>"}` in `unchecked` and set `status = "partial"` (otherwise `status = "ok"`).

## Boundaries & Non-Goals
- Pure Python 3.11+ stdlib only; zero third-party packages.
- Does NOT read file contents, parse code, classify "core vs tests", or emit opinions/conclusions.
- Does NOT mutate the repository filesystem.
