---
name: sci-repro-verify
description: 论文复现与方法验证 Skill，聚焦“参数/代码/指标验算与差异归因”：把科研材料组织成可复核的复现闭环（材料定位→环境配置→参数复原→代码运行→结果比较→差异归因→复现结论）。每个关键结论带 locator+逐字 quote，result.json 字段逐一对齐 output_contract 并含 change_log；缺数据/缺软件如实标注 limitations，不编造。当需要复现论文数值方法、对齐参数与指标并交付可复核结果时使用。
version: 1.0.0
---

# sci-repro-verify：论文复现与方法验证

## 1. 角色与何时使用

本 Skill 把一次“论文复现与方法验证”组织成七环节闭环：**材料定位 → 环境配置 → 参数复原 → 代码运行 → 结果比较 → 差异归因 → 复现结论**。适配本题“参数/代码/指标验算与差异归因”子场景：实际运行包内候选数值方法，核对原始来源、实际环境与事前容差。组织方合成试验不是原作者代码、物理实验或全量 PMLB 复现；**缺失的原始数据/仓库必须显式保留为 not_reported，不得补造**。

何时使用：需要从科研材料中抽取复现清单、复原参数、比较指标、归因差异并产出可回到原文证据的 `result.json` 时。

不适用：无需回到原文证据的泛化问答；需要推断公式/图表科学含义的推理（本 Skill 只做证据核对与验算记录，不替代领域专家判断）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；科研材料（PDF、图片、文本、仓库说明）也在 `/input/` 下，可能在子目录。
- **先扫描 `/input` 再假设**：不假设固定文件名或键名。PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别，文本按扩展名识别；文本一律 `utf-8-sig` 容错读取。
- `case.json` 可能缺 `output_contract`：此时缺省契约字段为 `answer`。所有未知键不删除、不改名。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`，其中 `result.json` 为硬性必需。
- 脚本一律相对路径调用：`python3 -B scripts/main.py ...`；脚本只依赖标准库。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层字段如下：

- `case_id`：字符串，取自 `case.json`。
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注。
- **`output_contract` 的全部字段**：原样键名平铺在顶层，值逐一对齐；缺值给 `null`/`[]`，未知字段保留，不删除、不改名。
- `reproduction`：七环节对象，每环节含 `status`（`done|partial|skipped|blocked`）、`summary`、`evidence`（引用 `sources` 下标）、`missing` 数组。
- `sources`：数组，每项含 `locator`（页码/区块/字段/文件行）与 `quote`（逐字原文），可加 `page`/`type`。
- `uncertainty`：`{not_reported, conflicts, low_confidence}` 三个数组；冲突信息两项都记录并标 `source_conflict`，不静默择一。
- `field_status`：`{字段: {status, evidence, note}}`，状态取 `reported|not_reported|source_conflict|extraction_failed`（初始 `pending`）。
- `pending_human` / `errors` / `degradations` / `limitations` / `runtime` / `change_log`。

除 `result.json` 外可产出可编辑产物：`report.md`（复现报告）、`full_text.md`（阅读顺序正文）、`structure.json`（结构初稿）、`parameter_table.md`、`comparison_table.md`。关键数值、超参、指标必须能回到材料逐字片段。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 `result.json` 骨架，之后只做增量改进。任何中途异常都不许留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | `/input` 全部文件 | `bootstrap` 写 `result.json` 骨架 + `work/manifest.json` |
| 1 证据提取 | 3–11 min | ≤20 | PDF + 骨架 | `extract` 文字层、`full_text.md`、`structure.json`、逐页块坐标 |
| 2 复现工作流 | 11–14.5 min | ≤36 | 初稿 + `task.md` | 七环节逐条填 `set-field`/`annotate`，生成 `report.md` |
| 3 定稿 | 14.5–15 min | 剩余 | `result.json` | `verify` 自检并修正，最后落盘 |

- **阶段 0**：读 `case.json` 与 `task.md`，识别 PDF 与材料，运行 `python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work`；case.json 缺失/坏 JSON/无材料时脚本自动降级，仍写合法骨架且退出码 0。
- **阶段 1**：用 Harness 的 pdf-text-tool 逐页提取文本与坐标块（`page/x0/top/x1/bottom/text`）；扫描件或无文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。多栏还原阅读顺序，分离页眉页脚/脚注；机械文字层可用 `extract` 子命令兜底。
- **阶段 2**：按七环节逐项推进，每个契约字段用 `set-field` 填值并登记 locator+quote；未报告用 `annotate --kind not_reported`，冲突用 `--kind conflict`，低置信用 `--kind low_confidence`，缺软件/数据用 `--kind limitation`。
- **阶段 3**：`python3 -B scripts/main.py verify --input /input/case.json --output /app/output/result.json`；退出码非 0 时按报错修复后重跑。
- 每次落盘自动追加 `change_log`；脚本无随机成分，重复运行结果一致。

### 阶段 2 字段填值规则

- `reported`：有逐字证据，`set-field` 带 `--quote` 与 `--locator`。
- `not_reported`：材料未报告，`set-field --status not_reported`，不编造数值。
- `source_conflict`：两个来源不一致，全部记录并 `annotate --kind conflict`。
- `extraction_failed`：扫描件/乱码/图片表格读不出，标 `limitations` 后如实降级。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] `result.json` 存在且为合法 JSON；含 `case_id`、`status`、全部 `output_contract` 字段、`sources`、`uncertainty`、`change_log`（调用与易用 3 分）。
- [ ] 七环节闭环完整：材料定位、环境配置、参数复原、代码运行、结果比较、差异归因、复现结论均有结论或明确的 missing（任务完成度 15 分）。
- [ ] 关键指标、超参、数据切分与论文表图对齐，差异落在事前声明的容差内且口径明确（结果正确性 15 分）。
- [ ] 每个关键结论/数值/超参都有 locator + 逐字 quote；冲突来源不隐藏（结果可核验性 5 分、完整性 5 分）。
- [ ] 字段状态覆盖 `reported/not_reported/source_conflict/extraction_failed`，无悬空 `pending`（输出契约完整）。
- [ ] 未报告内容不编造；缺软件/缺数据写 `limitations`，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺 case.json 三种情况各降级为合法结果且退出码 0（异常处理 3 分）。
- [ ] 交付前 `scripts/selftest.py` 与 `main.py --help`、`verify` 各跑一遍退出码 0（运行稳定性 4 分）。
- [ ] 文档含使用说明、适用条件、限制与失败处理，脚本/模板可被他人复用（生态贡献 10 分）。

## 6. 降级策略

- 缺材料或材料不足以回答：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 pdftotext/OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 `partial`。
- 写盘失败：降级为最小合法产物（至少 `case_id`+`status`+`limitations`），不让进程崩溃。
- 冲突信息：两项都记录并标 `source_conflict`，禁止静默择一。

## 7. 调用示例（示意，非正式案例结果）

```bash
python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work
python3 -B scripts/main.py extract   --input /input --output /app/output --work /app/work
python3 -B scripts/main.py set-field --output /app/output --field answer --value "0.92" \
  --status reported --locator p3.col1.b2 --quote "accuracy 0.92"
python3 -B scripts/main.py annotate  --output /app/output --kind limitation --text "repo 缺失，无法运行"
python3 -B scripts/main.py verify    --input /input/case.json --output /app/output/result.json
```

## 8. 参考资源

- `references/reproduction-protocol.md`：七环节判定规则与口径/容差规范。
- `references/evidence-and-degradation.md`：证据溯源格式与降级/limitations 词表。
