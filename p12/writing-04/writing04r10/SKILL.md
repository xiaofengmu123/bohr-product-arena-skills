---
name: ai-feature-context-judge
description: >
  科研写作语境判别引擎：对确定性脚本圈出的疑似 AI 式表达逐项复核，判定其是否构成真实编辑问题。
  核心保证：候选编号、命中特征、二元结论（应修改|应保留）、语境功能、可回查依据、处理方向六要素齐全；
  每条依据以 locator + 逐字 quote 回溯到 Word 原稿高亮锚点，强制二元输出、不越出候选范围、不输出改写稿，
  保护承担定义、方法顺序、适用条件、否定与证据/结论边界的正常学术表达。适用于 writing 赛道“AI 特征是否构成编辑问题”。
version: 2.0.0
---

# 科研写作语境判别（AI 特征是否构成编辑问题）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“语境判别复核引擎”：确定性脚本只命中**形式**（比较句、编号结构、强调语、模糊限定、排比等），本 Skill 判断该形式在当前语境中是否真的构成编辑问题。

- **何时使用**：`/input/case.json` 的任务属于“对脚本圈出的疑似 AI 式表达逐项判定应修改/应保留”时触发。
- **不使用**：纯文献检索、论文生成/改写、与“候选判别”无关的通用写作任务。
- **核心增益**：docx 高亮锚点抽取、形式命中与编辑结论解耦、语境功能判定框架、二元覆盖与依据可回溯校验。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、候选编号清单、作者编辑范围、锁定要求、术语或研究设计说明）与 `/input/task.md`（题目与评分约定）。
- Word 原稿与候选材料在 `/input/` 或 `/input/materials/` 下；`case.json` 可能内嵌候选编号清单。docx 用标准库 zipfile + ElementTree 解析，**高亮锚点来自 `<w:highlight>`**，不依据文件名或领域标签补造内容。
- 中间产物写 `/app/work/`；最终 `result.json` 与可读预览写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下用相对路径 `scripts/main.py` 调用。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层含：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文档中 C0X/P0X 编号，再缺省用文件名；
- `result`：逐候选判断数组（主结果）。每项含 `candidate_id`、`verdict`（仅 `应修改`/`应保留`）、`verdict_key`（`revise`/`keep`）、`expression_features`、`context_function`、`evidence`（`locator` + 逐字 `quote`）、`handling_direction`；
- `evidence`：与 result 对齐的可复核依据（候选编号 → locator + quote + basis_type）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainties` / `sources` / `uncertainty` / `pending_human` / `change_log` / `runtime` / `errors`；
- output_contract 全部字段原样回填（未知键不删不改名，缺失给 `null`/`[]`）。

主结果以 `result.json` 为准；另写 `/app/output/review.md` 作人类可读预览（表格），仅供 M02 记录，不替代 result.json。

**硬约束**：不输出改写稿；不把未命中句列为处理对象；候选编号与输入一一对应，无缺项/重复/多余。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 result.json 骨架，之后只做增量改进；任何阶段不编造候选、依据或结论。**

- **Step 0 读取与骨架**（0–3 分钟，4–8 次请求）
  读 `/input/case.json`、`/input/task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  落盘 `contract_meta.json`、`material_manifest.json`、`/app/output/result.json`（status=partial，result=[]）。
- **Step 1 锚点抽取与 IR**（3–12 分钟，8–15 次请求）
  执行 `python3 scripts/main.py extract --input /input --work /app/work`
  解析 docx，产出 `case_ir.json`（候选编号、高亮锚点逐字 quote、段落/句 locator、前后句上下文、gaps/conflicts）。
- **Step 2 逐项判断**（12–28 分钟，20–30 次请求）
  对每个候选按第 5 节框架输出六要素，写入 result.json 的 `result` 与 `evidence`；缺证据标 `[无法解析]`/`[待确认]`，不硬判。
- **Step 3 校验**（28–36 分钟，4–6 次请求）
  执行 `python3 scripts/main.py validate --result /app/output/result.json --ir /app/work/case_ir.json --work /app/work`
  校验二元覆盖、六要素、quote 可回溯；修正缺项/多判/悬空依据。
