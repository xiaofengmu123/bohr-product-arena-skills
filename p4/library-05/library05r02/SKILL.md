---
name: library-repair-engine
description: 科研文档库修复 Skill：在 900 秒 / 64 请求预算内，对给定文件库完成确定性盘点、去重、版本/别名/冲突识别、检索索引、恢复/索引操作记录与可复跑交接清单。前 3 分钟先落盘 partial 骨架，之后只做增量改进；证据逐条溯源（locator + 逐字 quote），缺料如实降级。适用"阅读批注与知识沉淀"赛道真实文件库输入（文件、别名、行政版本备注、元数据、检索问题、恢复/索引操作）。
version: 2.0.0
---

# 科研文档库修复：盘点、去重、版本/别名、检索与可复跑交接

## 1. 角色与何时使用

本 Skill 解决一类明确问题：科研资料散落在多位置（多版本、重复下载、别名、临时笔记、元数据），
需要整理成「可检索、可交接、可复跑核对」的清单，并保留版本与别名关系。

**适用**：给定输入目录，盘点文件/目录/权限、识别重复/版本/别名/冲突、建立检索索引、
回答检索问题、执行并记录恢复/索引操作、记录跳过/失败/冲突与恢复方式。

**不适用**：文献检索与内容判断、学术写作、目录治理长期归档制度。

**关键判断**：实际输入画像是「真实文件库 + 别名 + 行政版本备注 + 元数据 + 检索问题 +
恢复/索引操作」。因此本 Skill 实现为**确定性盘点引擎 + 模型语义解释两层分离**：
哈希去重、归一化 stem 版本分组、显式关系读取、关键词检索由脚本确定性完成；
行政版本备注裁定、别名语义、检索最终答案由模型写入 `draft.json`，每条带证据，再由 `check`
机械校验逐字命中。PDF/扫描件文本层与 OCR 属外部工具职责，缺失时如实标注，不编造。

## 2. 输入契约

- 运行时输入在 `/input`：`case.json`（任务与 `output_contract`）、`task.md`，及 `/input/` 下材料。
- 工作目录 `/app/work`，最终产物写 `/app/output/`（含 `result.json`）。
- 六个命令都支持 `--input/--work/--output` 覆盖默认目录；默认路径也必须能直接跑。
- **先发现，再假设**：不假设 `case.json` 固定键名，不假设材料文件名；
  `output_contract` 可能缺失或为 dict/list 两种形态，两种都要逐键回填。
- 文本按 `utf-8-sig` 容错读取；坏 JSON、坏编码、不可读文件都降级并记录，不崩溃。

## 3. 输出契约

`/app/output/result.json` 必须包含：

- `case_id`：从输入原样带回，不允许被改写；
- **`output_contract` 的全部字段**：dict/list 形态都支持，逐键回填，缺值 `null`/`[]`，不改名、不删未知键；
- 信封字段：`status`（`ok | partial | insufficient_evidence | input_error`）、`sources`、
  `uncertainty`（对象）、`change_log`（操作记录，含 before/after/reason/locator）；
- 另附：`result`（盘点摘要与分组）、`claims`（逐条结论带证据）、`uncertainties`、
  `pending_human`、`errors`、`degradations`、`runtime`。

其他产物（可打开、可编辑、可复现）：

| 文件 | 内容 |
|---|---|
| `library_index.json` | 完整盘点：文件清单 + 分析（别名/版本/冲突/索引），确定性无时间戳 |
| `evidence_map.json` | 逐条 claim 的 `source_id + locator + 逐字 quote` 映射 |
| `inventory.md` | 可读交接清单 |
| `recovered/`（如 case 要求恢复） | 确定性恢复的文件副本 |

**溯源硬要求**：每条结论（重复、版本、别名、检索命中、跳过、操作）都要能指回材料的逐字片段
（`source_id` + `locator` + `quote`）。冲突信息不隐藏：同一指标两个来源不一致时都记录并标
`source_conflict`。缺值写 `pending_human` 或 `not_reported`，不虚构引用、DOI、数值。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

**硬规则：前 3 分钟内必须落盘一版 `result.json` 骨架（`status=partial`），之后只做增量改进。**
`init` 是第一步且自身即写骨架；`build` 的兜底只防 0 分，不可能拿完整分。
接近时限立即 `build` 收口，绝不因追求完整而留下空产物。

| 步骤 | 输入 | 输出 | 时间预算 | 模型请求 |
|---|---|---|---|---|
| 1. `python scripts/main.py init` | `/input` | 扫描盘点 → `work/library.json`、`output/result.json`（partial 骨架）、`work/draft.json` 模板 | ≤60s | 0 |
| 2. `python scripts/main.py show` | `work/library.json` | 打印带 locator 的文件/分组/问题/错误清单 | ≤30s | 0 |
| 3. 阅读 + 写 `work/draft.json` | show 输出 | 模型只补充语义解释（行政版本备注、别名裁定、检索答案、修正启发式分组），每条带 evidence | ≤700s | 约 30–40 |
| 4. `python scripts/main.py check` | `work/draft.json` | `work/check_report.json`（结构 + source_id 存在 + quote 逐字命中） | ≤30s | 0 |
| 5. `python scripts/main.py build` | library + draft | `output/result.json` + 三个产物，无条件收口 | ≤60s | 0 |
| 6. `python scripts/main.py selfcheck` | `/app/output` | 复检 result.json 与产物是否齐全 | ≤30s | 0 |

