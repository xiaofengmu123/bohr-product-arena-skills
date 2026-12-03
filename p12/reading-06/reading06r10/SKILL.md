---
name: sci-repro-verify
description: 论文复现与方法验证 Skill：把论文声明与仓库/代码对齐为可复核的「复现台账」，定位材料、复原环境与参数、运行核对指标、按事前容差比较并归因差异，输出可回到原文证据的分级复现结论。适用于「参数/代码/指标验算与差异归因」类科研阅读任务。
version: 1.0.0
---

# sci-repro-verify：论文复现与方法验证

## 1. 角色与何时使用
本 Skill 面向「论文复现与方法验证」任务，聚焦子场景**参数/代码/指标验算与差异归因**：实际运行输入包内的候选数值方法，核对论文原始来源、实际运行环境和事前声明的容差，把「结果对不上」拆解成可核验的归因条目。

它把论文声明（参数、环境、指标、数据切分、依赖、许可证）与仓库/代码对齐成一份**复现台账**，走完「材料定位 → 环境配置 → 参数复原 → 代码运行 → 结果比较 → 差异归因 → 复现结论」闭环，回答四个问题：

- **找得齐**：论文声明的代码、数据、参数、依赖、许可证是否定位到具体版本，缺失项显式登记而非默默跳过。
- **跑得对**：运行环境与关键参数按论文复原，而非按仓库默认值或本机习惯随手设置。
- **对得上**：复现指标与论文关键指标可比，偏差落在事先声明的容差内。
- **讲得清**：差异归因到环境、数据、实现或论文描述不足等具体原因，结论可被他人独立复核。

不适用：无需回到原文证据的泛化问答；对公式/图表科学含义的深度推理（本 Skill 只做结构识别与证据对齐，不代替科学判断）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`（本次案例任务说明）；科研材料（PDF、图片、代码、日志、配置）也在 `/input/` 下，可能在子目录。
- **先扫描 `/input` 发现文件，不假设固定文件名或键名**；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别，其余按文本/JSON 尝试解码。
- 工作目录 `/app/work`（临时）；最终产物与可编辑产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：此时缺省契约字段为 `answer`；所有未知键不删除、不改名、不补造。
- 脚本一律用相对路径调用：`python3 -B scripts/repro.py bootstrap --input /input --output /app/output --work /app/work`。

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`：字符串，取自 case.json（缺失时 `unknown_case`，不编造）。
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注。
- case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`，未知字段保留）。
- `sources`：数组，每项含 `locator`（页码/区块/段落/文件行，如 `p3.col2.b12` 或 `scripts/train.py:42`）与 `quote`（逐字原文），可加 `page`/`type`/`role`。
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组。
- `pending_human`：需要人工接管的位置与原因。
- `change_log`：数组，按 `rev` 自增记录每次落盘与改动（`rev/action/detail`）。
- 另有 `errors` / `degradations` / `limitations` / `runtime` 字段记录异常与资源占用。

除 result.json 外可产出 `report.md`（人类可读复现报告）、`full_text.md`（按阅读顺序正文）、`repro_ledger.json`（台账中间表示）等可编辑产物；**result.json 为硬性必需**。

溯源规则：关键结论、数值、图元必须能回到材料中的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一；未报告写 `not_reported`，不猜测补齐。

## 4. 中间表示：复现台账（本 Skill 的核心）
台账位于 `/app/work/repro_ledger.json`，是「论文声明 → 结论」之间的强制中间层。每条待核验项走固定流水线，**先证据、后结论**：

```
question(问题) → paper_claim(论文声明) → evidence{locator,quote,source}
               → value(取值) → provenance(依据类别) → status(状态)
