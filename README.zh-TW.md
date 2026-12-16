# Zhiyimap

> Zhiyi（執藝），出自《左傳·襄公十四年》：「工執藝事以諫」
> "Craftspeople hold fast to their craft to keep things in check."

[English](README.md) | 繁體中文

**一座給程式碼庫用的行動圖書館目錄。**

Zhiyimap 不替你讀程式碼，也不判斷程式碼的好壞。它把程式碼庫裡有什麼整理成一份目錄，讓你或你的 AI Agent 在打開任何一份原始碼之前，先縮小要找的範圍。

1. **拿到目錄**：`scan` 把整個程式碼庫整理成一份 `catalog.json`。
2. **翻分類**：`packs` 列出 11 個分類各自的簡短摘要，全部加起來只有幾 KB。
3. **挑一個分類，往上一層找**：用 `get`、`search`、`importers` 查你需要的事實。
4. **縮小範圍**：一直重複，直到你知道問題和答案在哪一區。
5. **在那一區動手**：到這時候才打開原始碼，而且只看那一區。

純 Python 3.11+，只用標準函式庫，不用 LLM。同樣的輸入永遠產生同樣的目錄。

## 快速開始

```bash
pip install zhiyimap

zhiyimap scan . -o catalog.json                   # 建立目錄
zhiyimap packs catalog.json                       # 看每個分類的摘要
zhiyimap get catalog.json complexity --path-prefix src/ --limit 30
zhiyimap search catalog.json env_vars --query TOKEN
zhiyimap importers catalog.json my_package.core   # 誰 import 了這個模組
```

## 把每一本書都上架

有些東西 Zhiyimap 自己會讀：Python（用 Python 本身的 `ast`）、git、檔案結構，以及有結構的設定檔。
其他語言它不會用猜的，而是從那個語言自己的工具鏈拿資料。你用 `--intake` 把這些輸出交給 `scan`。

**手上有的全部給它。** 這是最安全的預設做法：沒給的東西，就不會被誤當成「那裡沒有東西」。大型程式碼庫完整掃一次大約 30 秒。

```bash
# Universal Ctags 認得的語言都能產生符號（Rust、Go、C/C++、TypeScript……）
ctags --output-format=json -R . > ctags.json
zhiyimap scan . --intake ctags.json --intake my-toolchain.json -o catalog.json
```

根目錄或 `build/` 底下的 `compile_commands.json` 會自動讀入。其他工具的輸出，可以用 JSON bundle 填進**任何**一個分類。`data` 欄位用和 Python 一樣的名稱，查詢就能照常運作：

```json
{
  "provider": "my-rust-tool",
  "sources": {
    "complexity": [{"source_ref": "src/lexer.rs", "data": {"path": "src/lexer.rs", "qualname": "next_token", "cc": 7, "nesting": 2, "lines": 31}}],
    "imports":    [{"source_ref": "src/main.rs", "data": {"path": "src/main.rs", "target": "std::fs", "kind": "use", "line": 1}}]
  }
}
```

可接受的輸入：Universal Ctags JSON、`compile_commands.json`、bundle（如上），或扁平的記錄串流（`{"provider": ..., "records": [{"type": ..., "source_ref": ..., "data": {...}}]}`），JSON 或 JSONL 檔都可以。
如果用 `-f` 把 ctags 輸出寫成檔案，要加 `--extras=-p`，拿掉開頭的 pseudo-tag 標頭行。

## 空的書架

每個分類只會列出它拿到的東西。讀不到的檔案會列在該分類的 `unchecked` 清單裡，並附上原因，例如 `no_language_provider:.rs`。

- **有東西是 `unchecked`**：代表那一格書架是空的。把對應的上游資料餵進去，再掃一次。
- **上游資料都給了，還是找不到**：那就是原始碼裡本來就沒有。要修的是原始碼，不是目錄。

## 11 個分類

| 分類 | Zhiyimap 自己讀的 | 其餘用 `--intake` 補 |
|---|---|---|
| `files` | 每個檔案的路徑、副檔名、大小、符號連結 | — |
| `symbols` | Python 的類別、函式、方法、行號範圍 | Ctags JSON 或 bundle，任何語言 |
| `imports` | Python 的 import 與行號 | bundle |
| `complexity` | Python 每個函式的 CC、巢狀深度、行數 | bundle |
| `tests` | 測試檔與 `test_*` 函式，從 `files` + `symbols` 推得 | 跟著 `symbols` |
| `git_history` | commit 改動量、最常改的檔案、常一起改的檔案 | — |
| `git_status` | staged、modified、untracked、conflicted 的路徑 | — |
| `env_vars` | `.env*` 的鍵，以及 Python 的 `os.getenv` / `os.environ` 讀取 | bundle |
| `build_config` | `pyproject.toml`、`package.json`、`Cargo.toml`、`__main__.py` | `compile_commands.json`（自動）或 bundle |
| `ci_workflows` | `.github/workflows/*.yml` 的名稱、觸發條件、jobs、`run:` 指令 | — |
| `specs` | `structure_map.md`、`units/*/spec.md`、`units/*/acceptance.json`、SPEC/REQ/ACC/ADR ID | bundle |

每份摘要都在 4 KB 以內，每個清單最多 10 項，整份目錄一眼就看得完。

## 引用你找到的東西

每筆事實都有自己的 ID。根據目錄寫出來的報告可以用 `[type:fact_id]` 引用事實，`verify-report` 會逐一對照目錄檢查：

```bash
zhiyimap verify-report catalog.json report.md --min-citations 1   # exit 0 = 每個引用都找得到
```

## 搭配 AI Agent 使用

讓 Agent 讀 [SKILL.md](SKILL.md)。怎麼使用目錄由 Agent 決定，Zhiyimap 只負責收集和回報。

## GitHub Action

```yaml
- uses: Kai-Li-Solo-Dev/Zhiyimap@v3.0.1
  with:
    command: scan
    path: .
    out: .zhiyimap/catalog.json
    args: --intake ctags.json          # 選填：其他語言的上游資料

- uses: Kai-Li-Solo-Dev/Zhiyimap@v3.0.1
  with:
    command: verify-report
    out: .zhiyimap/catalog.json
    report: .zhiyimap/pr-brief.md
    min-citations: '1'
```

## 相關工具

Zhiyimap 可以單獨使用。它的姊妹工具有 [Zhiyilink](https://github.com/Kai-Li-Solo-Dev/Zhiyilink)（找出 spec 和程式碼的差異）和 [Zhiyienv](https://github.com/Kai-Li-Solo-Dev/Zhiyienv)（找出程式碼讀取的環境變數和宣告的環境變數之間的差異），三者都是用 [Zhiyi](https://github.com/Kai-Li-Solo-Dev/Zhiyi) harness 打造的。

## 授權

Apache-2.0，見 [LICENSE](LICENSE)。
