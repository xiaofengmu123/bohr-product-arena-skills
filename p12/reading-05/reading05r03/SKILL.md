---
name: sci-formula-reading
description: 科研文献公式解析与可复核核验 Skill。从科研 PDF、出版商 XML/MathML、公式图像中提取公式并产出 LaTeX、变量符号表（区分原文定义/上下文推断/常识补充）、推导前提与边界条件、数值代入核验，全部结论带 locator+quote 回原文。附带确定性脚本（bootstrap/main/selftest），同输入两次运行 result.json 字节级一致。当需要解析科研公式、做变量对齐、推导分步解释或数值复算并交付可复核结果时使用。
version: 1.0.0
---

# sci-formula-reading：科研公式解析与可复核核验

## 1. 角色与何时使用

把一份科研材料（PDF、出版商 XML/MathML、公式图像）解析为可复核结构：公式 LaTeX、变量表、推导前提、数值核验结论。本版侧重点为**自检与确定性**：同输入两次运行，`/app/output/result.json` 字节级一致；`scripts/selftest.py` 提供机器可勾选的自检，`references/checklist.md` 提供人工核对清单，`references/conversion-spec.md` 说明 MathML→LaTeX 转换规则与 structure.json 契约。

适用于科研阅读题里的公式转写、变量解释、推导说明、数值核验与知识结构化。不适用于：无需回原文证据的常识问答、需要理解公式科学含义并推出新结论的推理（本题按结构与证据还原，不负责发现新定理）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；科研材料（PDF、图片、文本、`artifacts/*.xml`）也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名：PDF 按 `%PDF-` 魔数，图片按 PNG/JPEG 魔数，XML 按 `<`/扩展名识别。
- 工作目录 `/app/work`（临时），最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：此时缺省契约字段为 `answer`；所有未知键不删除、不改名，缺值给 `null`/`[]`。
- 脚本一律用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约

- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`（字符串）与 `status`（`ok | partial | insufficient_evidence | input_error` 之一，诚实标注）；
  - `case.json` 中 `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`）；
  - `sources`：数组，每项含 `locator`（如 `artifacts/source-formulas.xml:L12` 或 `p3.col2`）与 `quote`（逐字原文），可加 `page`/`type`；
  - `uncertainty`：`{not_reported, conflicts, low_confidence}` 三个数组；
  - `pending_human`、`change_log`、`runtime`（`schema_version`/`content_hash`/`deterministic`）、`errors`/`degradations`/`limitations`、`artifacts`。
- 除 result.json 外可产出 `full_text.md`（按阅读顺序正文）、`structure.json`（公式、结构特征、符号清单、文本清单）、`report.md`（人类可读摘要）。
- 每个关键结论、数值、符号定义必须回到材料中的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进；任何中途异常不许留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | 运行 `scripts/bootstrap.py`，写 result.json 骨架 + `/app/work/manifest.json` |
| 1 提取与结构 | 3–12 min | ≤24 | PDF/XML + 骨架 | `pdf-text-tool` 逐页提文本；`scripts/main.py` 解析 MathML→LaTeX，写 `full_text.md`、`structure.json` |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填 `output_contract`、变量表、推导步骤、数值核验，写 `report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | 运行 `scripts/selftest.py` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，运行 `scripts/bootstrap.py`；case.json 缺失或坏 JSON 时自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：用 pdf-text-tool 逐页提取文本与坐标块；扫描件或无文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`；运行 `scripts/main.py` 解析 XML 中的 MathML，转换 LaTeX 并提取 `has_fraction/has_script/has_root/max_depth/brace_balance` 等结构特征。
- 阶段 2：按 `output_contract` 逐字段填值，每条结论回填 locator+quote；变量定义标注「原文定义 / 上下文推断 / 常识补充」三态；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`。
- 阶段 3：`python3 -B scripts/selftest.py --input /input --output /app/output --work /app/work`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`（用 `seq` 递增，不写墙钟时间）；重复运行结果一致（排序遍历、`sort_keys`、无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log、runtime（调用与易用）。
- [ ] 每个声明的公式都有 LaTeX 与变量表，不只贴孤立 LaTeX；上下标、括号层级、希腊字母、单位一一对应（认得准）。
- [ ] 每个符号有原文定义、取值范围与单位，三态区分，不按常识猜测（讲得清）。
- [ ] 推导拆成可检查步骤，标明假设、近似与边界条件，写清跨公式依赖（推得顺）。
- [ ] 可计算处给出代入数值、中间值与成立范围，符号/单位/数量级错误能被流程发现（算得回）。
- [ ] 每个结论/数值/图元有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 状态四态齐全；未报告内容不编造；缺软件/缺数据写 limitations（诚实性）。
- [ ] 空输入、坏 JSON、缺输入各能降级为合法结果；单文件 >2MB 跳过并记录（异常处理）。
- [ ] 同输入两次运行 result.json 字节级一致；`selftest.py` 退出码 0（确定性）。
- [ ] 交付前 `bootstrap.py --help`、`main.py --help`、`selftest.py --help` 与 selftest 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略

- 缺材料或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节、公式与数值。
- 无公式表示（如某案例只有文本快照、无 MathML/TeX/可复算原始数据）：`status=partial` 或 `insufficient_evidence`，不反推公式、不把未知填 0。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型公式、乱码字体：分别标 `limitations`（`encrypted`、`scanned`、`image_formula`、`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR/latex-compiler 不可用）：标 `missing_software`，改用可用部分，诚实降级为 `partial`。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃；骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 最小调用示例（示意输出，非正式案例）

```bash
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
# [bootstrap] status=partial files=3 result=/app/output/result.json
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
# [main] status=ok formulas=4 symbols=12 files=3
python3 -B scripts/selftest.py --input /input --output /app/output --work /app/work
# [selftest] failed=0 warned=0 checked=10
# [selftest] PASS (all hard checks) exit=0
```