**只运行 `build` 就结束、不读材料不写 draft，视为未完成。** `build` 会标 `status=partial` 并在
`degradations` 写 `no_draft`。

`work/draft.json` 结构（模板见 `scripts/rules.py` 的 `NOTE_TEMPLATE`/`QUERY_TEMPLATE`）：

```json
{
  "case_id": "…",
  "notes": [{"target": "F004", "kind": "alias|version|metadata|correction|query_answer|operation|conflict|recovery",
             "text": "…", "basis": "…", "confidence": "explicit|inferred|heuristic",
             "evidence": [{"source_id": "F004", "locator": "materials/x.pdf", "quote": "逐字片段"}]}],
  "queries": [{"query_id": "Q1", "answer": "…", "status": "answered|no_direct_match|insufficient_evidence",
               "evidence": [{"source_id": "F004", "locator": "…", "quote": "…"}]}]
}
```

## 5. 自检清单（build 后逐项核对，对应评分维度）

- [ ] **实际效果·完成度**：`result.json` 可解析，`case_id` 与输入一致；文件/重复/版本/别名/冲突与输入一一对应。
- [ ] **实际效果·正确性**：每条 claim 的 `quote` 在材料中逐字命中；定位用 `rel_path + sha256`，不张冠李戴。
- [ ] **实际效果·完整性**：覆盖各类文件类型、元数据字段、目录层级、重复、版本差异、权限与来源。
- [ ] **实际效果·可核验性**：`evidence_map.json` 含 locator + quote；同输入两次运行除 `runtime` 外逐字节一致。
- [ ] **使用增益**：`init` 一步完成盘点并先落骨架，人工返工少；`check` 拦截编造与错源。
- [ ] **可靠体验**：六个子命令均退出码 0；空输入/坏 JSON/缺目录/无文本层/损坏/权限不足均降级不崩溃。
- [ ] **生态贡献**：SKILL.md 说明齐全；脚本纯标准库、相对路径、可独立复跑；`selftest.py` 可自检。

## 6. 降级策略（缺数据/缺软件必须如实标注，不允许编造）

| 场景 | 处置 |
|---|---|
| 材料不足 / 无文本层 | `status=insufficient_evidence`，缺口写 `pending_human` |
| 缺外部工具（pdftotext/OCR/office） | 只做字节级盘点，`degradations` 标 `pdf_text_no_tool:pdftotext`，不假装有文本层 |
| 加密/损坏/权限不足/超大文件 | `errors`/`degradations` 逐条记录，文件标 `unreadable`/`hash_skipped_oversize` |
| 坏 JSON / 坏编码 | 捕获并记录到 `errors`，继续处理其余材料，退出码仍为 0 |
| 启发式版本/别名分组 | `confidence=heuristic` + `uncertainty`；行政版本备注（`explicit`）可覆盖 |
| 冲突（同 stem 不同哈希且无版本标记） | 标 `source_conflict`，进 `pending_human`，不擅自裁定 |
| 输出目录不可写 | 降级到 `<work>/output_fallback`、再 `skill_output/`，并记 `degradations` |

**退出码恒为 0**：真实问题写进 `errors`/`degradations`，不靠退出码表达。所有状态与缺口必须自洽。

## 7. 脚本与文件

| 文件 | 作用 |
|---|---|
| `scripts/main.py` | 六命令入口（init/show/check/build/selfcheck）、契约回填、交付收口 |
| `scripts/libcore.py` | 确定性引擎：盘点、哈希、类型/编码探测、版本/别名分组、索引、检索、恢复执行 |
| `scripts/rules.py` | 工作稿模板 + 机械校验（纯函数）+ 契约解析 + 相位预算 |
| `scripts/selftest.py` | 离线自检：空输入/坏 JSON/缺 case.json/无 draft 四场景冒烟 |
| `references/contract.md` | 字段级契约、定位规范、状态语义 |
| `references/checklist.md` | 本地冒烟协议与核对清单 |

最小调用示例（**示意输出，非正式案例结果**）：

```bash
python scripts/main.py init      # 扫描 /input，写 partial result.json 骨架
python scripts/main.py show      # 读带 locator 的盘点，再写 /app/work/draft.json
python scripts/main.py check     # 机械校验 draft
python scripts/main.py build     # 收口：result.json + library_index.json + inventory.md
python scripts/main.py selfcheck # 复检产物
```
