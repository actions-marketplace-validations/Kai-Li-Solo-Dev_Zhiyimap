from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
from typing import Any

TYPE_ID: str = "complexity"
PROVIDER: str = "python.ast"
PACK_MAX_BYTES: int = 4096
PACK_TOP_K: int = 10
NON_PYTHON_CODE_EXTS: frozenset[str] = frozenset({
    ".c", ".h", ".cc", ".cpp", ".hpp", ".cu", ".cuh", ".rs", ".go",
    ".js", ".ts", ".tsx", ".jsx", ".cs", ".java", ".gd", ".glsl", ".hlsl",
})
FUNC_NODES: tuple[type[ast.AST], ...] = (ast.FunctionDef, ast.AsyncFunctionDef)
SKIP_SCOPE_NODES: tuple[type[ast.AST], ...] = (
    ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
)
BRANCH_NODES: tuple[type[ast.AST], ...] = (
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler,
    ast.With, ast.AsyncWith, ast.IfExp, ast.match_case,
)
NESTING_NODES: tuple[type[ast.AST], ...] = (
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar,
    ast.With, ast.AsyncWith, ast.Match,
)


def _resolve_repo_root(repo_root: str | Path) -> Path:
    if not isinstance(repo_root, (str, Path)):
        raise ValueError("repo_root must be a str or Path")
    if not str(repo_root).strip():
        raise ValueError("repo_root must not be empty")
    root = Path(repo_root).resolve()
    if not root.is_dir():
        raise ValueError(f"repo_root is not an existing directory: {repo_root}")
    return root


def _validate_files_envelope(files_envelope: dict[str, object]) -> list[object]:
    if not isinstance(files_envelope, dict):
        raise ValueError("files_envelope must be a dict")
    if files_envelope.get("type") != "files":
        raise ValueError("files_envelope['type'] must be 'files'")
    facts = files_envelope.get("facts")
    if not isinstance(facts, list):
        raise ValueError("files_envelope['facts'] must be a list")
    return facts


def _extract_file_entry(fact: object) -> tuple[str, str, bool]:
    if not isinstance(fact, dict) or not isinstance(fact.get("data"), dict):
        raise ValueError("files fact must be a dict with a dict 'data'")
    data = fact["data"]
    path = data.get("path")
    if not isinstance(path, str) or not path.strip():
        raise ValueError("files fact data['path'] must be a non-empty str")
    ext = str(data.get("ext", Path(path).suffix)).lower()
    return path, ext, bool(data.get("is_symlink", False))


def _resolve_file_path(root: Path, posix_path: str) -> Path:
    return root.joinpath(*posix_path.split("/"))


def _compute_fact_id(posix_path: str, qualname: str, line: int) -> str:
    return hashlib.sha1(f"{posix_path}:{qualname}:{line}".encode("utf-8")).hexdigest()[:12]


def _process_file_fact(
    root: Path, fact: object, facts: list[dict[str, object]], unchecked: list[dict[str, str]],
) -> int:
    posix_path, ext, is_symlink = _extract_file_entry(fact)
    if is_symlink:
        return 0
    if ext == ".py":
        return _parse_python_file(root, posix_path, facts, unchecked)
    if ext in NON_PYTHON_CODE_EXTS:
        unchecked.append({"item": posix_path, "reason": f"no_language_provider:{ext}"})
    return 0


def _parse_python_file(
    root: Path, posix_path: str, facts: list[dict[str, object]], unchecked: list[dict[str, str]],
) -> int:
    file_path = _resolve_file_path(root, posix_path)
    try:
        source = file_path.read_bytes()
        tree = ast.parse(source, filename=posix_path)
    except (OSError, SyntaxError, ValueError) as exc:
        unchecked.append({"item": posix_path, "reason": f"{type(exc).__name__}: {exc}"})
        return 0
    facts.extend(_extract_module_functions(tree, posix_path))
    return 1


def _extract_module_functions(tree: ast.Module, posix_path: str) -> list[dict[str, object]]:
    extracted: list[dict[str, object]] = []
    for node in tree.body:
        if isinstance(node, FUNC_NODES):
            extracted.append(_make_function_fact(posix_path, node.name, node))
        elif isinstance(node, ast.ClassDef):
            extracted.extend(
                _make_function_fact(posix_path, f"{node.name}.{item.name}", item)
                for item in node.body if isinstance(item, FUNC_NODES)
            )
    return extracted


