---
name: fidelity-rewrite
description: >
  对给定科研 Word 原稿中已编号圈定的段落做"去 AI 味"保真改写：定位编号段与黄色高亮，
  把每段拆成八类保真原子单元（研究状态/数据基准/术语/方法方向/引文归属/前提与否定范围/
  观测与方案区分/结论强度，外加数值与锁定文本），逐段产出可直接替换的改写稿与保真核对表，
  并用 result.json 统一承载 case_id/result/evidence/status/uncertainties。
  适用于"只改圈定段落、逐条可复核、缺项如实标注、不编造"的科研写作改写任务。
version: 2.0.0
---

# 保真改写（fidelity-preserving scientific rewriting）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"保真改写引擎"：只在给定 Word 原稿的编号圈定段落内改写，
逐条记录诊断、原子事实与改动，产出可直接替换的成稿与可逐行复核的核对表。

- **何时使用**：当 `/input/case.json` 的任务属于科研写作"保真改写"——给定 Word、
  编号段落 E01—E08、黄色高亮定位表达，目标是去套话/去重复/去拔高并把抽象表态落到具体命题，
  同时保住事实、条件、引文落点、证据关系与论断力度时触发。
- **不使用**：全文生成、无材料写作、纯问答、对未圈定段落的大范围改写。
- **相对基础 Agent 的增益**：八类保真原子单元分解、结构化中间产物（plan.json /
  passage_model.json）、逐行核对表、范围校验、诚实降级，缺什么标什么。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、case_id、材料清单或 Word）与
  `/input/task.md`（题目与评分/运行约定）。
- Word 材料可能在 `/input/`、`/input/materials/` 子目录，或以 base64 内嵌在 case.json；
  用脚本标准库 `zipfile`+`xml` 真实解析 `.docx`（含黄色高亮），**不依据文件名或标签补造数据**。
- 中间产物写 `/app/work/`；最终产物写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **题目 output_contract 全部字段** +
固定附加字段（详见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `case_id`/`id`/`caseId`，缺省用输入目录名；
- output_contract 字段：`result`（主结果）、`evidence`（来源、定位、依据或差异）、
  `status`、`uncertainties`（未报告/冲突/权限/适用边界）；
- 附加字段：`sources`、`uncertainty`（uncertainties 的对象化摘要）、`pending_human`、
  `change_log`、`errors`、`degradations`、`runtime`。

`status` 取 `complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致。
另产出可编辑交付物：`/app/output/rewrites.md`（逐段替换稿）、
`/app/output/fidelity_checklist.md`（核对表）、`passage_model.json` 与 `plan.json`（审计副本）。
每个事实/数字/引文/方向挂 `[S:unit_id]` 溯源，每条引用 `[C:key]` 在文末定义且真正支撑所在句。
完整 schema 见 `references/conventions.md`。

## 4. 结构化中间产物（本版核心：中间表示与可复核）

- `plan.json`：逐目标的 `diagnosis → plan → protected_points → status`（planned/rewritten/checked/blocked）。
- `passage_model.json`：逐目标的 `original_verbatim`、`flagged_spans`（黄色高亮）、
  `atomic_units`（每条含 locator + **逐字 quote**）、`rewrite`、`fidelity_rows`。
- 八类原子单元直接对应评分 R1/R2：`research_state`、`data_baseline`、`term_definition`、
  `method_direction`、`citation`、`premise_negation`、`obs_expl_plan`、`claim_strength`，
  外加跨类 `number_unit` 与 `locked_text`。这一中间表示让"保没保住"可从逐字 quote 机械复核。

## 5. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与 passage_model 骨架，之后只做增量改进；
任何阶段不得编造数据、引文或结论。**

- **Step 0 骨架与解析**（0–3 分钟，约 4–8 次请求）
  读取 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work` 与
  `python3 scripts/main.py parse --input /input --work /app/work`；
  得到 `contract_meta.json`、`material_index.json`、`passage_model.json`、`plan.json` 与
  `/app/output/result.json`（status=partial）。空输入自动降级 `insufficient_evidence`。

- **Step 1 原子分解**（3–12 分钟，约 8–15 次请求）
  逐段 E01—E08 抽取 `atomic_units`（每类含 locator + 逐字 quote），记录 `conflicts`/`gaps`，
  写回 `passage_model.json`；`plan.json` 填诊断与改写意图。

- **Step 2 改写**（12–30 分钟，约 12–20 次请求）
  逐段写 `rewrite`（可直接替换、只改圈定段，C01 的 E01 按保留例外处理），同步填
  `fidelity_rows`（原文 quote → 改稿对应 → 状态）。缺项标 `[缺失]`/`[待确认]`，不硬填。

- **Step 3 复核**（30–42 分钟，约 6–10 次请求）
  执行 `python3 scripts/main.py check --work /app/work --result /app/output/result.json`；
  按报告修复缺段/缺 quote/缺行/越界/悬空引用。

- **Step 4 收口**（42–50 分钟，约 4–6 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work --output /app/output`；
  status 仅在编号段齐、无悬空、无缺口且交付物已产出时升为 `complete`；手工补 `pending_human`；
  留 5–10 分钟余量，最终 `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 6. 自检清单（逐条对应 S1–S4）

- [ ] result.json 合法，含 case_id + output_contract 全字段 + sources/uncertainty/pending_human/change_log
- [ ] 编号段 E01—E08 齐，每段改写稿完整可直接粘贴，未编号段落未改
- [ ] 每个 atomic_unit / fidelity_row 有 locator + 逐字 quote，quote 来自材料原文
- [ ] 数值/单位/样本量/引文/术语/方向/范围全保留；无拔高、无因果升级、无计划→已完成
- [ ] 核对表逐行对应原文与改稿，状态准确（preserved/changed_intentionally/needs_review）
- [ ] 缺项/冲突/待确认已写入 uncertainties 与 pending_human，不编造
- [ ] change_log 从骨架到成稿留痕；脚本 check/merge/selftest 通过

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略

- 缺 docx/解析失败：改用 txt/md/内嵌文本；失败标 `[无法解析]`，不凭文件名或标签补写。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 缺 quote/缺全文：仅用给定原文，缺失字段写 `[待确认]`/`unknown`，不杜撰。
- 缺编号段/材料超长/格式不认识：按可用部分出 `partial`，写入 limitations 与 uncertainties。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（contract_meta/material_index/result.json） |
| `scripts/main.py parse` | 解析 docx/文本 → passage_model.json + plan.json |
| `scripts/main.py check` | Step 3 契约/编号段/溯源 quote/核对行三查 |
| `scripts/main.py merge` | Step 4 合并并出 rewrites.md / fidelity_checklist.md |
| `scripts/main.py selfcheck` / `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
