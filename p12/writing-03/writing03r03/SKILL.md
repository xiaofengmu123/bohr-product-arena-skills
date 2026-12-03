---
name: faithful-academic-rewrite
description: >
  对给定科研 Word 原稿中已圈定的编号段（E01—E08/E09）做保真改写：逐段交付可直接粘贴的
  替换稿与保真核对表，每个关键改动以 locator + 逐字 quote 溯源到材料，去除 AI 式套话、
  重复、机械结构与拔高，且不改变事实、条件、引文落点、证据关系与论断力度。适用科研写作
  “保真改写 / 去 AI 味”类任务；不用于整篇生成、文献检索或无材料凭空写作。
version: 2.1.0
---

# 科研写作｜保真改写（faithful-academic-rewrite）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“段落级保真改写引擎”：只处理题目已圈定的编号目标段，逐段交付
可直接替换原稿的改写稿与保真核对表，且每条改动都溯源到材料的 locator + 逐字 quote。

- **何时使用**：`/input/case.json` 的任务属于科研稿件的保真改写 / 去 AI 味 / 段内表达改善，
  且输入含带编号目标段（E01—E08，公开开发案例可为 E01—E09）的 Word 原稿。
- **不使用**：整篇生成、纯文献检索、无材料凭空写作、仅问答、改写范围未被圈定的通稿润色。
- **相对基础 Agent 的增益**：目标段索引（编号 + 高亮 + 只读上下文）、逐段保真核对表、
  证据映射（locator + 逐字 quote）、八保护点覆盖率、缺项检测、确定性落盘与收口。

## 2. 输入契约

- 运行时读取 `/input/case.json`（案例编号、任务说明、output_contract、材料清单与约束）与
  `/input/task.md`（题目与评分/运行约定）。案例 Word 原稿可能在 `/input/` 或
  `/input/materials/` 子目录，扩展名为 `.docx`（或 `.doc`）。
- 编号目标段与黄色高亮由脚本真实解析 `.docx`（`zipfile` + `ElementTree`）得到，
  **不依据文件名或领域标签补造内容**。脚本无法解析时，改用 `pdftotext`/渲染/OCR 读取，
  仍失败则标 `[无法解析]`。
- **只读上下文**：未编号段落仅供理解语境，不得改写；每个目标段仅允许改圈定段内的衔接，
  编号（E0X）与高亮定位必须保留可对照。
- 中间产物写 `/app/work/`；最终 `result.json` 写 `/app/output/`。
- 本 Skill 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = 题目统一字段 + 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用 docx 文件名；
- `result`（主结果）：`passages[]`，每段含 `target_id`、`original`、`replacement`、
  `rationale`、`fidelity_checklist[]`；
- `evidence`：每条含 `target_id`、`locator`、`quote`（逐字）、`diff_note`；
- `status`：`complete`（成功）/ `partial`（部分完成）/ `insufficient_evidence`（无法判断）/
  `input_error` / `failed`（失败及原因），与实际完成度一致；
- `uncertainties`：未报告、冲突、权限、适用边界；另保留 `uncertainty` 同义别名；
- 附加固定字段：`sources`（材料文件 + SHA-256）、`pending_human`、`change_log`、
  `errors`、`runtime`（含 `input_sha256` 与 `deterministic`）。

