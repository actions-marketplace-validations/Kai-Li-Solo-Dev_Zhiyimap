from __future__ import annotations

import hashlib
import json

import pytest

from zhiyimap.core.catalog_collect_core import (
    assemble_catalog,
    validate_pack_budget,
    validate_type_envelope,
)
from zhiyimap.core.intake_receiver_core import (
    DEFAULT_REGISTERED_TYPES,
    MAX_PACK_BYTES,
    MAX_PACK_LIST_ITEMS,
    materialize_type_envelope,
    receive_and_route,
    route_intake,
)


def test_ir_01_route_bucketed_multi_type_bundle() -> None:
    payload = {
        "provider": "strata_bundle_v1",
        "sources": {
            "files": [
                {"source_ref": "src/main.rs", "data": {"size": 2048, "ext": ".rs"}}
            ],
            "symbols": [
                {"source_ref": "src/main.rs", "data": {"name": "main", "kind": "function"}}
            ],
            "build_config": [
                {"source_ref": "Cargo.toml", "data": {"package": "strata", "edition": "2021"}}
            ],
        },
        "unchecked": [
            {"type": "specs", "item": "units/", "reason": "zhiyilink_not_installed"}
        ],
    }
    buckets = route_intake(raw_payload=payload)
    assert list(buckets.keys()) == list(DEFAULT_REGISTERED_TYPES)
    for type_id, bucket in buckets.items():
        assert bucket["type"] == type_id
        assert bucket["provider"] == "strata_bundle_v1"
    assert len(buckets["files"]["records"]) == 1
    assert len(buckets["symbols"]["records"]) == 1
    assert len(buckets["build_config"]["records"]) == 1
    assert len(buckets["imports"]["records"]) == 0
    assert len(buckets["specs"]["records"]) == 0
    assert len(buckets["specs"]["unchecked"]) == 1
    assert len(buckets["files"]["unchecked"]) == 0


def test_ir_02_route_flat_tagged_record_stream() -> None:
    payload = {
        "provider": "tree_sitter_cli",
        "records": [
            {
                "type": "symbols",
                "source_ref": "ggml/src/ggml-cuda.cu",
                "data": {"name": "mul_mat_q", "kind": "kernel"},
            },
            {
                "type": "imports",
                "source_ref": "ggml/src/ggml-cuda.cu",
                "data": {"target": "ggml-cuda.h", "kind": "include"},
            },
            {
                "type": "tests",
                "source_ref": "tests/test-backend-ops.cpp",
                "data": {"suite": "backend_ops"},
            },
        ],
        "unchecked": [
            {"type": "env_vars", "item": ".env", "reason": "zhiyienv_not_installed"}
        ],
    }
    buckets = route_intake(raw_payload=payload)
    assert list(buckets.keys()) == list(DEFAULT_REGISTERED_TYPES)
    assert all(b["provider"] == "tree_sitter_cli" for b in buckets.values())
    assert len(buckets["symbols"]["records"]) == 1
    assert len(buckets["imports"]["records"]) == 1
    assert len(buckets["tests"]["records"]) == 1
    assert len(buckets["files"]["records"]) == 0
    assert len(buckets["env_vars"]["records"]) == 0
    assert len(buckets["env_vars"]["unchecked"]) == 1
    assert len(buckets["symbols"]["unchecked"]) == 0


def test_ir_03_route_compile_commands_llama_cpp_cuda() -> None:
    payload = [
        {
            "directory": "/src/llama.cpp/build",
            "file": "/src/llama.cpp/ggml/src/ggml-cuda/mmq.cu",
            "command": "nvcc -arch=sm_89 -O3 -c /src/llama.cpp/ggml/src/ggml-cuda/mmq.cu -o mmq.o",
        },
        {
            "directory": "/src/llama.cpp/build",
            "file": "/src/llama.cpp/src/llama.cpp",
            "arguments": ["clang++", "-std=c++17", "-O3", "-c", "/src/llama.cpp/src/llama.cpp"],
        },
    ]
    buckets = route_intake(raw_payload=payload)
    assert list(buckets.keys()) == list(DEFAULT_REGISTERED_TYPES)
    assert all(b["provider"] == "compile_commands.json" for b in buckets.values())
    assert len(buckets["build_config"]["records"]) == 2
    assert buckets["build_config"]["records"][0]["source_ref"] == "/src/llama.cpp/ggml/src/ggml-cuda/mmq.cu"
    for type_id, bucket in buckets.items():
        if type_id != "build_config":
            assert len(bucket["records"]) == 0


