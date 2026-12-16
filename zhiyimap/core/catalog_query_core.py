from __future__ import annotations

import copy
import difflib
import json
from typing import NoReturn

__all__ = ["list_packs", "query_facts", "find_importers"]


def list_packs(catalog: dict[str, object]) -> dict[str, object]:
    types_map = _validate_catalog(catalog)
    order = _resolve_pack_order(catalog, types_map)
    packs = [_build_pack_entry(type_id, types_map[type_id]) for type_id in order]
    return {
        "schema_version": "3.0",
        "type_count": len(packs),
        "packs": packs,
    }


def query_facts(
    catalog: dict[str, object], types: tuple[str, ...] | list[str],
    *, path_prefix: str | None = None, query: str | None = None, limit: int = 50,
) -> dict[str, object]:
    types_map = _validate_catalog(catalog)
    req_types = _validate_requested_types(types, types_map)
    norm_prefix = _normalize_path_prefix(path_prefix)
    query_lower = _validate_query(query)
    valid_limit = _validate_limit(limit)
    matched: list[dict[str, object]] = []
    for type_id in req_types:
        matched.extend(_collect_type_matches(type_id, types_map[type_id], norm_prefix, query_lower))
    sliced = matched[:valid_limit]
    return {
        "types": req_types, "path_prefix": norm_prefix, "query": query,
        "total_matched": len(matched), "returned": len(sliced),
        "truncated": len(matched) > len(sliced), "facts": sliced,
    }


def find_importers(
    catalog: dict[str, object], target: str, *, limit: int = 50,
) -> dict[str, object]:
    types_map = _validate_catalog(catalog)
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target must be a non-empty string")
    valid_limit = _validate_limit(limit)
    facts = _get_type_facts("imports", types_map.get("imports", {"facts": []}))
    matched = [_tag_fact("imports", f) for f in facts if _fact_imports_target(f, target)]
    matched.sort(key=lambda item: str(item["fact_id"]))
    sliced = matched[:valid_limit]
    return {
        "target": target,
        "total_matched": len(matched),
        "returned": len(sliced),
        "truncated": len(matched) > len(sliced),
        "importers": sliced,
    }


def _validate_catalog(catalog: object) -> dict[str, dict[str, object]]:
    if not isinstance(catalog, dict):
        raise ValueError("catalog must be a dict")
    if catalog.get("schema_version") != "3.0":
        raise ValueError("catalog schema_version must be '3.0'")
    types_map = catalog.get("types")
    if not isinstance(types_map, dict):
        raise ValueError("catalog types must be a dict")
    return types_map


def _validate_limit(limit: object) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive integer")
    return limit


def _resolve_pack_order(
    catalog: dict[str, object], types_map: dict[str, object],
) -> list[str]:
    if "registered_types" not in catalog:
        return sorted(types_map.keys())
    reg = catalog["registered_types"]
    if not isinstance(reg, (list, tuple)):
        raise ValueError("registered_types must be a list or tuple")
    order = _validate_unique_non_empty_strings(reg, "registered_types")
    if set(order) != set(types_map.keys()):
        raise ValueError("registered_types must match catalog types keys")
    return order


def _validate_unique_non_empty_strings(
    items: list[object] | tuple[object, ...], field_name: str,
) -> list[str]:
    result: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{field_name} entries must be non-empty strings")
        if item in result:
            raise ValueError(f"{field_name} contains duplicate entry: {item!r}")
        result.append(item)
    return result


def _build_pack_entry(type_id: str, envelope: object) -> dict[str, object]:
    facts = _get_type_facts(type_id, envelope)
    assert isinstance(envelope, dict)
    unchecked, pack = envelope.get("unchecked"), envelope.get("pack")
    if not isinstance(envelope.get("status"), str) or not isinstance(envelope.get("provider"), str):
        raise ValueError(f"type {type_id!r} envelope requires string status and provider")
    if not isinstance(unchecked, list) or not isinstance(pack, dict):
        raise ValueError(f"type {type_id!r} envelope requires list unchecked and dict pack")
    return {
        "type": type_id, "status": envelope["status"], "provider": envelope["provider"],
        "unchecked": copy.deepcopy(unchecked), "pack": copy.deepcopy(pack),
        "fact_count": len(facts),
    }


