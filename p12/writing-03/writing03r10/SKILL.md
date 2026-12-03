---
name: fidelity-rewrite
description: >-
  在给定科研 Word 原稿的编号高亮段（E01–E08/E01–E09）内做“保真改写”：先诊断 AI 式
  问题（套话、无效重复、机械结构、拔高），再用拆句、重排、压缩改善表达，同时逐条保护
  事实与状态、数据与基准、术语定义、方法方向、引文落点、证据关系与论断力度；产出
  可直接粘贴的干净替换稿 + 可复核的保真核对表，写 /app/output/result.json
  （case_id/result/evidence/status/uncertainties + sources/change_log 等）。适用于
  科研写作赛道固定案例 C01–C03 与公开案例 P01。
version: 1.0.0
---

# 科研写作｜圈定段保真改写（fidelity rewriting）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“先诊断、后保真改写”的引擎：只处理题面圈定的编号高亮段，
在既定编辑目标内改善表达，并逐条守住事实、条件、引文落点、证据关系与论断力度。

- **何时使用**：`/input/case.json` 属于科研写作的“圈定段改写”，输入含带 E0X 编号与
  黄色高亮的 Word 原稿，目标是产出可替换稿 + 保真核对表时触发。
- **不使用**：无材料凭空写作、整文重写、文献综述生成、与保真改写无关的通用任务。
- **相对基础 Agent 的增益**：docx 段落级定位与高亮抽取、六维保护元素清单、论断力度
  状态锁定（方案≠已完成、描述≠因果、有限≠普遍）、干净替换稿与核对表分离、缺项标注。

## 2. 输入契约

- 运行时读 `/input/case.json`（id/case_id、output_contract、材料路径或随附材料）与
  `/input/task.md`；统一字段以题面 `case_id/result/evidence/status/uncertainties` 为准。
- 材料：`/input/` 或 `/input/materials/` 下的 `.docx`；用 `scripts/main.py init` 解析
  （zipfile + ElementTree，纯标准库），**不依据文件名或领域标签补造内容**。
- 定位：正则识别 `E01…E08`（公开案例 `E01…E09`）编号段；黄色高亮 span 为具体编辑目标；
  未编号段落为只读上下文，不得改动。
- 中间产物写 `/app/work/`；最终替换稿、核对表与 `result.json` 写 `/app/output/`。
- 脚本仅用标准库，从 Skill 根目录 `/skills/weekly-skill` 以相对路径 `scripts/main.py`
  调用，路径参数经命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层含 `case_id` + 统一字段 `result` / `evidence` /
`status` / `uncertainties` + 固定附加 `sources` / `pending_human` / `change_log` /
`errors` / `runtime`；若 `case.json` 有 `output_contract`，其余键**原样回填**，未知键不删
不改名，缺值给 `null`/`[]`。

- `status` ∈ `complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `result`：逐段替换稿映射 + 保真核对表摘要；
- `evidence`/`sources`：每条事实/条件的来源（材料位置 + 逐字 quote）；
- `uncertainties`/`pending_human`：未确认、冲突、缺失、需人工复核项；
- `change_log`：每次改动的 ts/step/note。

主产物两份，**替换稿与证据分离**（保证可直接粘贴，对应 R4）：

1. `/app/output/rewrites.md`：E0X 逐段**干净**替换稿（无内联标记），可直接粘贴回 Word；
2. `/app/output/fidelity_map.json`：逐段诊断 + 六维保护元素（locator + 逐字 quote + 判据），
   由 `merge` 从 `segment_index.json` 机械生成，保证正文与核对表一致。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与段索引，之后只做增量改进；任何阶段
不得编造数据、引文、数值或结论。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/segment_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，result 未产出）。空输入自动降级 `insufficient_evidence`，坏 JSON 为
  `input_error`。

- **Step 1 段级诊断与保护元素抽取**（3–15 分钟，约 10–20 次请求）
  逐段读 `segment_index.json`，为每个 E0X 填 `diagnosis`（AI 式问题 + 动作）、
  `epistemic_status`（observed/interpreted/planned/exemplified/explained/concluded/mixed）、
  `protected_elements[]`（每条含 id、category、original_quote、locator、verdict）。quote 必须
  是材料原文字串，取不到标 `[无法解析]`。

- **Step 2 逐段改写**（15–30 分钟，约 15–25 次请求）
  按诊断改写每个 E0X，只动高亮表达 + 段内衔接；替换稿写 `/app/output/rewrites.md`（干净文本，
  分节 `## E0X`），同时回填各段 `replacement` 与每条元素的 `rewritten_quote`；缺项标
  `[缺失]`/`[待确认]`，不硬填。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence --draft ... --index ... --work ...` 与
  `python3 scripts/main.py check ...`，按报告修正：悬空/缺 locator/缺 quote、E01–E08 缺号、
  论断力度漂移、核对表判据缺失、占位符残留。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`，
  回填 sources/uncertainty/evidence/result，status 仅当证据/检查全过且产物齐备才升 complete；
  手工补 pending_human，跑 `python3 scripts/selftest.py` 通过后交付；留 5–10 分钟余量。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 5. 六维保护元素与论断力度（核心新设计）

