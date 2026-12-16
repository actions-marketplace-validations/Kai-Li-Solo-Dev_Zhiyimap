---
name: zhiyimap
description: Repository catalog. Feed it everything, read the section summaries, drill up to narrow the zone, then open source only there. Cite facts as [type:fact_id].
---

# Zhiyimap

A library catalog for the repository. Use it before opening source files, to find which area holds the problem.

## Loop

1. **Build the catalog with everything you have.** Feed every upstream source you can produce; it is safe and takes seconds.
   ```bash
   ctags --output-format=json -R . > ctags.json      # symbols for non-Python languages
   zhiyimap scan . --intake ctags.json [--intake <bundle.json> ...] -o catalog.json
   ```
   `compile_commands.json` is read automatically. Other tools' output goes in as a JSON bundle (`{"provider": ..., "sources": {<type>: [{"source_ref": ..., "data": {...}}]}}`), using the same `data` fields as the Python facts.
2. **Read the sections:** `zhiyimap packs catalog.json`. Check each section's `status` and `unchecked`.
3. **Drill up, narrow the zone:** `get` / `search` (`--path-prefix`, `--query`, `--limit`), `importers <module>`.
4. **Work only in that area.** Open source there.
5. **Cite:** `[type:fact_id]` in your report, then `zhiyimap verify-report catalog.json report.md --min-citations 1` (exit 0 = all found).

## Reading `unchecked`

- Listed as `unchecked`: the shelf is empty. Feed the upstream data for it and scan again.
- Every upstream source is in and it is still not there: the problem is in the source. Fix the source, not the catalog.
- Tell the human about any blind spot you could not fill.

## Rules

- Zhiyimap collects and reports. It does not judge or block; you decide.
- Never state a fact the catalog does not hold.