- **Step 4 收口**（36–46 分钟，3–5 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并报告、自动回填 sources/uncertainty/change_log，状态由 partial 升 complete 当且仅当覆盖完整、无非法结论、无缺失依据、无越界；补 pending_human，写 review.md。
  最终 `python3 scripts/main.py selfcheck` 退出码 0 后交付。

（时间与请求数为预算示意；核心是“先落盘、再增量、终校验”。）

## 5. 判断方法论（本 Skill 核心，S1/S2/R2/R3 依赖）

**原则：形式命中 ≠ 编辑问题。** 脚本命中是“线索”，不是“结论”。

对每个候选执行七步：

1. **锁锚点**：按 candidate_id 在 IR 找到高亮锚点，摘录候选所在句逐字文本作 quote。
2. **取窗口**：取候选句 + 紧邻前句 + 后句；C03 挑战案例回看本段与前后段要点。
3. **认形式**：比较结构 / 编号枚举 / 强调语（importantly、notably、值得注意的是）/ 模糊限定 / 排比 / 转折填充。
4. **判功能**：该形式是否承载或支撑合法话语功能——定义、方法顺序、适用条件、否定/排除、证据边界、因果 vs 关联、结论/临床边界、测量互证、伦理边界、命题、价值表述、纯连接/程度排序。
5. **出结论**：承载/支撑合法功能 → `应保留`（保护该功能）；冗余、空洞、过度推断 → `应修改`（只清理该表达）。
6. **写方向**：`应保留`写保护什么、为何不可删；`应修改`写只清理哪类表达 + 明确“不得”删除/削弱的信息。
7. **守边界**：不输出改写稿、不列未命中句、不按命中词机械判错。

**易误伤红区（默认应保留，除非形式确属冗余且删除不损失功能）**：正式定义、方法顺序、适用条件、否定范围、证据边界、结论边界、因果限定、临床适用范围、测量互证、伦理边界。完整判定树与红区见 `references/decision-framework.md`。

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 可 `json.load`，含 case_id + result/evidence/status/uncertainties + output_contract 全字段（R4/S4）
- [ ] 候选编号与输入一一对应，无缺项/重复/多余 ID，未把未命中句列为处理对象（R3/R4/S2）
- [ ] 每个候选 verdict 严格二选一（应修改/应保留），无空值/第三值（R1/S2）
- [ ] 每个候选六要素齐全；每条依据有 locator + 逐字 quote，quote 可在原稿逐字找到（R2/S1）
- [ ] `应修改`项说明只清理对象与不可丢失信息；`应保留`项说明保护的功能（R3/S2）
- [ ] 未输出改写稿；命中形式与编辑结论分离，未机械判错（S1/S2）
- [ ] 缺证据/冲突/权限边界已写入 uncertainties/pending_human，无编造（S4）
- [ ] change_log 记录每次改动；`scripts/main.py selfcheck` 退出码 0（S4）

完整清单与处置动作见 `references/checklist.md`。

## 7. 降级策略

- docx 解析失败：标 `[无法解析]`，只用给定元数据，不凭文件名补候选/依据。
- 候选清单与高亮锚点数量不一致：按文档顺序配对并写入 `[待核]`，不虚构编号。
- 证据 quote 取不到原文字串：写 `[待确认]`，计入 uncertainty，禁止凭常识补写。
- 体裁/范围/锁定要求缺失：按通用六要素产出 partial，status=partial，写 limitations。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法 result.json（`insufficient_evidence`/`input_error`）。
- 脚本失败：保留已落盘骨架，手工补字段，如实记录到 errors。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 |
| `scripts/main.py extract` | Step 1 docx→IR（锚点+locator+quote+上下文） |
| `scripts/main.py validate` | Step 3 二元覆盖/六要素/quote 可回溯校验 |
| `scripts/main.py merge` | Step 4 合并报告、回填与状态提升 |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 通过 |
| `scripts/selftest.py` | 同 selfcheck 的独立入口 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/decision-framework.md`（判定树与红区）、`references/checklist.md`（清单与降级）。