def test_ir_04_route_ctags_json_cpp_cuda_rust() -> None:
    payload = [
        {
            "_type": "tag",
            "name": "ggml_cuda_op_mul_mat",
            "path": "ggml/src/ggml-cuda/ggml-cuda.cu",
            "kind": "function",
            "language": "CUDA",
            "line": 412,
        },
        {
            "_type": "tag",
            "name": "llama_context",
            "path": "src/llama-context.h",
            "kind": "struct",
            "language": "C++",
            "line": 28,
        },
        {
            "_type": "tag",
            "name": "Scheduler",
            "path": "crates/core/src/scheduler.rs",
            "kind": "struct",
            "language": "Rust",
            "line": 15,
        },
    ]
    buckets = route_intake(raw_payload=payload)
    assert list(buckets.keys()) == list(DEFAULT_REGISTERED_TYPES)
    assert all(b["provider"] == "ctags.json" for b in buckets.values())
    assert len(buckets["symbols"]["records"]) == 3
    assert buckets["symbols"]["records"][2]["source_ref"] == "crates/core/src/scheduler.rs"
    for type_id, bucket in buckets.items():
        if type_id != "symbols":
            assert len(bucket["records"]) == 0


@pytest.mark.parametrize(
    "payload",
    [
        {
            "provider": "custom",
            "sources": {"rogue_type": [{"source_ref": "a.py", "data": {}}]},
        },
        {
            "provider": "custom",
            "records": [{"type": "unknown_bucket", "source_ref": "a.py", "data": {}}],
        },
        {
            "provider": "custom",
            "records": [],
            "unchecked": [{"type": "ghost_type", "item": "x", "reason": "missing"}],
        },
    ],
)
def test_ir_05_fail_closed_unknown_type(payload: object) -> None:
    with pytest.raises(ValueError):
        route_intake(raw_payload=payload)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        "not_json_object_or_array",
        123,
        [],
        [{"random_key": "value"}],
        {"provider": "   ", "records": []},
        {"provider": "p", "sources": {}, "records": []},
        {"provider": "p"},
        {"provider": "p", "records": [{"type": "files", "source_ref": "a.py", "data": ["not_dict"]}]},
        [{"directory": "/b", "file": "a.cpp"}],
        [{"_type": "tag", "name": "fn", "path": "a.rs", "kind": "   "}],
    ],
)
def test_ir_06_fail_closed_malformed_payloads(payload: object) -> None:
    with pytest.raises(ValueError):
        route_intake(raw_payload=payload)


def test_ir_07_fail_closed_custom_registered_types_missing_toolchain_target() -> None:
    payload = [{"directory": "/b", "file": "a.cu", "command": "nvcc -c a.cu"}]
    with pytest.raises(ValueError, match="build_config"):
        route_intake(raw_payload=payload, registered_types=["files", "symbols"])