每条保护元素 `{id, category, original_quote, locator, rewritten_quote, verdict, note}`：

| category | 保什么 | 对应评分 |
|-|-|-|
| fact | 研究状态/对象、数据与比较基准 | R1 |
| term | 术语与定义 | R1 |
| method | 方法步骤与方向 | R1 |
| cite | 引文与归属落点 | R2 |
| scope | 共同前提、否定范围、适用边界 | R2 |
| strength | 观测/解释/方案/示例区分 + 论断力度 | R2 |

每段另锁定 `epistemic_status`，改写后必须一致：**禁止** plan→completed（方案写成已完成）、
descriptive→causal（描述写成因果）、有限→普遍、把引文移动到另一主张。
`verdict` ∈ preserved（含义保留，措辞可换）/ adjusted（重排但实质不变）/ removed（有意删除，
须在 removed_notes 说明理由）/ risk（可能漂移，须人核）/ pending_review（未核）。

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 合法且含 case_id + 统一字段 + sources/change_log（对应 S4/R4）
- [ ] rewrites.md 是 E01–E08 完整干净替换稿，可直接粘贴，非提纲/建议/素材堆叠（R4/S1）
- [ ] 每段 diagnosis 定位了 AI 式问题并给出拆句/重排/压缩动作（S1/R3）
- [ ] 每个数值/术语/方向/引文/限定都进 protected_elements 且有 locator+逐字 quote（R1/R2）
- [ ] 每段 epistemic_status 改写前后一致，无 plan→completed / 描述→因果 / 有限→普遍（R2）
- [ ] 每条 cite 归属与落点未移动；DOI/卷期缺失写 unknown，不杜撰（R2）
- [ ] 只改高亮表达与段内衔接，未编号段落未动（R3 锁定范围）
- [ ] 每条元素有 verdict；risk/pending_review/removed 已进 uncertainties/pending_human（R4/S2）
- [ ] E01–E08 编号连续无缺号、无占位符残留（脚本 check）
- [ ] change_log 从骨架到成稿留痕；errors/降级如实记录，无编造（S4）

完整清单与降级见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略

- 缺 docx 解析：用 zipfile+XML 抽取；失败该段标 `[无法解析]`，不凭文件名/标签补写。
- 找不到编号/高亮：按可用段落产出，编号缺失段标 `[待确认]`，status=partial。
- 文献取不到全文：仅用给定元数据，缺字段写 unknown，禁止补 DOI。
- 材料冲突：并列各方+来源，标 `[冲突待确认]`；取舍时显式声明依据。
- 缺图注/材料超长/格式不认识：按可用部分产出 partial，写入 uncertainties 与 limitations。
- 脚本失败：保留已落盘骨架，手工补字段，如实记入 errors。
- 输入空/坏 JSON/坏编码：不崩溃，写合法结果（insufficient_evidence/input_error）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 解析 docx、落盘骨架 + 段索引 |
| `scripts/main.py evidence` | Step 3 六维保护元素溯源校验 |
| `scripts/main.py check` | Step 3 段齐全/编号/占位/引用三查 |
| `scripts/main.py merge` | Step 4 回填并升 status，生成 fidelity_map.json |
| `scripts/main.py selfcheck` / `scripts/selftest.py` | 最小夹具自检，退出码 0 通过 |

`scripts/rewrite_core.py` 为共享实现（docx 解析、段索引、证据/一致性校验、收口），被
main.py/selftest.py 复用；全部脚本无随机性、无外部依赖、无联网，同一输入重复运行结果一致。

详见 `references/conventions.md`（schema 与字段）、`references/checklist.md`（清单与降级）。
