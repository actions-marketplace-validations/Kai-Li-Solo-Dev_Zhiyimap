# Zhiyimap v3 Structure Map (Clean Rewrite — Zhiyi v0.2.0 Host-Agent Mode)

> Clean architectural rewrite. Does **not** inherit v2.x `reconcile` conclusion synthesis, `decision_ledger` waiver coupling, or fixed report templates.

## 1. Core Principle — Packs + Short Skills + Upstream Autonomy

Zhiyimap is a **pure deterministic fact collector and two-level query index (Packs + Specific Drill-Up)** whose direct user is **AI operating with a short, focused `SKILL.md`** for everyday programmer work (Python, C, CUDA, games, security, legacy code).

- **The 3 Inputs AI Combines**:
  1. **Packs (Tool-Controlled — Wider View)**: Each Type controls its own clean wide-zone Pack so AI can scan the whole terrain at a glance.
  2. **Skill (Short, Clear, Focused — Never Big or Long)**: Teaches AI cleanly what each Pack represents and what matters for that specific job.
  3. **Human Words (Uncontrolled)**: Tells AI what to focus on. Even when the human's first prompt is vague, **Packs + Short Skill** let AI pull enough specific details from the right upstream Type(s) so the human can see concrete context and refine their next prompt—at which point AI drills deep with precision.
- **Only 2 Things Keep This Tool Working**: **Clear Per-Type Packs** + **Short, Clear, Focused Skills**.
- **Compiler Analogy**: A Type never becomes a compiler—it consumes **what is already provided** upstream. Likewise, AI gets cleanly what each Type's Pack and deep facts give.
- **2-Way Split (System / Tool)**:
  - **Inside Tool**: Deterministic fact collection, Type-internal self-control (`pack` + deep `facts`), untouched downstream assembly, two-level query (Wider Packs + Specific Drill-Up Search), and format-agnostic `[type:fact_id]` existence verification (`verify-report`).
  - **Outside Tool**: All semantic conclusions, risk/severity verdicts, conflict/gap opinions, report layouts, and human decisions.

## 2. Seven Non-Negotiable Upstream Invariants

