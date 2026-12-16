from __future__ import annotations

from collections import Counter
import hashlib
import json

DEFAULT_REGISTERED_TYPES: tuple[str, ...] = (
    "files",
    "symbols",
    "imports",
    "complexity",
    "tests",
    "git_history",
    "git_status",
    "env_vars",
    "build_config",
    "ci_workflows",
    "specs",
)
MAX_PACK_LIST_ITEMS: int = 10
MAX_PACK_BYTES: int = 4096


def _require_non_empty_str(value: object, field_name: str) -> str:
    if isinstance(value, str) and value.strip():
        return value
    raise ValueError(f"{field_name} must be a non-empty string")


def _normalize_registered_types(registered_types: object) -> list[str]:
    if not isinstance(registered_types, (list, tuple)) or not registered_types:
        raise ValueError("registered_types must be a non-empty list or tuple")
    normalized: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(registered_types):
        type_id = _require_non_empty_str(item, f"registered_types[{index}]")
        if type_id in seen:
            raise ValueError(f"Duplicate registered type '{type_id}'")
        seen.add(type_id)
        normalized.append(type_id)
    return normalized


def _validate_target_type(
    value: object, reg_set: frozenset[str], label: str
) -> str:
    if isinstance(value, str) and value in reg_set:
        return value
    raise ValueError(f"{label} references unregistered type {value!r}")


def _init_buckets(
    registered_types: list[str], provider: str
) -> dict[str, dict[str, object]]:
    return {
        t: {"type": t, "provider": provider, "records": [], "unchecked": []}
        for t in registered_types
    }


def _normalize_record(record: object, label: str) -> dict[str, object]:
    if not isinstance(record, dict):
        raise ValueError(f"{label} must be a dict")
    source_ref = record.get("source_ref", "")
    if not isinstance(source_ref, str):
        raise ValueError(f"{label}.source_ref must be a str")
    data = record.get("data")
    if not isinstance(data, dict):
        raise ValueError(f"{label}.data must be a dict")
    normalized: dict[str, object] = {"source_ref": source_ref, "data": dict(data)}
    if "fact_id" in record:
        normalized["fact_id"] = record["fact_id"]
    return normalized


def _append_bucket_records(
    type_id: str, items: object, target: list[dict[str, object]]
) -> None:
    if not isinstance(items, list):
        raise ValueError(f"sources[{type_id!r}] must be a list")
    for index, item in enumerate(items):
        target.append(_normalize_record(item, f"sources[{type_id!r}][{index}]"))


def _populate_from_sources(
    sources: object, buckets: dict[str, dict[str, object]], reg_set: frozenset[str]
) -> None:
    if not isinstance(sources, dict):
        raise ValueError("sources must be a dict")
    for raw_type, items in sources.items():
        type_id = _validate_target_type(raw_type, reg_set, "sources key")
        target = buckets[type_id]["records"]
        _append_bucket_records(type_id, items, target)  # type: ignore[arg-type]


def _populate_from_records(
    records: object, buckets: dict[str, dict[str, object]], reg_set: frozenset[str]
) -> None:
    if not isinstance(records, list):
        raise ValueError("records must be a list")
    for index, entry in enumerate(records):
        if not isinstance(entry, dict):
            raise ValueError(f"records[{index}] must be a dict")
        type_id = _validate_target_type(entry.get("type"), reg_set, f"records[{index}].type")
        buckets[type_id]["records"].append(_normalize_record(entry, f"records[{index}]"))  # type: ignore[union-attr]


def _attach_unchecked(
    unchecked: object, buckets: dict[str, dict[str, object]], reg_set: frozenset[str]
) -> None:
    if not isinstance(unchecked, list):
        raise ValueError("unchecked must be a list")
    for index, entry in enumerate(unchecked):
        if not isinstance(entry, dict):
            raise ValueError(f"unchecked[{index}] must be a dict")
        type_id = _validate_target_type(entry.get("type"), reg_set, f"unchecked[{index}].type")
        item = _require_non_empty_str(entry.get("item"), f"unchecked[{index}].item")
        reason = _require_non_empty_str(entry.get("reason"), f"unchecked[{index}].reason")
        buckets[type_id]["unchecked"].append({"item": item, "reason": reason})  # type: ignore[union-attr]


