---
name: sci-repro-verify
description: 论文复现与方法验证 Skill：把论文正文/附录/代码/日志对齐为可执行参数表与带容差的指标对比表，实际运行包内两份候选数值方法，核对原始来源、实际环境与事前容差，并逐项归因差异，产出可回到原文页码与区块的 result.json。当需要围绕公开材料论文做“参数/代码/指标验算与差异归因”时使用；鲁棒性版本：空输入、坏 JSON、缺参数、超大文件、方法崩溃均优雅降级且不编造。
version: 1.1.0
---

# sci-repro-verify：论文复现与方法验证

## 1. 角色与何时使用
本 Skill 处理“论文复现与方法验证”的**参数/代码/指标验算与差异归因**子场景：以 /input 中的论文材料与任务说明为事实依据，走完“材料定位—环境配置—参数复原—代码运行—结果比较—差异归因—复现结论”闭环。关键是“找得齐、跑得对、对得上、讲得清”，每个数值结论都能回到原文逐字片段。
适用：复现清单、环境快照、超参复原、训练日志/论文表格对齐、容差对比、差异归因、复现报告。
不适用：无需回到原文证据的泛化问答；把公式/图表科学含义当结论的推理（本题只做结构识别与数值验算，不要求理解科学含义）。
注意：组织方合成试验不是原作者代码、物理实验或全量 PMLB 复现；缺失原始数据/仓库应显式保留，不得用领域标签补造数据。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`；材料（PDF、代码、日志、数据）同在 `/input/` 下，可能在子目录。
- 先扫描 `/input`，不假设固定文件名或键名：PDF 按魔数 `%PDF-`，PNG 按 `\x89PNG`，JPEG 按 `\xff\xd8\xff` 识别；`.py/.m/.jl/.r/.ipynb` 视为候选方法代码。
- 工作目录 `/app/work`（临时）；最终产物与可编辑产物写 `/app/output/`。
- case.json 缺 `output_contract` 时，缺省契约字段为 `answer`；所有未知键不删除、不改名，缺值填 `null`/`[]`。
- 脚本一律相对路径调用，退出码 0 表示已安全落盘（含降级），非 0 才需排查。

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层至少含：
- `case_id`：字符串（坏 JSON 缺 id 时可为 null）；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- case.json `output_contract` 的**全部字段**原样回填（缺值 `null`/`[]`，未知字段保留）；
- `sources`：数组，每项 `{field, locator, quote, page?, type?}`，`field` 指明该证据支撑哪个契约字段，`locator` 为页码/区块/段落（如 `p3.col2.b12`），`quote` 为逐字原文；
- `uncertainty`：`{not_reported:[], conflicts:[], low_confidence:[]}`；
- `pending_human`：需要人工接管或补充的项；`change_log`：每次落盘与改动按 seq 递增记录。
除 result.json 外可产出 `report.md`（人类可读复现报告）、`full_text.md`（按阅读顺序正文）、`params.json`（参数复原表）、`metrics.json`（指标对比表）、`structure.json`；result.json 为硬性必需。
数值/结论必须能回到材料逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `python3 -B scripts/main.py --input /input --output /app/output --work /app/work` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 提取与版式 | 3–12 min | ≤24 | PDF + 骨架 | pdf-text-tool 逐页提取、按阅读顺序还原、`full_text.md`、`structure.json`、`params.json` 初稿 |
| 2 运行与归因 | 12–14.5 min | ≤34 | 初稿 + task.md | `main.py run` 运行两份候选方法、记录环境/种子/退出码、`metrics.json`、compare 容差判定、逐字段回填 + evidence map、`report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | `python3 -B scripts/verify.py --output /app/output/result.json --input /input/case.json` 自检并修正 |