1. **9 Is the Floor, Not a Ceiling**: Upstream has **at least 9** domain Types (v3 base starts at **11** small, focused Types, with open plug-in slots for domain-specific Types such as `boundaries`, `assets`, or `cuda_kernels`). Keep each Type small and focused on doing **one** job well.
2. **Use What Is Already Provided Up (Zero Redundant Re-implementation & Zero Regex Guessing)**: If a Type can consume what already exists **above it** (`python ast`, `compile_commands.json`, `clang`, `ctags`, `tree-sitter`, `git`, `tomllib`, `json`, `zhiyienv`, `zhiyilink`, or an upper Type's read-only output like `files` / `symbols`), it **MUST** consume it instead of rebuilding that function internally. Only Python stdlib deterministic parsers or installed external providers count as valid providers—when an external provider is absent, the Type MUST honestly mark itself `partial` / `unavailable` and record the gap in `unchecked`, **never** hand-rolling fragile regex parsers to fake `pack` population.
3. **Self-Contained Per-Type Control (`Get From Up → Load Into Itself → Control Own Pack & Facts`)**: Each Type pulls its read-only upstream inputs, loads and validates them internally, and **controls both its wide-zone `pack` and its specific deep `facts`** inside its own envelope:
   ```json
   {
     "type": "<type_id>",
     "status": "ok | partial | unavailable",
     "provider": "<upstream_tool_or_parser>",
     "unchecked": [{"item": "...", "reason": "..."}],
     "pack": { "...compact wider-zone overview owned by this Type..." },
     "facts": [{"fact_id": "...", "source_ref": "...", "data": {}}]
   }
   ```
   - **Clear, Bounded Packs Come From Per-Type Control**: Each Type owns its own `pack` clarity and deterministic size discipline—list fields inside `pack` keep at most **top-K (`K <= 10`)** items alongside exact total counts, and each Type's serialized `pack` MUST stay **<= 4096 bytes (`4 KB`)** so all registered Types' `packs` combined remain lightweight for one-glance AI scanning.
   - **Easier AI Diagnostics & Drill-Up**: AI reads `packs` first for the wide view (seeing `status`, `provider`, `unchecked`, and `pack`), then drills **UP** into the exact Type(s)' `facts` for narrow, specific details.
   - **Easier Human Root-Cause Tracing**: Any bad signal or blind spot traces directly to one single Type's envelope.
4. **Strict Top-Down DAG (No Sideways Control, No Cycles)**: Dependencies flow strictly **top → down** as read-only inputs. No external layer or sibling Type may control, override, or rewrite another Type's rules or output.
5. **Type-Internal Self-Correctness**: Each Type owns the accuracy of its own small domain (like `zhiyienv` and `zhiyilink`).
6. **Untouched Pass-Through Downstream (`What It Outputs Is What It Outputs`)**: Downstream collects each Type's envelope verbatim into `catalog["types"][<type_id>]`. Downstream **never** rewrites semantics, silently truncates `pack`, synthesizes cross-type conclusions, or omits 0-fact Types (every registered Type is always present with `"facts": []`; queries never crash on an empty registered Type). If a Type violates the envelope schema or `pack` budget (`K <= 10` per list field, `<= 4096` bytes serialized), `catalog_collect_core` fails closed naming the offending `type_id`.
7. **Single-Type Fix Isolation**: If a source fact or Pack is unclear or noisy, fix **only that one Type**—never patch across other Types and never add downstream suppression/waiver layers.

## 3. Layer Architecture

### Layer 0 — External Upstream Providers (Consumed Read-Only, Never Rebuilt)
- Language / compiler providers: Python `ast` (stdlib), C/CUDA `compile_commands.json` / `clang` / `ctags` / `tree-sitter` (when present; otherwise the consuming Type marks itself `partial` / `unavailable` with `unchecked` disclosure—no ad-hoc regex guessing).
- VCS & build providers: `git` CLI, `tomllib` / `json` / manifest / lockfile / `CMakeLists.txt` / `Makefile` / game project files.
- Specialized sibling tools: `zhiyienv` (env-var domain), `zhiyilink` (spec-to-code domain) when installed; honestly disclosed inside that Type's own `unchecked` list when absent.


### Layer 0.5 — Single Top-Level Data Receiver (`intake_receiver_core`, Stdlib-Only, Zero I/O, `CC <= 6`)
- **Single Acceptation Layer Above Types (`zhiyimap/core/intake_receiver_core.py`)**: Types never act as compilers. One universal Data Receiver accepts upstream tool outputs (multi-type JSON bundles, flat tagged record streams, `compile_commands.json` arrays, or Universal `ctags --output-format=json` tag arrays), separates them cleanly into the 11 registered Type buckets, and materializes strict v3.0 `{type, status, provider, unchecked, pack, facts}` envelopes ready for `catalog_collect_core.assemble_catalog`.
- **CLI Entry (`zhiyimap ingest`)**: Accepts any raw JSON / JSONL file or stdin (`-`) from any language toolchain (C/C++, CUDA, Rust, Go, TypeScript, `llama.cpp`, Strata, etc.) and produces a canonical v3.0 `catalog.json`.

### Layer 1 — 11 Base Language-Agnostic Domain Types + Open Extension Slots (Strict Top-Down DAG, `CC <= 6`)
Each Type is small, focused on one job, consumes what is UP read-only, loads into itself, and controls its own `{type, status, provider, unchecked, pack, facts}` envelope:

| # | Type ID | Unit File | Consumes From Up (Read-Only) | Self-Controlled `pack` (Wider, `K <= 10`, `<= 4 KB`) + `facts` (Specific) |
|---|---|---|---|---|
| 1 | `files` | `zhiyimap/types/files_type.py` | OS directory tree | `pack`: dir/ext counts & ignore summary; `facts`: normalized POSIX paths, sizes, extensions, symlink flags (owned once here) |
| 2 | `symbols` | `zhiyimap/types/symbols_type.py` | `files` + available language provider (`ast`, `ctags`/`clang`, etc.) | `pack`: module/symbol counts & top namespaces; `facts`: classes, functions, structs, kernels, public signatures |
| 3 | `imports` | `zhiyimap/types/imports_type.py` | `files` + available language provider (`ast`, `#include`/module graph) | `pack`: edge counts & top fan-in/fan-out hubs; `facts`: forward dependency/include edges per file/module |
| 4 | `complexity` | `zhiyimap/types/complexity_type.py` | `files` + available language provider | `pack`: distribution summary & top raw CC/size entries; `facts`: per-function `CC`, nesting depth, line counts |
| 5 | `tests` | `zhiyimap/types/tests_type.py` | `files` + `symbols` | `pack`: test file/suite counts; `facts`: test file inventory and declared test functions/suites |
| 6 | `git_history` | `zhiyimap/types/git_history_type.py` | `git` CLI (`log`, `rev-list`, `rev-parse`) | `pack`: depth (`total_commits`, `observed`, `shallow`) & top churn/co-change overview; `facts`: per-file churn & co-change pairs (zero small-repo false alarms) |
| 7 | `git_status` | `zhiyimap/types/git_status_type.py` | `git` CLI (`status --porcelain`) | `pack`: staged/modified/untracked counts; `facts`: exact working-tree paths |
| 8 | `env_vars` | `zhiyimap/types/env_vars_type.py` | `files` + `zhiyienv` (when installed) or pure `.env`/code reader | `pack`: declared vs referenced key counts; `facts`: `.env*` keys and code-level env references |
| 9 | `build_config` | `zhiyimap/types/build_config_type.py` | `files` + `tomllib` / `json` / build & manifest files | `pack`: detected build systems, dep counts, entrypoints; `facts`: deps, lockfile versions, build targets/flags (`pyproject.toml`, `CMakeLists.txt`, `Makefile`, `nvcc`, game project files) & CLI/`__main__` entrypoints |
| 10 | `ci_workflows` | `zhiyimap/types/ci_workflows_type.py` | `files` (`.github/workflows/*`) | `pack`: workflow/job names & triggers; `facts`: exact jobs, triggers, and executed commands |
| 11 | `specs` | `zhiyimap/types/specs_type.py` | `files` + `zhiyilink` (when installed) or pure structured spec reader | `pack`: spec file & ID counts; `facts`: structured spec files and numbered spec IDs (zero heuristic `TODO` noise) |

#### Open Domain Extension Slots (Add Independently Without Touching Base Types)
- `boundaries` (security): network ports/routes, shell/subprocess calls, FFI/unsafe/auth sinks.
- `assets` (games/media): non-code resource inventory and scene/shader/prefab references.
- `cuda_kernels` (GPU/CUDA): `__global__`/`__device__` entrypoints and `nvcc` arch targets.

### Layer 2 — Downstream Collect (Packs + Specific Drill-Up Search + Citation Verify, Stdlib-Only, `CC <= 6`)
1. `catalog_collect_core` (`zhiyimap/core/catalog_collect_core.py`):
   - Validates each Type's `{type, status, provider, unchecked, pack, facts}` envelope and `pack` budget (`list` fields `<= 10` items, serialized `pack <= 4096` bytes) **fail-closed**, and stores it verbatim under `catalog["types"][<type_id>]` (`schema_version: "3.0"`).
   - **Every registered Type key is ALWAYS present** (even when `"facts": []`), with zero central capability overrides, zero silent truncation, and zero cross-type conclusion synthesis.
   - **Zhiyi Bridge Fact-Only Contract**: `schema_version: "3.0"` exposes only objective facts plus per-Type `status`/`unchecked` (`checked_scope` / `unchecked_scope`) for downstream consumers such as `Zhiyi`'s Overall Auditor—never `rule` blocker findings (env-var blocking belongs to `Zhiyienv`; spec-drift blocking belongs to `Zhiyilink`).
2. `catalog_query_core` (`zhiyimap/core/catalog_query_core.py`):
   - **Wider (`packs`)**: Returns every registered Type's `{type, status, provider, unchecked, pack, fact_count}` so AI gets the complete wide-zone map in one compact call.
   - **Specific Drill-Up (`get` / `search`)**: Drills **UP** into 1..N specific Types' `facts` with optional targeted filters (e.g., `--path`, `--query`, `--limit`); **registered-but-empty Types return `facts: []` cleanly (exit 0)**; only genuinely unknown/typo Type keys fail closed with `ValueError` + close-match suggestions.
   - **Graph Lookup (`importers`)**: Pure reverse-edge lookup over `types["imports"]["facts"]`.
3. `citation_verify_core` (`zhiyimap/core/citation_verify_core.py`):
   - Format-agnostic `[type:fact_id]` existence checker (`verify-report`) confirming AI did not hallucinate or malform citations, without imposing any report format or conflict-coverage opinion.

### Layer 3 — Thin I/O Shell (`zhiyimap/cli.py`, `CC <= 8` per function)
- Uniform top-down Type registry dispatch in topological DAG order (`files` → `symbols` → remaining registered Types; zero monolithic `_scan_repo` hub, zero cross-type mutation).
- Commands: `scan`, `ingest` (single top-level Data Receiver for any upstream tool JSON/JSONL), `packs` (wide view), `get` / `search` (specific drill-up), `importers`, `verify-report`.

### Layer 4 — External Consumer Surface (`SKILL*.md` — Short, Clear, Focused Words Only)
- **Short, Not Big, Not Long**: Each Skill stays crisp and minimal—only (1) a clear one-line map of what each Pack gives, (2) how to orient via `packs` and drill UP via `get`/`search` for that job, and (3) how to surface concrete details/decisions to the human so vague first prompts quickly sharpen into deep second-pass queries.
- Skills never hardcode fragile fixed commands assuming non-empty Types and never duplicate tool logic.

## 4. Non-Goals (Anti-Expansion)
- **No tool-side conclusions**: No `reconcile.core_conflicts`, `reconcile.core_gaps`, `hotspot_x_churn`, or heuristic `unreferenced` / `TODO` verdicts inside the tool.
- **No `rule` blocker role in `Zhiyi` Bridge**: Zhiyimap v3 provides `checked_scope`, `unchecked_scope`, and objective facts only—zero overlap with `Zhiyienv` (env-var blocking) or `Zhiyilink` (spec-drift blocking).
- **No fragile regex guessing**: Never hand-roll ad-hoc regex parsers for C/CUDA/build/game grammars when external providers are absent; disclose gaps honestly in `unchecked`.
- **No central capability override**: Each Type owns and reports its own `status` / `provider` / `unchecked` / `pack` / `facts`.
- **No external override / waiver ledger inside Zhiyimap**: Removed `.intake-decisions.json` and `zhiyimap decide` from the tool.
- **No bloated Skills**: Skills stay short, clear, and focused—never long scripts or rigid report templates.
- **Zero third-party runtime dependencies**: Pure Python 3.11+ stdlib only.

## 5. Signed 20% Human Boundary Decisions (`zhiyi decide`)
1. `d_v3_type_roster`: Approved 11 base right-sized domain Types (≥ 9 floor) + open extension slots (`boundaries`, `assets`, `cuda_kernels`).
2. `d_v3_top_down_reuse`: Approved strict top-down DAG reuse—if a Type can consume what is UP, it must not re-implement that function internally.
3. `d_v3_verify_report`: Approved retaining format-agnostic `verify-report` (`[type:fact_id]` anti-hallucination check) in v3.
4. `d_v3_remove_decide_reconcile`: Approved removing v2.x `reconcile` conclusion synthesis and `decide` / `.intake-decisions.json` waiver ledger from v3.
5. `d_v3_language_agnostic_providers`: Approved language-agnostic upstream providers, `build_config`, and honest per-Type `unchecked` disclosure.
6. `d_v3_per_type_envelope`: Approved self-contained per-Type output control (`{type, status, provider, unchecked, pack, facts}`).
7. `d_v3_packs_and_drill_up`: Approved downstream two-level Collect (`packs` for wider-zone scan controlled per Type + `get`/`search` for specific drill-up into upstream Types) paired with short, focused Skills.
8. `d_v3_bridge_fact_only`: Approved Zhiyi Bridge role alignment—Zhiyimap v3 (`schema_version: "3.0"`) provides only `checked_scope`, `unchecked_scope`, and objective facts for Overall Auditor, never `rule` blocker findings (zero overlap with `Zhiyienv` and `Zhiyilink`).
9. `d_v3_no_regex_guessing`: Approved strict zero-regex-guessing discipline—when external providers (`clang`, `ctags`, `tree-sitter`, `zhiyienv`, `zhiyilink`) are absent, mark `partial`/`unavailable` in `unchecked` instead of hand-rolling fragile regex parsers.
10. `d_v3_pack_budget_fail_closed`: Approved deterministic `pack` size budget—each Type bounds list fields inside `pack` to `K <= 10` plus exact totals and serialized `pack <= 4096` bytes (`4 KB`), and `catalog_collect_core` enforces this fail-closed without silent truncation.
11. `d_v3_single_data_receiver`: Approved adding a single top-level Data Receiver (`intake_receiver_core` + CLI `ingest`) above Types whose only job is Data In → Separate into registered Type buckets → Send Down so Types stay pure language-agnostic data nodes.