题目 `output_contract` 若定义其他字段，全部原样回填：未知键不删不改名，缺失值给 `null`/`[]`。
完整 schema 与八保护点定义见 `references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与 target_index 索引，之后只做增量改进；
任何阶段不得编造数据、不得改写未编号段落、不得把计划/示例/解释写成已完成研究。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读取 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/target_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，passages 为空）。空输入自动降级为 `insufficient_evidence`。

- **Step 1 逐段诊断与证据抽取**（3–15 分钟，约 10–20 次请求）
  按 `target_index.json` 的 `E01→E08/E09` 顺序逐段读取 `original`/`highlighted`/
  `context_before`/`context_after`，标注问题类型（套话、重复、机械结构、拔高、抽象表态），
  抽取该段事实、数据、术语、方法、引文、前提/否定范围、观测/解释/方案/示例区分、
  结论强度与边界，逐条写回 `result.json` 的 `evidence`（locator + 逐字 quote）。

- **Step 2 逐段改写与核对表**（15–30 分钟，约 15–25 次请求）
  对每段产出 `replacement`（可直接粘贴）、`rationale`（改法依据）与
  `fidelity_checklist[]`（逐项含 `aspect`/`status`/`check`/`evidence`）。`status` 取
  `preserved`（保留）/`adjusted`（等价调整）/`flagged`（存疑）；`flagged` 必须同步写入
  `uncertainties`。缺项标 `[缺失]` 或 `[待确认]`，不硬填。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行
  `python3 scripts/main.py evidence --result /app/output/result.json --index /app/work/target_index.json --work /app/work`
  再执行
  `python3 scripts/main.py check --result /app/output/result.json --index /app/work/target_index.json --work /app/work`，
  按报告修正悬空/缺失目标、空段、空核对表、quote 不可回溯、status 虚标。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并报告并自动回填 `uncertainties`/`sources`/`status`（仅在无硬性问题、目标段齐全、
  quote 均可回溯、deliverable 已产出时提升为 `complete`）；手工补 `pending_human`；
  留 5–10 分钟余量。最终执行 `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 `case_id` + 题目 output_contract 全字段 + `status`/`sources`/
      `uncertainties`/`uncertainty`/`pending_human`/`change_log`，可 `json.load`（S4）
- [ ] 每段是可直接替换原稿的成稿，不是提纲、写作建议或素材堆叠（R4、S1）
- [ ] 每个数值/术语/方法/引文/结论边界可在 `evidence` 的 locator + 逐字 quote 回溯（R1/R2、S2）
- [ ] 每段 `fidelity_checklist` 覆盖八保护点，`flagged` 已写入 `uncertainties`（R1/R2、S2）
- [ ] E01—E08/E09 全部覆盖，无悬空/缺失目标，`original` 与材料逐字一致（R4）
- [ ] 只改圈定段，未编号段落与编号标记保持不动；无计划/示例/解释写成已完成研究（R1/R2）
- [ ] 摘要与结果、正文与证据、方法与步骤无未说明冲突；冲突标 `[冲突待确认]`（R2）
- [ ] `status` 诚实：有缺项用 `partial`，不虚标 `complete`；`change_log` 留痕（S4）
- [ ] 同一输入两次运行 `target_index.json` 与 evidence/check 报告字节一致（S4、确定性）

完整清单与处置动作见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 `.docx` 解析/OCR：用 `pdftotext`/渲染/OCR；失败把该段标 `[无法解析]`，不凭文件名或
  标签补写；无法定位编号段时 `status=insufficient_evidence`。
- 缺高亮/缺图注/材料超长/格式不认识：按可用部分产出 `partial`，写入 `uncertainties` 与
  `errors`，说明未处理部分及原因。
- 材料间冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 引文取不到全文：仅用给定元数据，缺失字段写 `unknown`，不杜撰 DOI。
- 脚本运行失败：保留已落盘骨架，手工补字段，失败原因如实写入 `errors`。
- 空输入/坏 JSON/坏编码：脚本不崩溃，写合法 `insufficient_evidence`/`input_error`。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 目标段索引抽取 |
| `scripts/main.py extract` | 仅重新抽取 `target_index.json` |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote） |
| `scripts/main.py check` | Step 3 目标段/字段/八保护点覆盖率/状态诚实性检查 |
| `scripts/main.py merge` | Step 4 合并报告并收口 `result.json` |
| `scripts/main.py selfcheck` / `scripts/selftest.py` | 最小夹具全流程自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema、八保护点、状态映射）与
`references/checklist.md`（清单与降级规则）。

## 8. 确定性与复现（本版侧重点）

- 脚本侧：所有文件遍历、目标段排序、JSON 序列化均确定性（`sort_keys` + 固定顺序），
  不使用随机数；`runtime.input_sha256` 记录输入指纹，便于比对两次运行是否为同一输入。
- 模型侧：按固定顺序 `E01→E08/E09` 处理；若模型支持 `temperature=0`/贪心采样则固定，
  并在 `change_log` 记录模型与采样设置；不支持时记录实际设置，不隐瞒随机性。
- 复现门槛：同一 `input_sha256` + 同一模型/采样设置应产出相同改写内容；
  `selftest.py` 已验证索引与报告层的字节级确定性，内容层由 Step 4 的 `input_sha256` 复现。
