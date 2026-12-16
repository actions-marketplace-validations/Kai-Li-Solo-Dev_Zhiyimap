from __future__ import annotations

import copy
import json

SCHEMA_VERSION: str = "3.0"
DEFAULT_MAX_LIST_ITEMS: int = 10
DEFAULT_MAX_PACK_BYTES: int = 4096
_ENVELOPE_KEYS: frozenset[str] = frozenset(
    {"type", "status", "provider", "unchecked", "pack", "facts"}
)
_VALID_STATUSES: frozenset[str] = frozenset({"ok", "partial", "unavailable"})
_UNCHECKED_KEYS: frozenset[str] = frozenset({"item", "reason"})
_FACT_KEYS: frozenset[str] = frozenset({"fact_id", "source_ref", "data"})


def _extract_type_label(envelope: dict[str, object]) -> str:
    raw = envelope.get("type")
    if isinstance(raw, str) and raw.strip():
        return raw
    return "<unknown>"


def _require_non_empty_str(
    value: object, field_name: str, type_id: str | None = None
) -> str:
    if isinstance(value, str) and value.strip():
        return value
    prefix = f"Type '{type_id}': " if type_id is not None else ""
    raise ValueError(f"{prefix}{field_name} must be a non-empty string")


def _require_positive_int(value: object, field_name: str, type_id: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"Type '{type_id}': {field_name} must be a positive integer")
    return value


def _validate_unchecked_entry(type_id: str, entry: object, index: int) -> None:
    if not isinstance(entry, dict):
        raise ValueError(f"Type '{type_id}': unchecked[{index}] must be a dict")
    if set(entry.keys()) != _UNCHECKED_KEYS:
        raise ValueError(
            f"Type '{type_id}': unchecked[{index}] must have keys item, reason"
        )
    _require_non_empty_str(entry["item"], f"unchecked[{index}].item", type_id)
    _require_non_empty_str(entry["reason"], f"unchecked[{index}].reason", type_id)


def _validate_unchecked_list(type_id: str, unchecked: object) -> None:
    if not isinstance(unchecked, list):
        raise ValueError(f"Type '{type_id}': unchecked must be a list")
    for index, entry in enumerate(unchecked):
        _validate_unchecked_entry(type_id, entry, index)


def _validate_fact_entry(type_id: str, fact: object, index: int) -> str:
    if not isinstance(fact, dict):
        raise ValueError(f"Type '{type_id}': facts[{index}] must be a dict")
    if set(fact.keys()) != _FACT_KEYS:
        raise ValueError(
            f"Type '{type_id}': facts[{index}] must have keys fact_id, source_ref, data"
        )
    fact_id = _require_non_empty_str(fact["fact_id"], f"facts[{index}].fact_id", type_id)
    if ":" in fact_id:
        raise ValueError(f"Type '{type_id}': facts[{index}].fact_id must not contain ':'")
    if not isinstance(fact["source_ref"], str):
        raise ValueError(f"Type '{type_id}': facts[{index}].source_ref must be a str")
    if not isinstance(fact["data"], dict):
        raise ValueError(f"Type '{type_id}': facts[{index}].data must be a dict")
    return fact_id


def _validate_facts_list(type_id: str, facts: object) -> None:
    if not isinstance(facts, list):
        raise ValueError(f"Type '{type_id}': facts must be a list")
    seen_ids: set[str] = set()
    for index, fact in enumerate(facts):
        fact_id = _validate_fact_entry(type_id, fact, index)
        if fact_id in seen_ids:
            raise ValueError(f"Type '{type_id}': duplicate fact_id '{fact_id}'")
        seen_ids.add(fact_id)


