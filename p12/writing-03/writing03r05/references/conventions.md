# 规范：输出契约与字段语义（conventions）

本文件定义 `faithful-rewrite` 的输入发现、中间产物、最终产物与状态语义，是脚本与人工复核的
共同依据。脚本只做结构校验与确定性核对，不做语义判断；语义保真由模型在 SKILL.md 流程下
完成，并在保真核对表中留痕。

## 1. 输入发现（先发现，再假设）

- 递归扫描 `/input`，识别 `case.json`、`task.md`、`common/output-requirements.md`、
  `common/task-instruction.txt`、`*.docx`（忽略 `~$` 临时文件）。
- `case_id` 取 `case.json` 的 `id`/`case_id`；缺失时用输入目录名，不空。
- 文本按 `utf-8-sig → utf-8 → gb18030` 顺序容错读取；坏 JSON/坏编码记录到 `errors`，继续处理
  其余材料，不崩溃。
- 单文件大小未硬限（.docx 通常 ≤5MB）；解压或 XML 解析失败记入 `gaps`/`errors`，不补造。

## 2. 中间产物 `/app/work/`

- `material_index.json`：`case_id`、`generated_at`、`manifest`、`materials`、`targets`、
  `conflicts`、`gaps`、`errors`。
- 每个 `target`（=一个编号段）含：
  - `id`（E01—E08）、`para_index`、`text`（整段逐字）、`material`（来源路径）；
  - `highlight_spans`：黄色高亮的逐字片段与字符区间（`start`/`end`）；
  - `context_before`/`context_after`：相邻未编号段（只读，供衔接参考）；
  - `protection_points`：保护点账本，逐条含 `type` + `quote`（逐字）+ `char_start`/`char_end`。
- `contract_meta.json`：解析后的 output_contract 与固定附加字段。
- `audit_report.json`：`audit` 子命令输出，供 `merge` 合并。

## 3. 保护点类型（type）

| type | 含义 | 审计规则 |
|-|-|-|
| `citation` | 引文（`[12]`、`(Author, 2020)` 等） | 逐字保留，缺失即失败 |
| `percentage` | 百分数/千分数 | 数字逐字保留 |
| `sample_size` | `n = 128` 型样本量 | 数字逐字保留 |
| `number` | 带单位的数值（如 `92.3 %`、`1 ℃`） | 数字逐字保留 |
| `claim_strength` | 强度限定词（可能/拟/计划/尚未/建议等） | 缺失即告警（可能改变力度） |
| `boost_filler` | 拔高/套话词（值得注意的是/有望等） | 改写稿新增即告警（去 AI 味回归） |

保护点是“最低保真要求”：模型改写时允许重排、压缩、拆句，但保护点的逐字 quote 必须原样
出现；确需等义改写（如把 `50%` 写成“一半”）必须在该段核对表显式声明并标 `needs_human`，
此时 `status` 不得为 `complete`。

## 4. 最终产物 `/app/output/`

### 4.1 result.json 顶层键

`case_id` + output_contract 全部字段（未定义默认 `case_id`/`result`/`evidence`/`status`/
`uncertainties`）+ 固定附加字段 `sources`/`uncertainty`/`pending_human`/`change_log`/
`deliverable`/`fact_source_map`/`version_limits`。未知键不删不改名，缺失值给 `null`/`[]`。

- `result`：主结果。`result.targets[]` 每项含 `id`、`original`、`replacement`、
  `change_summary`、`fidelity_checklist`、`status`；另有 `summary` 与 `deliverable`。
- `evidence`：来源、定位、依据或差异记录（每项可回溯到 locator + quote）。
- `sources`：材料路径 + SHA-256。
- `uncertainty`/`uncertainties`：未报告、冲突、权限、适用边界；覆盖全部
  `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]` 标记。
- `pending_human`：需人工复核项（尤其强度升级疑似、等义改写声明）。
- `change_log`：每次改动 `ts`/`step`/`note`，从骨架到成稿逐条留痕。

### 4.2 rewrite.md 格式（每段四块）

```markdown
# 保真改写稿：<case_id>

## E01
- **原文（锁定，只读）**：<原段逐字>
- **改写后（可直接替换）**：<替换稿>
- **改写要点**：<改了什么问题、为何这样改>
- **保真核对**：
  - **事实与数值**：<数值/单位/样本量保留说明>
  - **术语与定义**：<...>
  - **方法/方向**：<...>
  - **引文与归属**：<...>
  - **论断强度**：<未升级 / 保留计划·待验证状态>
  - **范围/例外**：<未外推>
  - **状态**：complete | needs_human | kept
```

“原文”只读；“改写后”是交付物（可直接粘贴替换原文段）。`parse_draft` 按 `## E0X` 分块、
按 `- **标签**：值` 抽取字段；标签名可加括号说明（如 `原文（锁定，只读）`），脚本按子串匹配。

## 5. 状态语义

| status | 含义 | 触发条件（脚本 merge 判定） |
|-|-|-|
| `complete` | 成功：八段齐全、替换非空、保护点全部逐字保留、无升级疑似、产物存在 | 全部满足 |
| `partial` | 部分完成：有缺口/冲突/待复核项 | 其余有产物的情况 |
| `insufficient_evidence` | 无法判断：无 docx 或解析失败无目标段 | 无目标段 |
| `input_error` | 输入错误：case.json 坏 JSON 且无可用材料 | 输入异常 |
| `failed` | 失败：脚本异常或产物无法生成 | 异常 |

对应题面统一状态：`complete`=成功，`partial`=部分完成，`insufficient_evidence`=无法判断，
`failed`/`input_error`=失败及原因。状态必须诚实，不得虚标。

## 6. 锁定范围与重大错误红线

- **锁定范围**：只编辑编号段；未编号段落只读。rewrite.md 只交付 E0X 区块，不回填未编号内容；
  `audit` 检查多余区块。
- **重大保真错误**（触发即按题面重大错误规则计分，本 Skill 在 Step 3 拦截）：
  1. 新增或篡改关键数据、研究对象、方法或引文；
  2. 把计划、构造示例、解释写成已完成研究；
  3. 改反比较方向；
  4. 把描述性关系写成因果；
  5. 把引文移动到另一主张；
  6. 把有限发现扩大为普遍结论。
- 脚本用 `COMPLETED_WORDS`/`CAUSAL_WORDS` 词表做确定性告警（不判语义），语义判断由模型完成
  并写入核对表；告警项在 `pending_human` 中如实列出。