- 阶段 0：读 case.json 与 task.md，运行 main.py；空输入/坏 JSON/缺输入均自动降级为 `insufficient_evidence`/`input_error`，仍写合法骨架，绝不抛异常退出。
- 阶段 1：用 pdf-text-tool 逐页提取文本与坐标块（bbox），还原多栏阅读顺序，分离页眉页脚与脚注；扫描件或无文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。同时按 references/checklist.md 第 1、2 节抽取论文指标与超参，逐项标注 paper-declared / code-inferred / self-set。
- 阶段 2：先声明容差（优先级见 checklist），再用 `python3 -B scripts/main.py run --method … --timeout 120` 运行两份候选方法——运行前检查文件存在、可读、大小、扩展名，记录命令、退出码、耗时、环境快照与 stdout/stderr 尾部；方法崩溃/超时标 `not_run` 不伪造指标。用 `python3 -B scripts/main.py compare --expected … --actual … --tol-rel …` 判定在/超容差，逐条差异归因到 environment/data/implementation/insufficient_description。
- 阶段 3：verify.py 退出码非 0 时修复后重跑；每次落盘前更新 change_log；重复运行结果结构一致（文件列表与布局确定性，仅墙钟时间戳不同）。

## 5. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且为合法 JSON，含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 材料找得齐：论文/代码/数据/依赖/许可证定位到版本，缺失项显式登记，不默默跳过。
- [ ] 参数复原三分类齐全，正文/附录/代码默认值冲突时双记录并标 `source_conflict`。
- [ ] 两份候选方法真实运行，环境/种子/精度/退出码/耗时已记录；未跑通标 `not_run`。
- [ ] 容差在运行前声明，偏差用 compare 判定，无手工心算；口径与统计方式写明。
- [ ] 每条差异归因到 environment/data/implementation/insufficient_description，结论分级 reproducible/partially/not/undetermined。
- [ ] 每个数值/结论都有 locator + 逐字 quote；conflicts 双记录；四态齐全 reported/not_reported/source_conflict/extraction_failed。
- [ ] 未报告不编造，缺软件/缺数据写 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺参数、超大文件、写盘失败各能降级为合法结果（鲁棒性）。
- [ ] 交付前 `python3 -B scripts/main.py --help`、`python3 -B scripts/selftest.py`、`python3 -B scripts/verify.py --help` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略（鲁棒性变体，重点）
- **空输入目录/缺 case.json**：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- **坏 JSON/坏编码**：读文件按 utf-8-sig→utf-8→latin-1 容错，捕获后记入 errors/degradations，继续处理其余材料；case.json 坏 JSON 标 `input_error`。
- **缺参数**：区分三分类，self-set 写入 low_confidence 与 pending_human，不得冒充论文值。
- **超大文件**：单文件 >2MB 跳过并记入 degradations（reason=oversize），不阻断整体。
- **方法崩溃/超时/依赖缺失**：标 `not_run` + limitations（如 missing_software、timeout、crash），保留退出码与 stderr 片段供人工接管。
- **加密 PDF、无文字层扫描件、图片型表格、乱码字体**：分别标 `encrypted`、`scanned`、`image_table`、`garbled_font`，不猜测补齐。
- **写盘失败**：main.py 原子写入并降级到最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 最小调用示例（示意，非正式案例结果）
```bash
# 首次：落盘骨架（3 分钟内必须完成）
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
# 运行候选方法（超时 120s，采集环境/退出码/日志尾部）
python3 -B scripts/main.py run --method /input/methods/method_a.py --timeout 120 --record /app/work/run_a.json
# 差异归因时：确定性容差判定
python3 -B scripts/main.py compare --expected 0.91 --actual 0.905 --tol-rel 0.01
# 定稿前：契约校验
python3 -B scripts/verify.py --output /app/output/result.json --input /input/case.json
# 提交前：鲁棒性自检（合成降级输入，非正式答案）
python3 -B scripts/selftest.py
```
示意输出（标明为示例）：`{"case_id":"…","status":"partial",…}`；正式结果以 /input 实际材料为准。