def validate_type_envelope(envelope: object) -> dict[str, object]:
    if not isinstance(envelope, dict):
        raise ValueError("Type '<unknown>': envelope must be a dict")
    type_id = _extract_type_label(envelope)
    if set(envelope.keys()) != _ENVELOPE_KEYS:
        raise ValueError(
            f"Type '{type_id}': envelope keys must match {sorted(_ENVELOPE_KEYS)}"
        )
    _require_non_empty_str(envelope["type"], "type", type_id)
    _require_non_empty_str(envelope["provider"], "provider", type_id)
    status = envelope["status"]
    if not isinstance(status, str) or status not in _VALID_STATUSES:
        raise ValueError(f"Type '{type_id}': invalid status {status!r}")
    if not isinstance(envelope["pack"], dict):
        raise ValueError(f"Type '{type_id}': pack must be a dict")
    _validate_unchecked_list(type_id, envelope["unchecked"])
    _validate_facts_list(type_id, envelope["facts"])
    return envelope


def _validate_pack_bytes(
    type_id: str, pack: dict[str, object], max_pack_bytes: int
) -> None:
    try:
        encoded = json.dumps(
            pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Type '{type_id}': pack is not JSON-serializable: {exc}") from exc
    if len(encoded) > max_pack_bytes:
        raise ValueError(
            f"Type '{type_id}': pack exceeds byte budget ({len(encoded)} > {max_pack_bytes})"
        )


def _check_pack_lists(
    type_id: str, node: object, max_list_items: int, path: str
) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            _check_pack_lists(type_id, value, max_list_items, f"{path}.{key}")
        return
    if not isinstance(node, (list, tuple)):
        return
    if len(node) > max_list_items:
        raise ValueError(f"Type '{type_id}': '{path}' has {len(node)} > {max_list_items}")
    for index, item in enumerate(node):
        _check_pack_lists(type_id, item, max_list_items, f"{path}[{index}]")


def validate_pack_budget(
    type_id: str,
    pack: dict[str, object],
    *,
    max_list_items: int = DEFAULT_MAX_LIST_ITEMS,
    max_pack_bytes: int = DEFAULT_MAX_PACK_BYTES,
) -> None:
    clean_type = _require_non_empty_str(type_id, "type_id")
    if not isinstance(pack, dict):
        raise ValueError(f"Type '{clean_type}': pack must be a dict")
    list_limit = _require_positive_int(max_list_items, "max_list_items", clean_type)
    byte_limit = _require_positive_int(max_pack_bytes, "max_pack_bytes", clean_type)
    _validate_pack_bytes(clean_type, pack, byte_limit)
    _check_pack_lists(clean_type, pack, list_limit, "pack")


def _validate_registered_types(registered_types: object) -> list[str]:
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


def _index_envelopes(
    envelopes: object, registered_set: frozenset[str]
) -> dict[str, dict[str, object]]:
    if not isinstance(envelopes, (list, tuple)):
        raise ValueError("envelopes must be a list or tuple")
    indexed: dict[str, dict[str, object]] = {}
    for envelope in envelopes:
        validated = validate_type_envelope(envelope)
        type_id = str(validated["type"])
        validate_pack_budget(type_id, validated["pack"])  # type: ignore[arg-type]
        if type_id not in registered_set:
            raise ValueError(f"Unregistered type '{type_id}'")
        if type_id in indexed:
            raise ValueError(f"Duplicate envelope for type '{type_id}'")
        indexed[type_id] = copy.deepcopy(validated)
    return indexed


def assemble_catalog(
    envelopes: list[dict[str, object]] | tuple[dict[str, object], ...],
    *,
    registered_types: tuple[str, ...] | list[str],
    repo_name: str,
    generated_at: str,
) -> dict[str, object]:
    clean_repo = _require_non_empty_str(repo_name, "repo_name")
    clean_generated = _require_non_empty_str(generated_at, "generated_at")
    normalized_types = _validate_registered_types(registered_types)
    indexed = _index_envelopes(envelopes, frozenset(normalized_types))
    missing = [t for t in normalized_types if t not in indexed]
    if missing:
        raise ValueError(f"Missing registered types: {', '.join(missing)}")
    return {
        "schema_version": SCHEMA_VERSION,
        "repo_name": clean_repo,
        "generated_at": clean_generated,
        "registered_types": normalized_types,
        "types": {t: indexed[t] for t in normalized_types},
    }
