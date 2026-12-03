---
name: sci-multi-doc-compare
description: 科研文献多文档比较与整合 Skill：把同一问题下的多篇论文落到统一字段字典，做两级对齐（字段口径 + 取值可比性）、六项门控、结论一致性判断与冲突归因，并输出可回到原文页码/段落/区块逐字证据的逐格对照表。当需要比较整合多篇科研 PDF 并产出可复核矩阵时使用。
version: 1.0.0
---

# sci-multi-doc-compare：多文档比较与整合

## 1. 角色与何时使用
把同一研究问题下的多篇真实论文比较成「对得齐、填得准、说得清、查得回」的可复核结果：统一字段字典、两级对齐、六项可比性门控、结论一致性判断、冲突归因、跨文档证据卡片。适用于解析、比较、提取、核验与整合任务。
不适用：无需回到原文证据的泛化问答；单篇论文摘要（不构成多文档比较）。

## 2. 输入契约（先发现，再假设）
- 运行时固定输入：`/input/case.json` 与 `/input/task.md`；**v2 接口**：优先读 `/input/comparison-workorder.json` 与全部语料文档（两者缺一不可，任一缺失都要降级标注）。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- workorder 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 脚本一律相对路径调用：`python3 -B scripts/main.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约
- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`（字符串）、`status`（`ok | partial | insufficient_evidence | input_error`）；
  - workorder `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
  - `comparison_matrix`（逐格对照矩阵）、`comparability`（门控与可比子集）、`conflicts`、`conclusions`；
  - `sources`（每项含 `source_document_id`、`paragraph_id`、`locator`、`quote`、可选 `page`）；
  - `uncertainty`（`not_reported` / `conflicts` / `low_confidence` 三数组）、`pending_human`、`change_log`；
  - `errors`、`degradations`、`limitations`、`runtime`（静态预算常量）。
- 另产出 `report.md`、`comparison_matrix.csv`、`evidence_map.json`；`result.json` 为硬性必需。
- 每个数值/结论必须有 `locator + quote`；冲突两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘 partial 结果骨架，之后只做增量改进，任何异常不得留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `main.py --mode scaffold` 写 `/app/output/result.json` 骨架 + `/app/work/manifest.json` + `/app/work/extractions.json` |
| 1 提取与证据 | 3–12 min | ≤24 | PDF + 骨架 | pdf-text-tool 逐页取文本与坐标块；填 `extractions.json` 各字段（值 + 单位 + 数据集 + locator + quote + paragraph_id） |
| 2 门控与归因 | 12–14.5 min | ≤34 | extractions | `main.py --mode finalize` 生成矩阵、六项门控、冲突检测、报告/CSV/证据图 |
| 3 定稿 | 14.5–15 min | — | result.json | `selftest.py` + `verify` 自检，修复后重跑，最后落盘 |

- 阶段 0：读 workorder 与 task.md，识别材料，运行 scaffold；坏 JSON / 缺文件时自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：扫描件或无语文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr` 且状态 `extraction_failed` 时如实写。
- 阶段 2：逐格填值，先字段口径对齐，再六项门控对齐；未报告写 `not_reported`，冲突写 `source_conflict`，读不出写 `extraction_failed`。
- 阶段 3：`python3 -B scripts/selftest.py` 与 `python3 -B scripts/main.py --mode verify --output /app/output --work /app/work`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`（用 step 序号，不写挂钟）；重复运行结果逐字节一致。

## 5. 字段字典与两级对齐（对得齐 / 填得准）
- 共同字段见 `references/field_dictionary.md` 与 `core_impl.py` 的 `FIELD_DICTIONARY`：task、object、pollutant、material、method、conditions、metric、units、result、budget、data_source、conclusion、limitations。
- **第一级（字段口径）**：各论文术语映射到共同字段并写归一值（同义归一、单位归一）。
- **第二级（取值可比）**：六项门控 `task / metric / units / material / pollutant / budget` 归一后取签名，判定 `comparable / comparable_subset / noncomparable`；不可比不合并，记入 `do_not_pool`。
- 单位、数据集、指标口径随值记录；数值不得裸奔。

## 6. 一致性判断与冲突归因（说得清）
- 只在可比子集内做定量综合；单篇不构成比较。
- 结论方向与强度分级：一致 / 部分一致 / 冲突；冲突归因到样本、方法、条件或评价指标，写入 `conflicts[].cause` 与 `explanation`。
- 同字段两处来源不一致 → `source_conflict`，两处都保留证据。

## 7. 证据溯源（查得回）
- 每个 `reported` 单元格带 `evidence[]`，每项含 `source_document_id`、`paragraph_id`、`locator`（如 `p3.col2.b12`）、逐字 `quote`、可选 `page`。
- `sources` 为去重后的证据卡；他人可按 `locator + quote` 复算与抽样核对。

## 8. 自检清单（逐条可勾选，对应评分维度）
- [ ] result.json 存在且合法；含 case_id、status、全部 output_contract 字段、comparison_matrix、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 多篇论文落到同一字段字典，逐格有归一值，不各写各的（对得齐）。
- [ ] 每格取值来自其标注文档，单位/数据集/指标口径随值记录（填得准）。
- [ ] 结论一致/冲突有方向与强度判断，冲突归因到样本/方法/条件/指标（说得清）。
- [ ] 每格可回原文 `locator + quote + paragraph_id`，读不出的标 `extraction_failed`（查得回）。
- [ ] 字段四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 六项门控已执行，不可比/未报告如实保留，不混池不同数据集或染料（不误合并）。
- [ ] 未报告不编造；缺软件/缺数据写 `limitations`，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各降级为合法结果（异常处理）。
- [ ] 同输入两次运行产物逐字节一致（确定性）；交付前 `main.py --help`、`selftest.py`、`verify` 各跑一遍退出码 0（运行稳定性）。

## 9. 降级策略
- 缺 workorder 或材料：`status=insufficient_evidence`，`uncertainty.not_reported` 列缺口，不编造字段与数值。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >50MB 记录 `oversized_material` 并跳过内容读取。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`、`scanned`、`image_table`、`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不崩溃。
- 不可比（六项门控无一可比子集）：不做定量合并，`do_not_pool` 全部文档，交人工判断。

## 10. 确定性与可复现
- 只依赖标准库；不读挂钟、不用随机数；dict/list 以 `core_impl.stable_dumps` 递归排序键序列化。
- 文档按 `source_document_id` 排序，证据按 `locator` 排序，`change_log` 用 step 序号。
- 同输入两次运行，`result.json`、`report.md`、`comparison_matrix.csv` 逐字节一致，用 `python3 -B scripts/selftest.py` 证明。

## 11. 交付文件清单
- `SKILL.md`（本文件）、`scripts/main.py`、`scripts/core_impl.py`、`scripts/selftest.py`、`references/field_dictionary.md`、`references/schema.md`。
- 无示例答案、无预写正式测试产物、无第三方依赖。
