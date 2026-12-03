---
name: sci-edit-context-judge
description: >
  科研编辑语境判别引擎：对确定性脚本圈出的疑似 AI 式表达逐项做二元判断（应修改 / 应保留），
  把“命中了形式特征”与“构成编辑问题”分开，保护正式定义、条件与否定范围、方法顺序、证据限定与
  结论边界。每条判断都带 locator + 逐字 quote 的可回查依据，不改写原文、不扩大候选范围，
  产出可复核的 result.json 与更细的 evidence_map。适用于科研写作类“AI 特征复核 / 编辑问题判别”任务。
version: 1.0.0
---

# 科研写作语境判别：AI 特征是否构成编辑问题

## 1. 角色与何时使用

本 Skill 把通用模型约束为“语境化编辑复核引擎”：只对**给定候选清单**逐项下二元结论，禁止扩围，
禁止改写原文；每个结论都挂回原稿的 locator 与逐字 quote，保护正常学术表达。

- **何时使用**：当 `/input/case.json` 的任务要求对脚本命中的疑似 AI 式表达做“应修改 / 应保留”
  二元判断、说明语境功能与处理方向时触发。输入通常是带黄色高亮锚点的 Word 原稿 + 脚本候选清单 +
  作者编辑范围与锁定要求。
- **不使用**：论文生成 / 改写 / 全文润色、无候选清单的开放式审稿、与编辑判断无关的通用任务。
- **相对基础 Agent 的增益**：黄色高亮锚点解析、材料索引、候选全覆盖与越界拦截、二元与不改写强制、
  locator + 逐字 quote 的证据映射、缺项/冲突显式留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、候选清单、编辑范围与锁定要求）与
  `/input/task.md`（题目与评分/运行约定）。
- 原稿为 `.docx`，可能在 `/input/` 或 `/input/materials/` 子目录；候选锚点通常是黄色高亮
  （`w:highlight`），也可能以 JSON 候选清单给出。脚本用 `zipfile + ElementTree` 真解析
  `word/document.xml`，**不依据文件名或领域标签补造内容**。
- 中间产物写 `/app/work/`；最终 `result.json` 写 `/app/output/`。
- 本 Skill 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段（schema 见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- `result`：主结果，逐候选的判断列表（候选编号、锚点、观察到的表达特征、二元结论、语境功能、
  可回查依据、处理方向）；
- `evidence`：更细的 evidence_map（anchor → locator → quote 三段式），与 `result` 对齐；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：材料与文献来源（含 docx SHA-256）；`uncertainties` / `pending_human`：冲突、缺失、
  无法定位、需人工确认项；`change_log`：每次改动的 ts/step/note。

**硬规则**：不改写原文（不得输出 replacement / rewritten_text）；不扩大候选范围（result 中的每个
`candidate_id` 必须在材料索引中，且输入候选必须全覆盖）。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得编造判断、**
**不得杜撰 locator/quote。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，result 为空）。空输入自动降级为 `insufficient_evidence`。

- **Step 1 材料索引与证据抽取**（3–15 分钟，约 10–20 次请求）
  逐段读取原稿与候选清单，把每个候选的锚点、含候选的完整句、前句、后句写回
  `material_index.json`（**每条含 locator + 逐字 quote**）；记录 `gaps`、`conflicts` 与
  作者锁定要求。quote 必须是原稿逐字串，取不到就标 `[无法解析]`。

