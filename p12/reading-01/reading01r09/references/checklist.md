# 核验清单与降级处置（人工/Agent 通用）

本文件是 `SKILL.md` 第 5、6 节的展开，交付前逐条核对。所有条目都是可判定的事实，不依赖自述。

## 1. 证据定位（locator）规范

`locator = p{page}.c{col}.b{seq:02d}`，语义：

| 片段 | 含义 | 取值 |
|---|---|---|
| `p` | 页码 | 从 1 起的物理页（非印刷页码） |
| `c` | 栏/区 | `h`=页眉，`0`=左栏，`1`=右栏，`s`=通栏，`f`=页脚 |
| `b` | 块序号 | 该页阅读顺序内的序号，01 起 |

每条 `sources` 项必须同时给 `locator` 与逐字 `quote`（`quote` 为材料中可直接检索到的原文字符串）；扫描件/OCR 结果额外标 `type:"ocr"` 或 `source:"ocr"`。

## 2. 字段状态四态（output_contract 每个字段必标其一）

- `reported`：已填值，且每条值有 locator+quote 支撑。
- `not_reported`：材料中确实没有，写入 `uncertainty.not_reported`，值给 `null`/`[]`，不猜。
- `source_conflict`：两个来源不一致，两项都记录并写 `uncertainty.conflicts`，不静默择一。
- `extraction_failed`：材料存在但读不出（扫描/乱码/加密），写 `limitations` + `pending_human`。

## 3. 降级处置速查

| 情形 | status | limitations 标记 | 动作 |
|---|---|---|---|
| 无 PDF / 材料不足 | `insufficient_evidence` | `no_pdf_found` | 列出缺口，不编造章节数值 |
| 坏 JSON / 坏编码 | `input_error` 或 `partial` | `bad_json` | 记 `errors`，继续处理其余材料 |
| 单文件 >2MB | 保持当前状态 | `oversize_skipped` | 跳过并记录路径 |
| 加密 PDF | `partial` | `encrypted` | 记录人工接管位置 |
| 无文字层扫描件 | `partial` | `scanned` | pdf-render-tool+ocr-tool，标 `source=ocr` |
| 图片型表格 | `partial` | `image_table` | 保留位图，不猜单元格 |
| 乱码字体 | `partial` | `garbled_font` | 保留原文十六进制/位置，标低置信 |
| 缺 OCR 软件 | `partial` | `missing_software` | 只用 pdf-text-tool 可用部分 |
| 写盘失败 | 最小合法产物 | `write_failed` | 至少 case_id+status+limitations |

## 4. 重复运行确定性要求

- 布局算法无随机种子、无网络、无外部状态；同一 `blocks.jsonl` 两次运行 `layout` 输出逐字节一致。
- 时间戳（`change_log.t`、`runtime.*`）允许不同，属预期差异。
- 每次落盘前更新 `change_log`，事件名固定：`bootstrap` / `layout` / `verify` / `fill`。

## 5. 交付前命令（退出码均须为 0）

```bash
python3 -B scripts/main.py --help
python3 -B scripts/main.py bootstrap --help
python3 -B scripts/main.py layout --help
python3 -B scripts/main.py verify --help
python3 -B scripts/selftest.py
```
