# Zhiyimap

> Zhiyi (執藝), from the Zuo Zhuan (《左傳·襄公十四年》): 「工執藝事以諫」
> "Craftspeople hold fast to their craft to keep things in check."

English | [繁體中文](README.zh-TW.md)

**A portable library catalog for your repository.**

Zhiyimap does not read code for you, and it does not judge it. It builds a catalog of what is in a repository, so you or your AI agent can narrow down where to look before opening a single source file.

1. **Get the catalog.** `scan` turns the repository into one `catalog.json`.
2. **Read the sections.** `packs` shows a short summary of each of the 11 sections, a few KB in all.
3. **Pick a section and go up a level.** `get`, `search` and `importers` drill up into the facts you need.
4. **Narrow the zone.** Repeat until you know which area holds the problem and its answer.
5. **Work there.** Only now open the source, and only in that area.

Pure Python 3.11+, standard library only, no LLM. The same input always gives the same catalog.

## Quick start

```bash
pip install zhiyimap

zhiyimap scan . -o catalog.json                   # build the catalog
zhiyimap packs catalog.json                       # read every section's summary
zhiyimap get catalog.json complexity --path-prefix src/ --limit 30
zhiyimap search catalog.json env_vars --query TOKEN
zhiyimap importers catalog.json my_package.core   # who imports this module
```

## Put every book on the shelf

Zhiyimap reads some things itself: Python (with Python's own `ast`), git, the file tree, and structured config files.
For every other language it does not guess. It takes facts from that language's own toolchain, which you hand to `scan` with `--intake`.

**Give it everything you have.** It is the safe default: nothing you left out can be mistaken for "nothing there". A full scan of a big repository takes about 30 seconds.

```bash
# Symbols for any language Universal Ctags knows (Rust, Go, C/C++, TypeScript, ...)
ctags --output-format=json -R . > ctags.json
zhiyimap scan . --intake ctags.json --intake my-toolchain.json -o catalog.json
```

`compile_commands.json` (at the root or in `build/`) is picked up automatically. Any other tool's output can fill **any** section through a JSON bundle. Use the same `data` fields Zhiyimap uses for Python, so queries work the same way:

```json
{
  "provider": "my-rust-tool",
  "sources": {
    "complexity": [{"source_ref": "src/lexer.rs", "data": {"path": "src/lexer.rs", "qualname": "next_token", "cc": 7, "nesting": 2, "lines": 31}}],
    "imports":    [{"source_ref": "src/main.rs", "data": {"path": "src/main.rs", "target": "std::fs", "kind": "use", "line": 1}}]
  }
}
```

Accepted inputs: Universal Ctags JSON, `compile_commands.json`, a bundle (as above), or a flat record stream (`{"provider": ..., "records": [{"type": ..., "source_ref": ..., "data": {...}}]}`), as a JSON or JSONL file.
If you write ctags output to a file with `-f`, add `--extras=-p` so the pseudo-tag header lines are left out.

## Empty shelves

A section only lists what it was given. Every file it could not read is named in that section's `unchecked` list, with the reason, for example `no_language_provider:.rs`.

- **Something is `unchecked`:** that shelf is empty. Feed the upstream data for it and scan again.
- **Every upstream source is in and it still is not there:** it is not in the source. The fix belongs in the source, not in the catalog.

## The 11 sections

| Section | Read by Zhiyimap itself | Fill the rest with `--intake` |
|---|---|---|
| `files` | every file: path, extension, size, symlinks | — |
| `symbols` | Python classes, functions, methods, line spans | Ctags JSON or a bundle, for any language |
| `imports` | Python imports with line numbers | a bundle |
| `complexity` | Python per-function CC, nesting, lines | a bundle |
| `tests` | test files and `test_*` functions, taken from `files` + `symbols` | follows `symbols` |
| `git_history` | commit churn, most-changed files, files that change together | — |
| `git_status` | staged, modified, untracked, conflicted paths | — |
| `env_vars` | `.env*` keys and Python `os.getenv` / `os.environ` reads | a bundle |
| `build_config` | `pyproject.toml`, `package.json`, `Cargo.toml`, `__main__.py` | `compile_commands.json` (automatic) or a bundle |
| `ci_workflows` | `.github/workflows/*.yml`: names, triggers, jobs, `run:` commands | — |
| `specs` | `structure_map.md`, `units/*/spec.md`, `units/*/acceptance.json`, SPEC/REQ/ACC/ADR IDs | a bundle |

Each summary stays under 4 KB with at most 10 items per list, so the whole catalog can be read at a glance.

## Cite what you found

Every fact has an ID. A report written from the catalog can cite facts as `[type:fact_id]`, and `verify-report` checks each citation against the catalog:

```bash
zhiyimap verify-report catalog.json report.md --min-citations 1   # exit 0 = every citation found
```

## Use with your AI agent

Point the agent to [SKILL.md](SKILL.md). The agent decides how to use the catalog; Zhiyimap only collects and reports.

## GitHub Action

```yaml
- uses: Kai-Li-Solo-Dev/Zhiyimap@v3.0.1
  with:
    command: scan
    path: .
    out: .zhiyimap/catalog.json
    args: --intake ctags.json          # optional: upstream data for other languages

- uses: Kai-Li-Solo-Dev/Zhiyimap@v3.0.1
  with:
    command: verify-report
    out: .zhiyimap/catalog.json
    report: .zhiyimap/pr-brief.md
    min-citations: '1'
```

## Related tools

Zhiyimap works on its own. Its sibling tools are [Zhiyilink](https://github.com/Kai-Li-Solo-Dev/Zhiyilink) (differences between spec and code) and [Zhiyienv](https://github.com/Kai-Li-Solo-Dev/Zhiyienv) (differences between the env vars code reads and the ones that are declared), all built with the [Zhiyi](https://github.com/Kai-Li-Solo-Dev/Zhiyi) harness.

## License

Apache-2.0. See [LICENSE](LICENSE).
