"""Unit tests for zhiyimap.core.citation_verify_core."""

from __future__ import annotations

import copy
import pytest

from zhiyimap.core import citation_verify_core
from zhiyimap.core.citation_verify_core import verify_citations


def _make_catalog(types: dict[object, object]) -> dict[str, object]:
    return {"schema_version": "3.0", "types": types}


def _make_envelope(type_id: str, fact_ids: list[str]) -> dict[str, object]:
    return {
        "type": type_id,
        "status": "ok",
        "provider": "test_provider",
        "unchecked": [],
        "pack": {},
        "facts": [{"fact_id": fid, "source_ref": "src/a.py", "data": {}} for fid in fact_ids],
    }


def test_module_exports() -> None:
    assert citation_verify_core.__all__ == ["verify_citations"]


@pytest.mark.parametrize(
    "invalid_catalog",
    [
        None,
        "not-a-dict",
        {"schema_version": "2.2", "types": {}},
        {"types": {}},
        {"schema_version": "3.0"},
        {"schema_version": "3.0", "types": []},
        {"schema_version": "3.0", "types": {"files": "not-an-envelope"}},
        {"schema_version": "3.0", "types": {"files": {"facts": "not-a-list"}}},
        {"schema_version": "3.0", "types": {"files": {"facts": [{"fact_id": 123}]}}},
        {"schema_version": "3.0", "types": {"files": {"facts": [{"fact_id": ""}]}}},
        {"schema_version": "3.0", "types": {"files": {"facts": [{}]}}},
    ],
)
def test_rejects_wrong_schema_version_or_invalid_catalog(invalid_catalog: object) -> None:
    with pytest.raises(ValueError):
        verify_citations(invalid_catalog, "hello")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "invalid_type_key",
    ["", 123, None, ("files",)],
)
def test_rejects_empty_or_non_str_type_keys(invalid_type_key: object) -> None:
    catalog = _make_catalog({invalid_type_key: _make_envelope("files", [])})
    with pytest.raises(ValueError):
        verify_citations(catalog, "hello")


@pytest.mark.parametrize(
    "invalid_fact_element",
    ["not-a-dict", None, 42, ["f1"]],
)
def test_rejects_non_dict_elements_inside_facts(invalid_fact_element: object) -> None:
    catalog = _make_catalog(
        {
            "files": {
                "type": "files",
                "status": "ok",
                "provider": "os.walk",
                "unchecked": [],
                "pack": {},
                "facts": [invalid_fact_element],
            }
        }
    )
    with pytest.raises(ValueError):
        verify_citations(catalog, "hello")


@pytest.mark.parametrize("invalid_text", [None, 42, ["[files:f1]"], {"text": "x"}])
def test_rejects_non_string_text(invalid_text: object) -> None:
    catalog = _make_catalog({"files": _make_envelope("files", [])})
    with pytest.raises(ValueError):
        verify_citations(catalog, invalid_text)  # type: ignore[arg-type]


@pytest.mark.parametrize("invalid_min", [True, False, -1, -10, 1.5, "1", None])
def test_rejects_bool_negative_and_non_int_min_citations(invalid_min: object) -> None:
    catalog = _make_catalog({"files": _make_envelope("files", [])})
    with pytest.raises(ValueError):
        verify_citations(catalog, "", min_citations=invalid_min)  # type: ignore[arg-type]


def test_ignores_fenced_code_blocks_for_valid_and_malformed_tokens() -> None:
    catalog = _make_catalog({"files": _make_envelope("files", ["f1"])})
    text = (
        "Real ref [files:f1].\n"
        "```python\n"
        "example = '[ghost:fake_1] [files:] [:bad] [files:f1:extra]'\n"
        "```\n"
        "Trailing prose without citations."
    )
    result = verify_citations(catalog, text, min_citations=1)
    assert result == {
        "ok": True,
        "total_citations": 1,
        "unique_valid": 1,
        "valid": ["files:f1"],
        "missing": [],
        "malformed": [],
        "min_citations": 1,
    }


def test_detects_all_three_malformed_forms_deduped_and_sorted() -> None:
    catalog = _make_catalog({"files": _make_envelope("files", ["f1"])})
    text = (
        "Valid [files:f1], bad [files:f1:extra], [files:], [:f1], dup [files:], "
        "ordinary prose [Note: see docs] and [https://example.com]."
    )
    result = verify_citations(catalog, text, min_citations=1)
    assert result == {
        "ok": False,
        "total_citations": 1,
        "unique_valid": 1,
        "valid": ["files:f1"],
        "missing": [],
        "malformed": ["[:f1]", "[files:]", "[files:f1:extra]"],
        "min_citations": 1,
    }