def _make_function_fact(
    posix_path: str, qualname: str, node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> dict[str, object]:
    end_line = node.end_lineno or node.lineno
    return {
        "fact_id": _compute_fact_id(posix_path, qualname, node.lineno),
        "source_ref": posix_path,
        "data": {
            "path": posix_path,
            "qualname": qualname,
            "line": node.lineno,
            "cc": _compute_cc(node),
            "nesting": _compute_nesting(node.body, 0),
            "lines": max(1, end_line - node.lineno + 1),
        },
    }


def _node_branch_delta(node: ast.AST) -> int:
    if isinstance(node, BRANCH_NODES):
        return 1
    if isinstance(node, ast.comprehension):
        return len(node.ifs)
    if isinstance(node, ast.BoolOp):
        return max(0, len(node.values) - 1)
    return 0


def _compute_cc(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    cc = 1
    stack: list[ast.AST] = list(func_node.body)
    while stack:
        node = stack.pop()
        if isinstance(node, SKIP_SCOPE_NODES):
            continue
        cc += _node_branch_delta(node)
        stack.extend(ast.iter_child_nodes(node))
    return cc


def _is_elif_orelse(stmt: ast.AST) -> bool:
    return isinstance(stmt, ast.If) and len(stmt.orelse) == 1 and isinstance(stmt.orelse[0], ast.If)


def _child_control_blocks(stmt: ast.AST, depth: int) -> list[tuple[list[ast.stmt], int]]:
    next_depth = depth + 1
    blocks: list[tuple[list[ast.stmt], int]] = [
        (getattr(stmt, attr), next_depth) for attr in ("body", "finalbody") if hasattr(stmt, attr)
    ]
    if hasattr(stmt, "orelse"):
        blocks.append((stmt.orelse, depth if _is_elif_orelse(stmt) else next_depth))
    blocks.extend((h.body, next_depth) for h in getattr(stmt, "handlers", ()))
    blocks.extend((c.body, next_depth) for c in getattr(stmt, "cases", ()))
    return blocks


def _compute_nesting(stmts: list[ast.stmt], depth: int) -> int:
    max_depth = depth
    for stmt in stmts:
        if isinstance(stmt, NESTING_NODES):
            child_depths = [
                _compute_nesting(block, child_depth)
                for block, child_depth in _child_control_blocks(stmt, depth)
            ]
            max_depth = max(max_depth, depth + 1, *child_depths)
    return max_depth


def _determine_status(parsed_files: int, unchecked: list[dict[str, str]]) -> str:
    if not unchecked:
        return "ok"
    if parsed_files == 0:
        return "unavailable"
    return "partial"


def _pack_byte_size(pack: dict[str, object]) -> int:
    encoded = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return len(encoded.encode("utf-8"))


def _trim_pack_to_budget(pack: dict[str, object], max_bytes: int = PACK_MAX_BYTES) -> dict[str, object]:
    top_cc: list[object] = pack["top_cc"]  # type: ignore[assignment]
    while top_cc and _pack_byte_size(pack) > max_bytes:
        top_cc.pop()
    return pack


def _build_pack(facts: list[dict[str, object]], parsed_files: int) -> dict[str, object]:
    datas: list[dict[str, Any]] = [f["data"] for f in facts]  # type: ignore[misc]
    pack: dict[str, object] = {
        "total_functions": len(datas),
        "parsed_files": parsed_files,
        "max_cc": max((d["cc"] for d in datas), default=0),
        "max_nesting": max((d["nesting"] for d in datas), default=0),
        "max_lines": max((d["lines"] for d in datas), default=0),
        "top_cc": [
            [d["path"], d["qualname"], d["cc"], d["lines"]]
            for d in datas[:PACK_TOP_K]
        ],
    }
    return _trim_pack_to_budget(pack)


def collect_complexity(
    repo_root: str | Path, files_envelope: dict[str, object],
) -> dict[str, object]:
    root = _resolve_repo_root(repo_root)
    file_facts = _validate_files_envelope(files_envelope)
    facts: list[dict[str, object]] = []
    unchecked: list[dict[str, str]] = []
    parsed_files = 0
    for file_fact in file_facts:
        parsed_files += _process_file_fact(root, file_fact, facts, unchecked)
    facts.sort(key=lambda f: (-f["data"]["cc"], -f["data"]["lines"], f["data"]["path"], f["data"]["qualname"]))  # type: ignore[index]
    unchecked.sort(key=lambda u: (u["item"], u["reason"]))
    return {
        "type": TYPE_ID,
        "status": _determine_status(parsed_files, unchecked),
        "provider": PROVIDER,
        "unchecked": unchecked,
        "pack": _build_pack(facts, parsed_files),
        "facts": facts,
    }
