from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

TYPE_ID: str = "specs"
PROVIDER: str = "structured_spec_reader"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
SPEC_DIR_PREFIXES: tuple[str, ...] = ("specs/", "adr/", "docs/specs/", "docs/adr/")
SPEC_ID_RE: re.Pattern[str] = re.compile(
    r"\b(?:SPEC|REQ|ACC|ADR)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b"
)


def _resolve_repo_root(repo_root: str | Path) -> Path:
    if not isinstance(repo_root, (str, Path)):
        raise ValueError("repo_root must be a str or Path")
    if isinstance(repo_root, str) and not repo_root.strip():
        raise ValueError("repo_root must be a non-empty string")
    resolved = Path(repo_root).resolve()
    if not resolved.is_dir():
        raise ValueError(f"repo_root is not an existing directory: {repo_root}")
    return resolved


def _validate_files_envelope(files_envelope: dict[str, object]) -> list[object]:
    if not isinstance(files_envelope, dict):
        raise ValueError("files_envelope must be a dict")
    if files_envelope.get("type") != "files":
        raise ValueError("files_envelope['type'] must be 'files'")
    facts = files_envelope.get("facts")
    if not isinstance(facts, list):
        raise ValueError("files_envelope['facts'] must be a list")
    return facts


def _extract_file_entry(fact: object) -> tuple[str, bool]:
    if not isinstance(fact, dict):
        raise ValueError("each files_envelope fact must be a dict")
    data = fact.get("data")
    if not isinstance(data, dict):
        raise ValueError("files_envelope fact missing dict 'data'")
    path = data.get("path")
    if not isinstance(path, str) or not path.strip():
        raise ValueError("files_envelope fact missing non-empty string 'path'")
    return path, bool(data.get("is_symlink", False))


def _classify_unit_path(posix_path: str) -> str | None:
    parts = posix_path.split("/")
    if len(parts) != 3 or parts[0] != "units" or not parts[1]:
        return None
    if parts[2] == "spec.md":
        return "markdown"
    if parts[2] == "acceptance.json":
        return "acceptance"
    return None


def _classify_spec_path(posix_path: str) -> str | None:
    if posix_path == "structure_map.md":
        return "markdown"
    if posix_path.endswith(".md") and posix_path.startswith(SPEC_DIR_PREFIXES):
        return "markdown"
    return _classify_unit_path(posix_path)


def _compute_fact_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _extract_markdown_ids(text: str) -> dict[str, int]:
    seen: dict[str, int] = {}
    for lineno, line in enumerate(text.splitlines(), start=1):
        for spec_id in SPEC_ID_RE.findall(line):
            seen.setdefault(spec_id, lineno)
    return seen


def _extract_case_ids(entry: object, seen: dict[str, int]) -> None:
    if not isinstance(entry, dict):
        return
    for key in ("id", "spec_id"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            seen.setdefault(val.strip(), 0)


def _extract_acceptance_ids(text: str) -> dict[str, int]:
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("acceptance.json root must be a JSON object")
    cases = payload.get("cases", [])
    if not isinstance(cases, list):
        raise ValueError("acceptance.json 'cases' must be a list")
    seen: dict[str, int] = {}
    for entry in cases:
        _extract_case_ids(entry, seen)
    return seen


def _make_spec_file_fact(posix_path: str, id_count: int) -> dict[str, object]:
    return {
        "fact_id": _compute_fact_id(f"file:{posix_path}"),
        "source_ref": posix_path,
        "data": {
            "kind": "spec_file",
            "path": posix_path,
            "id_count": id_count,
        },
    }


def _make_spec_id_fact(posix_path: str, spec_id: str, line: int) -> dict[str, object]:
    return {
        "fact_id": _compute_fact_id(f"id:{posix_path}:{spec_id}"),
        "source_ref": posix_path,
        "data": {
            "kind": "spec_id",
            "path": posix_path,
            "spec_id": spec_id,
            "line": line,
        },
    }


def _fact_sort_key(fact: dict[str, object]) -> tuple[str, str, int, str]:
    data: dict[str, object] = fact["data"]  # type: ignore[assignment]
    return (
        str(data["path"]),
        str(data["kind"]),
        int(data.get("line", 0)),  # type: ignore[arg-type]
        str(data.get("spec_id", "")),
    )


def _parse_spec_file(root: Path, posix_path: str, kind: str) -> dict[str, int]:
    text = (root / posix_path).read_text(encoding="utf-8")
    if kind == "acceptance":
        return _extract_acceptance_ids(text)
    return _extract_markdown_ids(text)


def _process_file_fact(
    root: Path, fact: object, facts: list[dict[str, object]],
    unchecked: list[dict[str, str]], file_counts: list[tuple[str, int]],
    all_spec_ids: list[str],
) -> int:
    posix_path, is_symlink = _extract_file_entry(fact)
    if is_symlink:
        return 0
    kind = _classify_spec_path(posix_path)
    if kind is None:
        return 0
    try:
        extracted = _parse_spec_file(root, posix_path, kind)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        unchecked.append({"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"})
        return 0
    facts.append(_make_spec_file_fact(posix_path, len(extracted)))
    file_counts.append((posix_path, len(extracted)))
    for spec_id, line in extracted.items():
        facts.append(_make_spec_id_fact(posix_path, spec_id, line))
        all_spec_ids.append(spec_id)
    return 1


def _determine_status(succeeded_files: int, unchecked: list[dict[str, str]]) -> str:
    if not unchecked:
        return "ok"
    if succeeded_files == 0:
        return "unavailable"
    return "partial"


def _pack_byte_size(pack: dict[str, object]) -> int:
    encoded = json.dumps(
        pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return len(encoded)


def _trim_pack_to_budget(pack: dict[str, object], max_bytes: int = PACK_MAX_BYTES) -> None:
    for field in ("sample_spec_ids", "top_spec_files"):
        items = pack[field]
        while items and _pack_byte_size(pack) > max_bytes:
            items.pop()  # type: ignore[union-attr]


def _build_pack(
    file_counts: list[tuple[str, int]], all_spec_ids: list[str]
) -> dict[str, object]:
    ordered_files = sorted(file_counts, key=lambda item: (-item[1], item[0]))
    top_spec_files = [[path, count] for path, count in ordered_files[:PACK_TOP_K]]
    sample_spec_ids = sorted(set(all_spec_ids))[:PACK_TOP_K]
    pack: dict[str, object] = {
        "total_spec_files": len(file_counts),
        "total_spec_ids": len(all_spec_ids),
        "top_spec_files": top_spec_files,
        "sample_spec_ids": sample_spec_ids,
    }
    _trim_pack_to_budget(pack, PACK_MAX_BYTES)
    return pack


def collect_specs(repo_root: str | Path, files_envelope: dict[str, object]) -> dict[str, object]:
    root = _resolve_repo_root(repo_root)
    raw_facts = _validate_files_envelope(files_envelope)
    facts: list[dict[str, object]] = []
    unchecked: list[dict[str, str]] = []
    file_counts: list[tuple[str, int]] = []
    all_spec_ids: list[str] = []
    succeeded_files = 0
    for fact in raw_facts:
        succeeded_files += _process_file_fact(
            root, fact, facts, unchecked, file_counts, all_spec_ids
        )
    facts.sort(key=_fact_sort_key)
    unchecked.sort(key=lambda entry: (entry["item"], entry["reason"]))
    return {
        "type": TYPE_ID,
        "status": _determine_status(succeeded_files, unchecked),
        "provider": PROVIDER,
        "unchecked": unchecked,
        "pack": _build_pack(file_counts, all_spec_ids),
        "facts": facts,
    }