- **Step 2 逐候选判断**（15–30 分钟，约 15–25 次请求）
  按第 5 节决策规则，为每个候选写出 `observed_feature / verdict / context_function /
  handling_direction` 与 inline evidence；缺项标 `[缺失]` 或 `[待确认]`，不硬填。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence --draft /app/output/result.json
  --index /app/work/material_index.json --work /app/work`，再执行
  `python3 scripts/main.py check ...`；按报告修正悬空来源、缺 locator/quote、缺项、
  二元冲突、越界候选与意外改写。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  自动回填 `evidence`/`sources`/`uncertainties`，状态在无悬空、无缺口、候选全覆盖且 result
  非空时提升为 `complete`；再手工补 `pending_human`，留 5–10 分钟余量。最终
  `python3 scripts/selftest.py` 或 `python3 scripts/main.py selfcheck` 通过后交付。

## 5. 判断规则（核心：命中形式 ≠ 应修改）

对每个候选，先读其所在句 + 前句 + 后句，再问：“删掉/改掉这个表达，是否损失信息或改变命题？”

- **应保留（keep）**——表达承担任一实质功能：
  ① 定义承担（“被定义为 / 即 / 是指”）；② 条件、否定或量词范围（“仅在…下 / 不必然 / 并非 /
  尚不 / 不能排除”）；③ 方法顺序（“先…后… / 依次 / 第 n 步”反映真实操作）；④ 证据与结论边界
  （“初步 / 提示 / 可能与…相关 / 尚需 / 样本量有限”，区分关联与因果）；⑤ 信息性比较或排序
  （比较/排序承载真实差异与等级）；⑥ 信息性强调（“尤其 / 关键 / 显著”在确有证据支撑时）。
- **应修改（revise）**——表达是无信息包装，删除不损失意义：① 空转连接（“值得注意的是 /
  需要指出的是 / 综上所述”后文无承重）；② 装饰性强调（“非常 / 十分 / 极大”程度无据或冗余）；
  ③ 虚假精确（“近年来 / 广泛”与材料不符或无统计支撑）；④ 机械编号（与真实顺序/优先级无关）；
  ⑤ 过度自信或越界推断（关联写成因果、“提示”写成“证实”、观察性研究直接给管理处方）。
- **铁律**：形式命中只是“需要复核”，不是结论；先找功能再下结论，找不到实质功能才判 revise；
  二元输出，不允许“可改可不改”；尊重作者锁定要求，被锁候选默认 keep，冲突写入 uncertainties。

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 逐候选含 候选编号/锚点/表达特征/二元结论/语境功能/依据/处理方向，字段齐全 `[脚本 check]`
- [ ] 每个结论的 locator + 逐字 quote 可在 material_index 回溯，quote 来自原稿逐字串 `[脚本 evidence]`
- [ ] 无悬空来源、无越界候选、输入候选全覆盖、无重复编号 `[脚本 check]`
- [ ] 未改写原文（无 replacement/rewritten_text 字段）`[脚本 check]`
- [ ] 应保留项写清“必须保护的定义/条件/方法顺序/证据边界”；应修改项写清“只清理对象 + 不可丢失信息”
- [ ] 摘要式总评不替代逐项判断；缺项/冲突/无法定位已如实写入 uncertainties/pending_human
- [ ] change_log 从骨架到成稿留痕；`python3 scripts/selftest.py` 退出码 0

完整清单见 `references/checklist.md`；schema 见 `references/conventions.md`。

## 7. 降级策略

- 缺 docx 解析/高亮：改用 JSON 候选清单；仍失败标 `[无法解析]`，不凭文件名/标签补内容。
- 脚本命中项无法在 docx 定位：保留该候选但 locator/quote 置 null，写入 `gaps` 与 `uncertainties`。
- 候选冲突或材料间口径冲突：并列各方 + 来源，标 `[冲突待确认]`，写入 `pending_human`。
- 材料超长 / 格式不认识：按可用部分产出 partial，status=partial，写 limitations。
- 脚本失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 空输入 / 坏 JSON / 坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引（docx 高亮解析） |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote） |
| `scripts/main.py check` | Step 3 字段/二元/范围/不改写三查 |
| `scripts/main.py merge` | Step 4 合并报告，自动回填 evidence/sources/uncertainties |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |
| `scripts/selftest.py` | 同 selfcheck 的独立入口 |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与判断细则）。