def _route_dict_payload(
    payload: dict[str, object], reg_list: list[str], reg_set: frozenset[str]
) -> dict[str, dict[str, object]]:
    provider = _require_non_empty_str(payload.get("provider"), "provider")
    has_sources = "sources" in payload
    has_records = "records" in payload
    if has_sources == has_records:
        raise ValueError("Payload dict must contain exactly one of 'sources' or 'records'")
    buckets = _init_buckets(reg_list, provider)
    if has_sources:
        _populate_from_sources(payload["sources"], buckets, reg_set)
    else:
        _populate_from_records(payload["records"], buckets, reg_set)
    if "unchecked" in payload:
        _attach_unchecked(payload["unchecked"], buckets, reg_set)
    return buckets


def _normalize_compile_entry(entry: object, index: int) -> dict[str, object]:
    if not isinstance(entry, dict):
        raise ValueError(f"compile_commands[{index}] must be a dict")
    _require_non_empty_str(entry.get("directory"), f"compile_commands[{index}].directory")
    file_path = _require_non_empty_str(entry.get("file"), f"compile_commands[{index}].file")
    command = entry.get("command")
    arguments = entry.get("arguments")
    has_cmd = isinstance(command, str) and bool(command.strip())
    has_args = isinstance(arguments, list) and bool(arguments)
    if not has_cmd and not has_args:
        raise ValueError(f"compile_commands[{index}] requires non-empty command or arguments")
    return {"source_ref": file_path, "data": dict(entry)}


def _route_compile_commands(
    entries: list[object], reg_list: list[str], reg_set: frozenset[str]
) -> dict[str, dict[str, object]]:
    _validate_target_type("build_config", reg_set, "compile_commands.json")
    buckets = _init_buckets(reg_list, "compile_commands.json")
    target = buckets["build_config"]["records"]
    for index, entry in enumerate(entries):
        target.append(_normalize_compile_entry(entry, index))  # type: ignore[union-attr]
    return buckets


def _normalize_ctags_entry(entry: object, index: int) -> dict[str, object]:
    if not isinstance(entry, dict):
        raise ValueError(f"ctags[{index}] must be a dict")
    if entry.get("_type") != "tag":
        raise ValueError(f"ctags[{index}]._type must be 'tag'")
    _require_non_empty_str(entry.get("name"), f"ctags[{index}].name")
    path = _require_non_empty_str(entry.get("path"), f"ctags[{index}].path")
    _require_non_empty_str(entry.get("kind"), f"ctags[{index}].kind")
    return {"source_ref": path, "data": dict(entry)}


def _route_ctags(
    entries: list[object], reg_list: list[str], reg_set: frozenset[str]
) -> dict[str, dict[str, object]]:
    _validate_target_type("symbols", reg_set, "ctags.json")
    buckets = _init_buckets(reg_list, "ctags.json")
    target = buckets["symbols"]["records"]
    for index, entry in enumerate(entries):
        target.append(_normalize_ctags_entry(entry, index))  # type: ignore[union-attr]
    return buckets


def _route_list_payload(
    payload: list[object], reg_list: list[str], reg_set: frozenset[str]
) -> dict[str, dict[str, object]]:
    if not payload or not isinstance(payload[0], dict):
        raise ValueError("List payload must be a non-empty list of dicts")
    first = payload[0]
    if first.get("_type") == "tag":
        return _route_ctags(payload, reg_list, reg_set)
    if "directory" in first and "file" in first:
        return _route_compile_commands(payload, reg_list, reg_set)
    raise ValueError("Unrecognized list payload shape")


def route_intake(
    raw_payload: object,
    registered_types: tuple[str, ...] | list[str] = DEFAULT_REGISTERED_TYPES,
) -> dict[str, dict[str, object]]:
    reg_list = _normalize_registered_types(registered_types)
    reg_set = frozenset(reg_list)
    if isinstance(raw_payload, dict):
        return _route_dict_payload(raw_payload, reg_list, reg_set)
    if isinstance(raw_payload, list):
        return _route_list_payload(raw_payload, reg_list, reg_set)
    raise ValueError("raw_payload must be a JSON object (dict) or array (list)")