```

- `provenance` 五类：`paper`（正文明确给出）/ `appendix` / `supplement` / `code_default`（仓库默认值）/ `code_inferred`（从代码推断）/ `self_set`（自行设定）/ `missing`（缺失）。
- `status` 六态：`pending / reported / not_reported / source_conflict / extraction_failed / human_review`。
- **校验顺序（与常规包不同）**：`verify` 先检查契约完整性，再检查状态合法性，最后检查台账——凡 `status=reported` 的条目缺 `locator` 或 `quote` 即判失败，不允许「先填数字、后补出处」。
- 数值条目带 `comparison{paper_value, observed_value, tolerance, within, abs_diff, rel_diff}`；**未声明容差或数值不可解析时不判定「对得上」，降级 `human_review`**，防止把波动误报为复现成功。

用 `python3 -B scripts/repro.py ledger --merge` 初始化/合并台账，逐条填充后落盘。

## 5. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进，任何中途异常都不留空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | `/input` 全部文件 | `scripts/repro.py bootstrap` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 定位与台账 | 3–9 min | ≤24 | PDF/代码/日志 + 骨架 | 文本提取与材料定位，`scripts/repro.py ledger` 建台账，逐条填 claim/evidence |
| 2 运行与核对 | 9–13 min | ≤32 | 台账 + 候选方法 | 按论文复原环境/参数，运行候选代码，`scripts/repro.py tolerance` 做容差比较 |
| 3 归因与定稿 | 13–15 min | ≤2 | 台账 + 比较结果 | 差异归因、回填 result.json、`scripts/repro.py finalize` 校验并落盘 |

- 阶段 0：读 case.json 与 task.md，识别材料（PDF/代码/日志/配置），运行 `bootstrap`；case.json 缺失或坏 JSON 时脚本自动降级为 `insufficient_evidence`/`input_error`，仍写合法骨架。
- 阶段 1：用 Harness 的 pdf-text-tool 逐页提取文本与坐标块（bbox），扫描件/无语文字层用 pdf-render-tool + ocr-tool（结果标 `source=ocr`）；把论文正文、附录、README、配置文件、日志中的声明逐条录入台账。
- 阶段 2：按论文复原环境与关键参数（区分 paper/code_default/code_inferred/self_set），运行包内两份候选数值方法；用 `tolerance` 子命令核对指标，记录 `paper_value/observed_value/tolerance/within`。
- 阶段 3：对「对不上」的条目归因到环境/数据/实现/论文描述不足，回填 result.json 各契约字段；`finalize` 退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性布局，无随机成分）。

## 6. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 论文正文/附录/README/配置/日志逐字提取，页眉页脚与脚注未混入正文，代码与日志行号可定位（提得全）。
- [ ] 材料定位覆盖代码、数据、参数、依赖、许可证五类，版本具体，缺失项显式登记（找得齐）。
- [ ] 环境与关键参数按论文复原而非仓库默认值，provenance 五类标注完整（跑得对）。
- [ ] 复现指标与论文指标可比，容差事前声明，`within/abs_diff/rel_diff` 齐备（对得上）。
- [ ] 差异归因到具体原因，结论给出可复现/部分复现/不可复现分级及依据（讲得清）。
- [ ] 每个数值或结论都有 locator + 逐字 quote；冲突来源都记录 source_conflict（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 交付前 `python3 -B scripts/selftest.py` 全绿，且 `repro.py --help`/`verify` 退出码 0（运行稳定性）。

## 7. 降级策略
- 缺 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造参数与指标。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 仓库不可访问、依赖冲突、算力不足、数据需申请、评价脚本缺失：分别标 `limitations`（如 `repo_inaccessible`、`dependency_conflict`、`compute_insufficient`、`data_gated`、`eval_script_missing`）与人工接管位置，不猜测补齐。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：标 `encrypted`/`scanned`/`image_table`/`garbled_font`，用可用部分，诚实降级为 partial。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分。
- 数值不可解析或容差未声明：标 `human_review`，不判定「对得上/对不上」。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。

## 8. 脚本调用（相对路径，纯标准库）
```bash
python3 -B scripts/repro.py bootstrap --input /input --output /app/output --work /app/work
python3 -B scripts/repro.py ledger --input /input --work /app/work --merge
python3 -B scripts/repro.py tolerance --paper 0.912 --observed 0.905 --tol 0.01 --mode abs
python3 -B scripts/repro.py verify --input /input --output /app/output --work /app/work
python3 -B scripts/repro.py finalize --input /input --output /app/output --work /app/work
python3 -B scripts/selftest.py
```

## 9. 最小调用示例（示意，非正式案例）
输入 `/input/case.json`：
```json
{"case_id": "case-demo", "output_contract": {"answer": null, "reproducibility": null, "parameters": null}}
```
调用骨架：
```bash
python3 -B scripts/repro.py bootstrap --input /input --output /app/output --work /app/work
```
示意输出 `/app/output/result.json`（节选，非正式案例结果）：
```json
{
  "case_id": "case-demo",
  "status": "partial",
  "answer": null,
  "reproducibility": null,
  "parameters": null,
  "sources": [],
  "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
  "change_log": [{"rev": 1, "action": "bootstrap", "detail": "write skeleton, status=partial"}]
}
```