def test_ignores_unclosed_trailing_fenced_code_block() -> None:
    catalog = _make_catalog({"files": _make_envelope("files", ["f1"])})
    text = "Cited [files:f1].\n```txt\n[ghost:unclosed] [files:]"
    result = verify_citations(catalog, text, min_citations=1)
    assert result == {
        "ok": True,
        "total_citations": 1,
        "unique_valid": 1,
        "valid": ["files:f1"],
        "missing": [],
        "malformed": [],
        "min_citations": 1,
    }


def test_inline_single_backticks_are_not_treated_as_fenced_blocks() -> None:
    catalog = _make_catalog({"files": _make_envelope("files", ["f1"])})
    text = "Inline `[files:f1]` and `[ghost:x1]`."
    result = verify_citations(catalog, text)
    assert result == {
        "ok": False,
        "total_citations": 2,
        "unique_valid": 1,
        "valid": ["files:f1"],
        "missing": [{"citation": "ghost:x1", "reason": "unknown_type"}],
        "malformed": [],
        "min_citations": 0,
    }


def test_fenced_code_replacement_prevents_adjacent_token_fusion() -> None:
    catalog = _make_catalog({"files": _make_envelope("files", ["f1"])})
    text = "[files:```code```f1]"
    result = verify_citations(catalog, text)
    assert result["total_citations"] == 0
    assert result["valid"] == []


def test_partitions_valid_unknown_type_and_unknown_fact_id_sorted_unique() -> None:
    catalog = _make_catalog(
        {
            "files": _make_envelope("files", ["f_2", "f.1-a"]),
            "specs": _make_envelope("specs", []),
        }
    )
    text = (
        "See [files:f_2], [specs:SPEC-1], [ghost:x1], [files:f.1-a], "
        "[files:f_2], [ghost:x1], [files:missing_id]."
    )
    result = verify_citations(catalog, text, min_citations=0)
    assert result == {
        "ok": False,
        "total_citations": 7,
        "unique_valid": 2,
        "valid": ["files:f.1-a", "files:f_2"],
        "missing": [
            {"citation": "files:missing_id", "reason": "unknown_fact_id"},
            {"citation": "ghost:x1", "reason": "unknown_type"},
            {"citation": "specs:SPEC-1", "reason": "unknown_fact_id"},
        ],
        "malformed": [],
        "min_citations": 0,
    }


def test_empty_text_passes_with_min_zero_and_fails_with_min_one() -> None:
    catalog = _make_catalog({"files": _make_envelope("files", [])})
    text = "Plain prose without any headings, sections, or citations."
    res_zero = verify_citations(catalog, text, min_citations=0)
    assert res_zero == {
        "ok": True,
        "total_citations": 0,
        "unique_valid": 0,
        "valid": [],
        "missing": [],
        "malformed": [],
        "min_citations": 0,
    }
    res_one = verify_citations(catalog, text, min_citations=1)
    assert res_one == {
        "ok": False,
        "total_citations": 0,
        "unique_valid": 0,
        "valid": [],
        "missing": [],
        "malformed": [],
        "min_citations": 1,
    }


def test_duplicate_valid_citations_count_toward_total_and_do_not_mutate_catalog() -> None:
    catalog = _make_catalog({"symbols": _make_envelope("symbols", ["sym_1"])})
    snapshot = copy.deepcopy(catalog)
    text = "First [symbols:sym_1] and again [symbols:sym_1]."
    result = verify_citations(catalog, text, min_citations=2)
    assert result == {
        "ok": True,
        "total_citations": 2,
        "unique_valid": 1,
        "valid": ["symbols:sym_1"],
        "missing": [],
        "malformed": [],
        "min_citations": 2,
    }
    assert catalog == snapshot


def test_sorts_valid_and_missing_lexicographically_by_citation_string() -> None:
    catalog = _make_catalog(
        {
            "a": _make_envelope("a", ["z"]),
            "a0": _make_envelope("a0", ["x"]),
        }
    )
    text = "[a:z] [a0:x] [a:miss] [a0:miss]"
    result = verify_citations(catalog, text)
    assert result["valid"] == ["a0:x", "a:z"]
    assert result["missing"] == [
        {"citation": "a0:miss", "reason": "unknown_fact_id"},
        {"citation": "a:miss", "reason": "unknown_fact_id"},
    ]
