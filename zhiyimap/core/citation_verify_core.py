"""Layer 2 format-agnostic anti-hallucination citation verifier for Zhiyimap v3."""

from __future__ import annotations

import re

__all__ = ["verify_citations"]

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?(?:```|\Z)")
_VALID_CITATION_RE = re.compile(r"\[([a-z][a-z0-9_]*):([A-Za-z0-9._-]+)\]")
_MALFORMED_CITATION_RE = re.compile(
    r"\[(?:[a-z][a-z0-9_]*:|:[A-Za-z0-9._-]+|[a-z][a-z0-9_]*:[A-Za-z0-9._-]+:[^\s\[\]]*)\]"
)


def verify_citations(
    catalog: dict[str, object], text: str, *, min_citations: int = 0
) -> dict[str, object]:
    fact_index = _build_fact_index(catalog)
    validated_text = _validate_text(text)
    validated_min = _validate_min_citations(min_citations)
    cleaned = _strip_fenced_code_blocks(validated_text)
    extracted = _extract_citations(cleaned)
    malformed = _extract_malformed(cleaned)
    valid, missing = _partition_citations(extracted, fact_index)
    total_citations = len(extracted)
    ok = not missing and not malformed and total_citations >= validated_min
    return {
        "ok": ok,
        "total_citations": total_citations,
        "unique_valid": len(valid),
        "valid": valid,
        "missing": missing,
        "malformed": malformed,
        "min_citations": validated_min,
    }


def _build_fact_index(catalog: object) -> dict[str, set[str]]:
    if not isinstance(catalog, dict):
        raise ValueError("catalog must be a dict")
    if catalog.get("schema_version") != "3.0":
        raise ValueError("catalog schema_version must be '3.0'")
    types = catalog.get("types")
    if not isinstance(types, dict):
        raise ValueError("catalog['types'] must be a dict")
    index: dict[str, set[str]] = {}
    for type_id, envelope in types.items():
        if not all((isinstance(type_id, str), type_id)):
            raise ValueError("catalog['types'] keys must be non-empty strings")
        index[type_id] = _extract_type_fact_ids(type_id, envelope)
    return index


def _extract_type_fact_ids(type_id: str, envelope: object) -> set[str]:
    if not isinstance(envelope, dict):
        raise ValueError(f"envelope for type '{type_id}' must be a dict")
    facts = envelope.get("facts")
    if not isinstance(facts, list):
        raise ValueError(f"facts for type '{type_id}' must be a list")
    fact_ids: set[str] = set()
    for fact in facts:
        if not isinstance(fact, dict):
            raise ValueError(f"each fact for type '{type_id}' must be a dict")
        fact_id = fact.get("fact_id")
        if not all((isinstance(fact_id, str), fact_id)):
            raise ValueError(f"fact_id for type '{type_id}' must be a non-empty str")
        fact_ids.add(fact_id)
    return fact_ids


def _validate_text(text: object) -> str:
    if not isinstance(text, str):
        raise ValueError("text must be a str")
    return text


def _validate_min_citations(min_citations: object) -> int:
    if isinstance(min_citations, bool) or not isinstance(min_citations, int) or min_citations < 0:
        raise ValueError("min_citations must be a non-negative int")
    return min_citations


def _strip_fenced_code_blocks(text: str) -> str:
    return _FENCED_CODE_RE.sub(" ", text)


def _extract_citations(cleaned_text: str) -> list[tuple[str, str]]:
    return _VALID_CITATION_RE.findall(cleaned_text)


def _extract_malformed(cleaned_text: str) -> list[str]:
    return sorted(set(_MALFORMED_CITATION_RE.findall(cleaned_text)))


def _partition_citations(
    extracted: list[tuple[str, str]], fact_index: dict[str, set[str]]
) -> tuple[list[str], list[dict[str, str]]]:
    valid: list[str] = []
    missing: list[dict[str, str]] = []
    for type_id, fact_id in set(extracted):
        citation = f"{type_id}:{fact_id}"
        reason = _classify_citation(type_id, fact_id, fact_index)
        if reason is None:
            valid.append(citation)
        else:
            missing.append({"citation": citation, "reason": reason})
    valid.sort()
    missing.sort(key=lambda item: item["citation"])
    return valid, missing


def _classify_citation(
    type_id: str, fact_id: str, fact_index: dict[str, set[str]]
) -> str | None:
    if type_id not in fact_index:
        return "unknown_type"
    if fact_id not in fact_index[type_id]:
        return "unknown_fact_id"
    return None
