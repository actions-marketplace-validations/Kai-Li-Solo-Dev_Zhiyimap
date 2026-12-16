from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

TYPE_ID: str = "imports"
PROVIDER: str = "python.ast"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
NON_PY_CODE_EXTS: frozenset[str] = frozenset({
    ".c", ".h", ".cc", ".cpp", ".hpp", ".cu", ".cuh", ".rs", ".go",
    ".js", ".ts", ".tsx", ".jsx", ".cs", ".java", ".gd", ".glsl", ".hlsl",
})


def _resolve_repo_root(repo_root: str | Path) -> Path:
    if not isinstance(repo_root, (str, Path)):
        raise ValueError("repo_root must be a str or Path")
    if isinstance(repo_root, str) and not repo_root.strip():
        raise ValueError("repo_root must be a non-empty path")
    resolved = Path(repo_root).resolve()
    if not resolved.is_dir():
        raise ValueError(f"repo_root is not an existing directory: {repo_root}")
    return resolved


def _validate_files_envelope(files_envelope: object) -> list[object]:
    if not isinstance(files_envelope, dict):
        raise ValueError("files_envelope must be a dict")
    if files_envelope.get("type") != "files":
        raise ValueError("files_envelope type must be 'files'")
    facts = files_envelope.get("facts")
    if not isinstance(facts, list):
        raise ValueError("files_envelope facts must be a list")
    return facts


def _extract_file_entry(fact: object) -> tuple[str, str, bool]:
    if not isinstance(fact, dict):
        raise ValueError("files_envelope fact must be a dict")
    data = fact.get("data")
    if not isinstance(data, dict):
        raise ValueError("files_envelope fact data must be a dict")
    raw_path = data.get("path")
    if (isinstance(raw_path, str), bool(str(raw_path).strip())) != (True, True):
        raise ValueError("files_envelope fact data.path must be a non-empty str")
    ext = str(data.get("ext", Path(raw_path).suffix)).lower()
    return raw_path, ext, bool(data.get("is_symlink", False))


def _compute_fact_id(posix_path: str, target: str) -> str:
    payload = f"{posix_path}->{target}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()[:12]


def _record_edge(edges: dict[str, tuple[int, str]], target: str, kind: str, line: int) -> None:
    candidate = (line, kind)
    existing = edges.get(target)
    if existing is None or candidate < existing:
        edges[target] = candidate


def _collect_import_aliases(edges: dict[str, tuple[int, str]], node: ast.Import) -> None:
    for alias in node.names:
        _record_edge(edges, alias.name, "import", node.lineno)


def _extract_edges_from_tree(tree: ast.AST) -> dict[str, tuple[int, str]]:
    edges: dict[str, tuple[int, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _collect_import_aliases(edges, node)
        if isinstance(node, ast.ImportFrom):
            target = ("." * node.level) + {None: ""}.get(node.module, node.module)
            _record_edge(edges, target, "from_import", node.lineno)
    return edges


def _make_fact(posix_path: str, target: str, kind: str, line: int) -> dict[str, object]:
    return {
        "fact_id": _compute_fact_id(posix_path, target),
        "source_ref": posix_path,
        "data": {
            "path": posix_path,
            "target": target,
            "kind": kind,
            "line": line,
        },
    }


def _parse_python_file(
    root: Path, posix_path: str, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    try:
        raw_bytes = (root / posix_path).read_bytes()
        tree = ast.parse(raw_bytes, filename=posix_path)
    except (OSError, SyntaxError, ValueError) as exc:
        unchecked.append({"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"})
        return 0
    edges = _extract_edges_from_tree(tree)
    for target, (line, kind) in sorted(edges.items()):
        facts.append(_make_fact(posix_path, target, kind, line))
    return 1


def _process_file_fact(
    root: Path, fact: object, facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> int:
    posix_path, ext, is_symlink = _extract_file_entry(fact)
    if is_symlink:
        return 0
    if ext == ".py":
        return _parse_python_file(root, posix_path, facts, unchecked)
    if ext in NON_PY_CODE_EXTS:
        unchecked.append({"item": posix_path, "reason": f"no_language_provider:{ext}"})
    return 0


def _determine_status(parsed_files: int, unchecked: list[dict[str, str]]) -> str:
    if not unchecked:
        return "ok"
    if parsed_files == 0:
        return "unavailable"
    return "partial"


def _pack_byte_size(pack: dict[str, object]) -> int:
    encoded = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return len(encoded.encode("utf-8"))


def _trim_pack_to_budget(pack: dict[str, object], max_bytes: int = PACK_MAX_BYTES) -> None:
    for field in ("top_fan_out", "top_fan_in"):
        items = pack[field]
        while items and _pack_byte_size(pack) > max_bytes:
            items.pop()


def _build_pack(facts: list[dict[str, object]], parsed_files: int) -> dict[str, object]:
    fan_in: dict[str, int] = {}
    fan_out: dict[str, int] = {}
    for fact in facts:
        data = fact["data"]
        fan_in[data["target"]] = fan_in.get(data["target"], 0) + 1
        fan_out[data["path"]] = fan_out.get(data["path"], 0) + 1
    top_in = [[k, v] for k, v in sorted(fan_in.items(), key=lambda kv: (-kv[1], kv[0]))[:PACK_TOP_K]]
    top_out = [[k, v] for k, v in sorted(fan_out.items(), key=lambda kv: (-kv[1], kv[0]))[:PACK_TOP_K]]
    pack: dict[str, object] = {
        "total_edges": len(facts),
        "parsed_files": parsed_files,
        "unique_targets": len(fan_in),
        "top_fan_in": top_in,
        "top_fan_out": top_out,
    }
    _trim_pack_to_budget(pack)
    return pack


def collect_imports(
    repo_root: str | Path, files_envelope: dict[str, object]
) -> dict[str, object]:
    root = _resolve_repo_root(repo_root)
    file_facts = _validate_files_envelope(files_envelope)
    facts: list[dict[str, object]] = []
    unchecked: list[dict[str, str]] = []
    parsed_files = 0
    for entry in file_facts:
        parsed_files += _process_file_fact(root, entry, facts, unchecked)
    facts.sort(key=lambda item: (item["data"]["path"], item["data"]["target"]))
    unchecked.sort(key=lambda item: (item["item"], item["reason"]))
    return {
        "type": TYPE_ID,
        "status": _determine_status(parsed_files, unchecked),
        "provider": PROVIDER,
        "unchecked": unchecked,
        "pack": _build_pack(facts, parsed_files),
        "facts": facts,
    }
