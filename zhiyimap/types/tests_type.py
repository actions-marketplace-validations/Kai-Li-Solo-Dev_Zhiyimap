"""Deterministic test file and test case inventory (Layer 1 — Domain Type #5)."""

import hashlib
import json
from pathlib import PurePosixPath

TYPE_ID: str = "tests"
PROVIDER: str = "top_down:files+symbols"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
EXCLUDED_BASENAMES: frozenset[str] = frozenset({"__init__.py", "conftest.py"})
TEST_DIR_SEGMENTS: frozenset[str] = frozenset({"tests", "test"})
TEST_STEM_SUFFIXES: tuple[str, ...] = ("_test", ".test", ".spec")
TEST_SYMBOL_KINDS: frozenset[str] = frozenset(
    {"function", "async_function", "method", "async_method"}
)


def _validate_envelope(
    envelope: dict[str, object], expected_type: str
) -> list[object]:
    if not isinstance(envelope, dict):
        raise ValueError(f"Expected dict envelope for {expected_type!r}")
    if envelope.get("type") != expected_type:
        raise ValueError(f"Expected envelope type {expected_type!r}")
    facts = envelope.get("facts")
    if not isinstance(facts, list):
        raise ValueError(f"Expected list 'facts' in {expected_type!r} envelope")
    return facts


def _extract_file_meta(entry: object) -> tuple[str, str, bool]:
    if not isinstance(entry, dict):
        raise ValueError("Invalid files fact entry: expected dict")
    data = entry.get("data")
    if not isinstance(data, dict):
        raise ValueError("Invalid files fact entry: missing dict 'data'")
    path = data.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("Invalid files fact entry: missing non-empty str 'path'")
    raw_ext = data.get("ext", PurePosixPath(path).suffix)
    ext = str(raw_ext).lower()
    return path, ext, bool(data.get("is_symlink", False))


def _extract_symbol_meta(entry: object) -> tuple[str, str, str, str, int]:
    if not isinstance(entry, dict):
        raise ValueError("Invalid symbols fact entry: expected dict")
    data = entry.get("data")
    if not isinstance(data, dict):
        raise ValueError("Invalid symbols fact entry: missing dict 'data'")
    path = data.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("Invalid symbols fact entry: missing non-empty str 'path'")
    name = str(data.get("name", ""))
    qualname = str(data.get("qualname", name))
    kind = str(data.get("kind", ""))
    raw_line = data.get("line", 0)
    line = raw_line if type(raw_line) is int else 0
    return path, name, qualname, kind, line


def _is_test_filename(basename: str, stem: str, ext: str) -> bool:
    if not ext or ext == ".":
        return False
    if ext == ".py" and basename.startswith("test_"):
        return True
    return stem.endswith(TEST_STEM_SUFFIXES)


def _is_test_file(path: str, ext: str) -> bool:
    posix = PurePosixPath(path)
    basename = posix.name
    if basename in EXCLUDED_BASENAMES:
        return False
    if _is_test_filename(basename, posix.stem, ext):
        return True
    if ext == ".py":
        return bool(TEST_DIR_SEGMENTS.intersection(posix.parts[:-1]))
    return False


def _compute_fact_id(payload: str) -> str:
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _index_test_symbols(
    symbol_facts: list[object],
) -> dict[str, list[tuple[str, str, int]]]:
    indexed: dict[str, list[tuple[str, str, int]]] = {}
    for entry in symbol_facts:
        path, name, qualname, kind, line = _extract_symbol_meta(entry)
        if kind in TEST_SYMBOL_KINDS and name.startswith("test_"):
            indexed.setdefault(path, []).append((name, qualname, line))
    return indexed


def _make_test_file_fact(path: str, ext: str, count: int) -> dict[str, object]:
    return {
        "fact_id": _compute_fact_id(f"file:{path}"),
        "source_ref": path,
        "data": {
            "kind": "test_file",
            "path": path,
            "ext": ext,
            "test_case_count": count,
        },
    }


def _make_test_case_fact(
    path: str, name: str, qualname: str, line: int
) -> dict[str, object]:
    return {
        "fact_id": _compute_fact_id(f"case:{path}:{qualname}"),
        "source_ref": path,
        "data": {
            "kind": "test_case",
            "path": path,
            "name": name,
            "qualname": qualname,
            "line": line,
        },
    }


def _process_file_entry(
    entry: object,
    symbols_by_path: dict[str, list[tuple[str, str, int]]],
    facts: list[dict[str, object]],
    unchecked: list[dict[str, str]],
    file_counts: list[tuple[str, int]],
) -> int:
    path, ext, is_symlink = _extract_file_meta(entry)
    if is_symlink or not _is_test_file(path, ext):
        return 0
    cases = symbols_by_path.get(path, [])
    if ext != ".py" and not cases:
        facts.append(_make_test_file_fact(path, ext, 0))
        unchecked.append({"item": path, "reason": f"no_test_symbol_provider:{ext}"})
        file_counts.append((path, 0))
        return 0
    facts.append(_make_test_file_fact(path, ext, len(cases)))
    for name, qualname, line in cases:
        facts.append(_make_test_case_fact(path, name, qualname, line))
    file_counts.append((path, len(cases)))
    return len(cases)


def _fact_sort_key(fact: dict[str, object]) -> tuple[str, str, int, str]:
    data: dict[str, object] = fact["data"]  # type: ignore[assignment]
    return (
        str(data["path"]),
        str(data["kind"]),
        int(data.get("line", 0)),  # type: ignore[arg-type]
        str(data.get("qualname", "")),
    )


def _pack_byte_size(pack: dict[str, object]) -> int:
    encoded = json.dumps(
        pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return len(encoded)


def _trim_pack_to_budget(
    pack: dict[str, object], max_bytes: int = PACK_MAX_BYTES
) -> None:
    top_files: list[list[object]] = pack["top_test_files"]  # type: ignore[assignment]
    while top_files and _pack_byte_size(pack) > max_bytes:
        top_files.pop()


def _build_pack(
    file_counts: list[tuple[str, int]], total_test_cases: int
) -> dict[str, object]:
    ordered = sorted(file_counts, key=lambda item: (-item[1], item[0]))
    top_files: list[list[object]] = [
        [path, count] for path, count in ordered[:PACK_TOP_K]
    ]
    pack: dict[str, object] = {
        "total_test_files": len(file_counts),
        "total_test_cases": total_test_cases,
        "top_test_files": top_files,
    }
    _trim_pack_to_budget(pack, PACK_MAX_BYTES)
    return pack


def collect_tests(
    files_envelope: dict[str, object], symbols_envelope: dict[str, object]
) -> dict[str, object]:
    file_facts = _validate_envelope(files_envelope, "files")
    symbol_facts = _validate_envelope(symbols_envelope, "symbols")
    symbols_by_path = _index_test_symbols(symbol_facts)
    facts: list[dict[str, object]] = []
    unchecked: list[dict[str, str]] = []
    file_counts: list[tuple[str, int]] = []
    total_cases = 0
    for entry in file_facts:
        total_cases += _process_file_entry(entry, symbols_by_path, facts, unchecked, file_counts)
    facts.sort(key=_fact_sort_key)
    unchecked.sort(key=lambda item: (item["item"], item["reason"]))
    return {
        "type": TYPE_ID,
        "status": "partial" if unchecked else "ok",
        "provider": PROVIDER,
        "unchecked": unchecked,
        "pack": _build_pack(file_counts, total_cases),
        "facts": facts,
    }