def _validate_bucket(bucket: object) -> tuple[str, str, list[object], list[object]]:
    if not isinstance(bucket, dict):
        raise ValueError("bucket must be a dict")
    type_id = _require_non_empty_str(bucket.get("type"), "bucket.type")
    provider = _require_non_empty_str(bucket.get("provider"), "bucket.provider")
    records = bucket.get("records")
    unchecked = bucket.get("unchecked")
    if not isinstance(records, list):
        raise ValueError(f"Type '{type_id}': bucket.records must be a list")
    if not isinstance(unchecked, list):
        raise ValueError(f"Type '{type_id}': bucket.unchecked must be a list")
    return type_id, provider, records, unchecked


def _normalize_bucket_unchecked(
    type_id: str, raw_unchecked: list[object]
) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for index, entry in enumerate(raw_unchecked):
        if not isinstance(entry, dict):
            raise ValueError(f"Type '{type_id}': unchecked[{index}] must be a dict")
        item = _require_non_empty_str(entry.get("item"), f"unchecked[{index}].item")
        reason = _require_non_empty_str(entry.get("reason"), f"unchecked[{index}].reason")
        normalized.append({"item": item, "reason": reason})
    return normalized


def _compute_fact_id(
    type_id: str, source_ref: str, data: dict[str, object], supplied: object
) -> str:
    if isinstance(supplied, str) and supplied.strip() and ":" not in supplied:
        return supplied
    try:
        canonical = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Type '{type_id}': fact data is not JSON-serializable: {exc}") from exc
    payload = f"{type_id}\0{source_ref}\0{canonical}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()[:12]


def _materialize_facts(
    type_id: str, records: list[object]
) -> list[dict[str, object]]:
    facts: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(records):
        rec = _normalize_record(raw, f"Type '{type_id}': records[{index}]")
        source_ref = str(rec["source_ref"])
        data = rec["data"]
        fact_id = _compute_fact_id(type_id, source_ref, data, rec.get("fact_id"))  # type: ignore[arg-type]
        if fact_id in seen_ids:
            continue
        seen_ids.add(fact_id)
        facts.append({"fact_id": fact_id, "source_ref": source_ref, "data": data})
    return facts


def _determine_status(
    facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> str:
    if not unchecked:
        return "ok"
    if not facts:
        return "unavailable"
    return "partial"


def _pack_byte_size(pack: dict[str, object]) -> int:
    encoded = json.dumps(
        pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return len(encoded)


def _shrink_pack_to_budget(pack: dict[str, object]) -> None:
    samples: list[dict[str, object]] = pack["sample_items"]  # type: ignore[assignment]
    sources: list[dict[str, object]] = pack["top_sources"]  # type: ignore[assignment]
    while samples and _pack_byte_size(pack) > MAX_PACK_BYTES:
        samples.pop()
    while sources and _pack_byte_size(pack) > MAX_PACK_BYTES:
        sources.pop()


def _build_bounded_pack(
    facts: list[dict[str, object]], unchecked: list[dict[str, str]]
) -> dict[str, object]:
    counts = Counter(str(f["source_ref"]) for f in facts if f["source_ref"])
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    top_sources = [{"source_ref": s, "count": c} for s, c in ordered[:MAX_PACK_LIST_ITEMS]]
    sample_items = [
        {"fact_id": str(f["fact_id"]), "source_ref": str(f["source_ref"])}
        for f in facts[:MAX_PACK_LIST_ITEMS]
    ]
    pack: dict[str, object] = {
        "total_facts": len(facts),
        "unchecked_count": len(unchecked),
        "top_sources": top_sources,
        "sample_items": sample_items,
    }
    _shrink_pack_to_budget(pack)
    return pack


def materialize_type_envelope(bucket: dict[str, object]) -> dict[str, object]:
    type_id, provider, raw_records, raw_unchecked = _validate_bucket(bucket)
    unchecked = _normalize_bucket_unchecked(type_id, raw_unchecked)
    facts = _materialize_facts(type_id, raw_records)
    status = _determine_status(facts, unchecked)
    pack = _build_bounded_pack(facts, unchecked)
    return {
        "type": type_id,
        "status": status,
        "provider": provider,
        "unchecked": unchecked,
        "pack": pack,
        "facts": facts,
    }


def receive_and_route(
    raw_payload: object,
    registered_types: tuple[str, ...] | list[str] = DEFAULT_REGISTERED_TYPES,
) -> list[dict[str, object]]:
    buckets = route_intake(raw_payload, registered_types=registered_types)
    return [materialize_type_envelope(bucket) for bucket in buckets.values()]