def test_ir_08_materialize_fact_id_generation_and_deterministic_dedup() -> None:
    bucket = {
        "type": "symbols",
        "provider": "ctags.json",
        "records": [
            {"source_ref": "a.cu", "data": {"name": "kern", "line": 10}},
            {"source_ref": "a.cu", "data": {"line": 10, "name": "kern"}},
            {"fact_id": "custom_ok_1", "source_ref": "b.cu", "data": {"name": "helper"}},
            {"fact_id": "custom_ok_1", "source_ref": "b.cu", "data": {"name": "helper_dup"}},
            {"fact_id": "symbols:has_colon", "source_ref": "c.cu", "data": {"name": "sanitized"}},
        ],
        "unchecked": [],
    }
    env = materialize_type_envelope(bucket)
    validate_type_envelope(env)
    validate_pack_budget("symbols", env["pack"])  # type: ignore[arg-type]
    assert env["status"] == "ok"
    facts = env["facts"]
    assert isinstance(facts, list)
    assert len(facts) == 3

    canonical_a = json.dumps({"name": "kern", "line": 10}, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    expected_a = hashlib.sha1(f"symbols\0a.cu\0{canonical_a}".encode("utf-8")).hexdigest()[:12]
    canonical_c = json.dumps({"name": "sanitized"}, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    expected_c = hashlib.sha1(f"symbols\0c.cu\0{canonical_c}".encode("utf-8")).hexdigest()[:12]

    assert facts[0]["fact_id"] == expected_a
    assert facts[1]["fact_id"] == "custom_ok_1"
    assert facts[1]["data"] == {"name": "helper"}
    assert facts[2]["fact_id"] == expected_c
    assert all(":" not in str(f["fact_id"]) for f in facts)


@pytest.mark.parametrize(
    ("bucket", "expected_status"),
    [
        (
            {
                "type": "files",
                "provider": "walk",
                "records": [{"source_ref": "a.py", "data": {"size": 10}}],
                "unchecked": [],
            },
            "ok",
        ),
        (
            {
                "type": "files",
                "provider": "walk",
                "records": [],
                "unchecked": [],
            },
            "ok",
        ),
        (
            {
                "type": "symbols",
                "provider": "ctags.json",
                "records": [{"source_ref": "a.cu", "data": {"name": "k"}}],
                "unchecked": [{"item": "b.cu", "reason": "parse_error"}],
            },
            "partial",
        ),
        (
            {
                "type": "specs",
                "provider": "zhiyilink",
                "records": [],
                "unchecked": [{"item": "units/", "reason": "zhiyilink_not_installed"}],
            },
            "unavailable",
        ),
    ],
)
def test_ir_09_materialize_statuses(
    bucket: dict[str, object], expected_status: str
) -> None:
    env = materialize_type_envelope(bucket)
    validate_type_envelope(env)
    assert env["status"] == expected_status


def test_ir_10_materialize_pack_k_limit_and_4096_byte_backoff() -> None:
    # 15 distinct long UTF-8 source_ref paths (~350 UTF-8 bytes each), 25 total records.
    paths = [
        f"模組/核心/路徑_{i:02d}/" + ("檔案_" * 45) + f"item_{i:02d}.rs"
        for i in range(15)
    ]
    assert all(len(p.encode("utf-8")) > 300 for p in paths)
    records = [
        {"source_ref": paths[idx % 15], "data": {"idx": idx}}
        for idx in range(25)
    ]
    bucket = {
        "type": "files",
        "provider": "custom_walk",
        "records": records,
        "unchecked": [],
    }
    env = materialize_type_envelope(bucket)
    validate_type_envelope(env)
    pack = env["pack"]
    assert isinstance(pack, dict)
    validate_pack_budget("files", pack)
    assert pack["total_facts"] == 25
    assert pack["unchecked_count"] == 0
    top_sources = pack["top_sources"]
    sample_items = pack["sample_items"]
    assert isinstance(top_sources, list)
    assert isinstance(sample_items, list)
    assert len(top_sources) <= MAX_PACK_LIST_ITEMS
    assert len(sample_items) <= MAX_PACK_LIST_ITEMS
    encoded = json.dumps(pack, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    assert len(encoded) <= MAX_PACK_BYTES
    # Because full 10+10 exceeds 4096 bytes, sample_items must be popped before top_sources.
    assert len(sample_items) == 0
    assert len(top_sources) > 0


def test_ir_11_receive_and_route_end_to_end_assemble_catalog() -> None:
    payload = [
        {
            "directory": "/src/llama.cpp/build",
            "file": "/src/llama.cpp/ggml/src/ggml-cuda/mmq.cu",
            "command": "nvcc -arch=sm_89 -O3 -c /src/llama.cpp/ggml/src/ggml-cuda/mmq.cu",
        }
    ]
    envelopes = receive_and_route(raw_payload=payload)
    assert len(envelopes) == 11
    catalog = assemble_catalog(
        envelopes,
        registered_types=DEFAULT_REGISTERED_TYPES,
        repo_name="llama.cpp",
        generated_at="2026-12-15T00:00:00Z",
    )
    assert catalog["schema_version"] == "3.0"
    types_map = catalog["types"]
    assert isinstance(types_map, dict)
    assert len(types_map["build_config"]["facts"]) == 1
    for type_id in DEFAULT_REGISTERED_TYPES:
        assert type_id in types_map
        if type_id != "build_config":
            assert len(types_map[type_id]["facts"]) == 0
