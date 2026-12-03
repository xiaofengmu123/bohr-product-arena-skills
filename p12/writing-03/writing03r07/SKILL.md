---
name: fidelity-revision-writing
description: >
  在给定 Word 科研稿件中，仅对已编号（固定案例 E01—E08、公开开发案例 E01—E09）且黄色高亮
  定位的段落做保真改写：诊断 AI 式问题，通过拆句、重排、压缩把抽象表态落到具体命题，同时
  逐段出具保真核对表，保护事实、条件、引文落点、证据关系与论断力度。产出可直接粘贴替换的
  改写稿、可复核的 result.json（case_id/result/evidence/status/uncertainties 及附加字段）。
  核心保证：每个目标段的改写与核对都回溯到材料段落 locator + 逐字 quote，未编号段落只读，
  缺项显式标注，空输入/坏 JSON/缺参数/超大文件优雅降级不崩溃。
version: 2.0.0
---

# 科研写作｜保真改写（fidelity-preserving revision）

## 1. 角色与何时使用

把通用模型约束为"保真改写引擎"：只在给定 Word 稿件中处理已编号（E01—E08，开发案 E01—E09）
且黄色高亮定位的段落，逐段交付可直接粘贴替换的成稿 + 保真核对表；未编号段落只读，不进入编辑范围。

- **何时使用**：当 `/input` 的任务是"科研写作·保真改写"类（对圈定段落的 AI 特征改写），目标是
  "逐段替换稿 + 保真核对表 + result.json" 时触发。
- **不使用**：整篇重写、纯文献检索、无材料凭空写作、仅问答。
- **相对基础 Agent 的增益**：锁定段识别与逐字锚定、八项保真矩阵（R1/R2）、锁定段越界检查、
  缺证据显式标注、逐段核对表、可复核 result.json、鲁棒降级。

## 2. 输入契约

- 运行时读 `/input/case.json`（案例编号、Word 材料与逐案说明；可能是 `input.json` 或带 BOM/坏编码）
  与 `/input/task.md`。
- 材料是 `.docx`，可能在 `/input/` 或 `/input/materials/` 子目录；脚本用 zipfile + XML 解析
  `word/document.xml`，识别 E01—E08 编号与黄色高亮，**不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`，最终产物写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径 `scripts/main.py` 调用，
  路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + 统一输出字段 + 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`/`case`，缺省用文件名；
- `result`：主结果（逐段替换稿 `{E0X: {original, replacement, locator}}`）；
- `evidence`：来源、定位（段落编号/文件/段落序号）、原文逐字 quote 与改写差异记录；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainties`：未报告、冲突、权限与适用边界项；
- 附加：`sources`、`uncertainty`（规范化汇总）、`pending_human`、`change_log`、`errors`、`degradations`、`runtime`。

逐段替换稿写 `/app/output/replacements.md`：每个目标段含【原文 quote】【改写稿】【保真核对表】；
可选再写 `/app/output/manuscript_revised.md`（替换稿回填上下文的预览稿）。要求 docx 时另行说明并尽量渲染。
完整 schema 见 `references/conventions.md`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得编造
事实、引文或锁定段内容。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）：读 `/input`，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/case_profile.json`（段落级索引：每段 locator + 逐字 quote + 是否目标段/黄色高亮）与
  `/app/output/result.json`（status=partial）。空输入/坏 JSON 自动降级。
- **Step 1 诊断与证据抽取**（3–15 分钟，约 10–20 次请求）：逐目标段诊断 AI 式问题（套话、重复、
  机械结构、拔高），抽取需保留项（数值/单位/样本量/术语/引文落点/比较方向/结论强度/适用边界），
  写回 `case_profile.json` 的 `targets`（每条含 locator + 逐字 quote + 保留清单 + 冲突/缺口）。
- **Step 2 逐段改写**（15–30 分钟，约 15–25 次请求）：按 output_contract 与八项保真矩阵改写每个
  目标段，写 `/app/output/replacements.md`；只改圈定段落，未编号段落只读；缺项标 `[待确认]`/`[缺失]`，不硬填。
- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）：执行
  `python3 scripts/main.py evidence --draft /app/output/replacements.md --profile /app/work/case_profile.json --work /app/work`
  再执行
  `python3 scripts/main.py check --draft /app/output/replacements.md --profile /app/work/case_profile.json --result /app/output/result.json --work /app/work`，
  按报告修正缺段、缺 quote、锁定段越界、编号冲突。
- **Step 4 收口**（40–50 分钟，约 5–8 次请求）：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  把 evidence/check 报告与逐段替换稿合并回 result.json（自动回填 sources/evidence/uncertainties，
  仅当 E01—E08 全覆盖、无锁定段越界、无缺 quote 且 deliverable 已产出时 status=complete）；手工补
  pending_human，渲染预览；留 5–10 分钟余量。最终 `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 合法 JSON，含 case_id + result/evidence/status/uncertainties + sources/change_log `[脚本]`
- [ ] E01—E08 全部覆盖，每段有原文逐字 quote + 改写稿，可直接粘贴替换 `[脚本 evidence]`
- [ ] 只改圈定段落：锁定段逐字符不变，未编号段落未进入改稿
- [ ] 事实/术语/样本量/数值/单位/引文落点/比较方向/结论强度与原文一致，无新增事实、无因果或外推增强（S2/R1/R2）
- [ ] 套话/重复/机械结构已压缩，成稿具体顺畅，段落功能保留（S1/R3）
- [ ] 每条保留项在 case_profile 有 locator + quote；缺证据标 `[待确认]`/`[缺失]`（S2）
- [ ] 体裁/语言/锁定范围/作者要求已按输入配置读取（S3）
- [ ] change_log 留痕；status 与完成度一致；不确定项写入 uncertainties/pending_human（S4）
- [ ] 空输入/坏 JSON/缺参数/超大文件已跑 selftest，不崩溃（鲁棒性）

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 .docx 解析/高亮丢失：用可用工具；失败标 `[无法解析]`，不凭文件名/标签补写。
- 引文取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 缺图注/材料超长/格式不认识：按可用部分产出 partial，status=partial，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 空输入/坏 JSON/坏编码/缺参数/超大文件：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 |
| `scripts/main.py evidence` | Step 3 保真核对（逐段覆盖 + quote + 锁定段越界） |
| `scripts/main.py check` | Step 3 字段/覆盖/待确认标记一致性三查 |
| `scripts/main.py merge` | Step 4 合并报告与替换稿到 result.json |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（docx 解析 + 校验 + 自检） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