def _get_type_facts(type_id: str, envelope: object) -> list[dict[str, object]]:
    if not isinstance(envelope, dict):
        raise ValueError(f"type {type_id!r} envelope must be a dict")
    facts = envelope.get("facts")
    if not isinstance(facts, list):
        raise ValueError(f"type {type_id!r} facts must be a list")
    for fact in facts:
        if not isinstance(fact, dict) or not isinstance(fact.get("fact_id"), str):
            raise ValueError(f"type {type_id!r} facts must be dicts with string fact_id")
    return facts


def _validate_requested_types(
    types: object, types_map: dict[str, object],
) -> list[str]:
    if not isinstance(types, (list, tuple)) or not types:
        raise ValueError("types must be a non-empty list or tuple of strings")
    deduped = _dedupe_non_empty_strings(types)
    for key in deduped:
        if key not in types_map:
            _raise_unknown_type_error(key, types_map)
    return deduped


def _dedupe_non_empty_strings(
    items: list[object] | tuple[object, ...],
) -> list[str]:
    result: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("types entries must be non-empty strings")
        if item not in result:
            result.append(item)
    return result


def _raise_unknown_type_error(key: str, types_map: dict[str, object]) -> NoReturn:
    matches = difflib.get_close_matches(key, sorted(types_map.keys()), n=3, cutoff=0.5)
    msg = f"unknown type key: {key!r}"
    if matches:
        msg += f"; did you mean {', '.join(matches)}?"
    raise ValueError(f"{msg} (run 'zhiyimap packs' to list available types)")


def _normalize_posix_path(raw: str) -> str:
    norm = raw.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.rstrip("/")
    return "" if norm == "." else norm


def _normalize_path_prefix(path_prefix: object) -> str | None:
    if path_prefix is None:
        return None
    if not isinstance(path_prefix, str) or not path_prefix.strip():
        raise ValueError("path_prefix must be a non-empty string")
    norm = _normalize_posix_path(path_prefix)
    if not norm:
        raise ValueError("path_prefix must not normalize to an empty path")
    return norm


def _validate_query(query: object) -> str | None:
    if query is None:
        return None
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    return query.lower()


def _collect_type_matches(
    type_id: str, envelope: object,
    norm_prefix: str | None, query_lower: str | None,
) -> list[dict[str, object]]:
    facts = _get_type_facts(type_id, envelope)
    matched = [
        _tag_fact(type_id, fact) for fact in facts
        if _matches_path_prefix(fact.get("source_ref"), norm_prefix)
        and _matches_query(fact, query_lower)
    ]
    matched.sort(key=lambda item: str(item["fact_id"]))
    return matched


def _matches_path_prefix(source_ref: object, norm_prefix: str | None) -> bool:
    if norm_prefix is None:
        return True
    if not isinstance(source_ref, str):
        return False
    norm_ref = _normalize_posix_path(source_ref)
    return norm_ref == norm_prefix or norm_ref.startswith(norm_prefix + "/")


def _matches_query(fact: dict[str, object], query_lower: str | None) -> bool:
    if query_lower is None:
        return True
    fact_id = str(fact.get("fact_id", "")).lower()
    source_ref = str(fact.get("source_ref", "")).lower()
    data_json = json.dumps(
        fact.get("data", {}), ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).lower()
    return query_lower in fact_id or query_lower in source_ref or query_lower in data_json


def _fact_imports_target(fact: dict[str, object], target: str) -> bool:
    data = fact.get("data")
    if not isinstance(data, dict):
        return False
    suffix = f".{target.lstrip('.')}"
    raw_imports = data.get("imports")
    items = list(raw_imports) if isinstance(raw_imports, (list, tuple)) else []
    items.append(data.get("target"))
    return any(f".{x.lstrip('.')}".endswith(suffix) for x in items if isinstance(x, str))


def _tag_fact(type_id: str, fact: dict[str, object]) -> dict[str, object]:
    return {
        "type": type_id,
        "fact_id": fact["fact_id"],
        "source_ref": fact.get("source_ref", ""),
        "data": copy.deepcopy(fact.get("data", {})),
    }
