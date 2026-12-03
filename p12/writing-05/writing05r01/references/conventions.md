# 规范：输出契约与证据溯源（Conventions）

本文档定义本 Skill 的输入发现、输出 schema、证据溯源结构与「三分类」规则。脚本只做
机械校验，语义判断由调用方（模型）依据本规范完成。

## 1. 输入发现

- 运行时读 `/input/case.json`（或 `input.json`/`task.json`，容错匹配）与 `/input/task.md`。
- 材料可能以三种形态出现：
  1. `/input/materials/*` 下的 `.md/.txt/.json/.csv/.tsv/.yaml` 文本（直接读）；
  2. `.pdf`（用 `pdftotext`/渲染/OCR 真实解析，**不凭文件名补内容**）；
  3. 内联在 `case.json` 的 `materials`/`data`/`content` 字段。
- 图片表格用渲染/OCR；失败标 `[无法解析]`，不编造。
- 单文件读取上限 2MB；超限跳过并记入 `degradations`。

## 2. 输出契约（result.json）

顶层必须含：

| 键 | 说明 |
|-|-|
| `case_id` | 来自 `case.json` 的 `id`/`case_id`，缺省取文件名 |
| `status` | `complete \| partial \| insufficient_evidence \| input_error \| failed` |
| `deliverable` | 主产物相对路径（默认 `discussion.md`），未产出为 `null` |
| `evidence_map` | 细粒度证据映射（数组，见 §4） |
| `fact_source_map` | 压缩视图：`claim_id -> {locator, quote}` |
| `sources` | 每条事实/引用的扁平来源（locator + quote + 强度） |
| `uncertainty` | 待确认/冲突/缺失/无源数字/悬空 hedge 项 |
| `pending_human` | 需作者人工决断的项 |
| `change_log` | 每次改动 `{ts, step, note}` |
| `errors` / `degradations` | 失败与降级记录 |
| `runtime` | `{start_ts, end_ts, seconds}` |

**output_contract 回填规则**：`case.json` 的 `output_contract` 若是 dict，原样保留每个键
（值不改名、不删未知键，缺失给 `null`/`[]`）；若是 list，逐项视为字段名回填；缺省用
`deliverable / fact_source_map / evidence_map / version_limits / word_range`。契约字段与固定
字段同名时，固定字段语义优先，契约原始值仍保留在对应键。

## 3. 主产物（讨论正文）

- 默认写 `/app/output/discussion.md`（Markdown，可编辑，保留层级与段落）。
- **正文不附来源表、不附自评表**：溯源信息全部进 `result.json` 与 `/app/work/`，正文保持
  干净、可直接继续编辑（对应题面「正文不另附来源表或自评表」）。
- 若 `output_contract` 指定其他交付文件名/格式，按契约命名并同步更新 `deliverable`。
- 要求 docx 时另渲染真实 PDF/预览供核对，但讨论正文本身仍以可编辑文本为准。

## 4. evidence_map 结构（每条结论一条记录）

```json
{
  "claim_id": "F-01",
  "category": "finding",
  "claim_type": "reported_finding",
  "claim_text": "正文中的原句（可被脚本定位）",
  "source_locator": "materials/record.md#p3",
  "source_quote": "材料中的逐字片段",
  "source_status": "explicit",
  "evidence_strength": "reported",
  "hedge": "none",
  "hedge_terms": [],
  "notes": ""
}
```

### 4.1 字段语义

- `claim_id`：正文结论唯一编号，建议前缀 `F`（finding）/`Q`（question）/
  `S`（suggestion）/`L`（limitation）/`B`（boundary）/`N`（negative）。
- `category`（三分类 + 边界类）：
  - `finding` 研究事实（材料直接或合理推断出的结果）
  - `question` 待核实问题（提纲中尚未证实的疑问）
  - `suggestion` 未来建议（后续研究可做之事）
  - `limitation` 真实限制（材料明确承认的缺陷）
  - `boundary` 设计边界（适用条件/纳入排除/样本范围）
  - `negative_result` 阴性结果（无显著差异、未观察到）
- `claim_type`（细粒度，判定词）：
  `reported_finding | inferred_finding | design_boundary | negative_result |
  real_limitation | unverified_question | future_suggestion | external_generalization`
- `source_status`：`explicit`（材料明说）/ `implicit`（材料隐含，需推断）/
  `absent`（材料缺失）/ `pending`（待确认）。
- `evidence_strength`：`reported`（明报）/ `observed`（可观察）/
  `inferred`（推断）/ `hypothesized`（假设）/ `not_reported`（未报告）。
- `hedge`：`none`（无防御性表达）/ `supported`（有依据的限定）/
  `unsupported`（无依据的退让，需去除或改写）。

### 4.2 溯源铁律

1. 每个数值、单位、样本量、显著性、图注、关键结论都应有 `claim_id`，并能回溯到
   `source_locator + source_quote`。
2. `source_quote` 必须是材料**逐字原文字串**；取不到写 `[无法解析]`，且 `source_status`
   标 `absent`/`pending`，绝不补写。
3. `claim_text` 必须是正文中真实存在的句子（脚本按子串定位），否则报 `orphan_claim`。
4. 材料冲突并列各方 + 来源，标 `source_conflict`，取舍时显式声明依据。

## 5. 三分类规则（核心方法）

把提纲与材料中的每一句主张先归入三类，再落笔：

- **研究事实（finding）**：材料报告或可直接推出的观察结果。正文用肯定/定量表述，
  不加无依据的削弱词；适用范围（人群、条件、时间窗）一并写明。
- **待核实问题（question）**：提纲标「待核实」「会不会」「可能还有」「是否」的项。
  正文不得写成研究已经存在的缺陷；要么给有依据的答案，要么改为明确的前瞻性问题或
  未来建议，绝不放成既成缺陷。
- **未来建议（suggestion）**：材料未覆盖、但可合理提出的后续研究。用「可进一步」
  「有待未来」等前瞻语气，与「本研究已受限」严格区分。

**防御性表达审计**：出现「可能/或许/也许/似乎/不确定/尚不清楚/有待证实/初步/may/
might/unclear/preliminary」等词时，逐条问两件事：
1. 这句的限定是否有材料依据（对应 `negative_result`/`design_boundary`/`real_limitation`）？
2. 有依据 → 保留并挂证据（`hedge=supported`）；无依据 → 删除削弱词或改写为事实句
   （`hedge=unsupported`），必要时转为 `question`/`suggestion`。
脚本 `audit` 用词表 + 类别匹配给出候选，最终判定由模型按证据完成。

## 6. 一致性口径

- 字数：`count_words` 口径 = 中文字符数 + 英文/数字词元数；对照 `spec.word_range`。
- 图/表编号连续无缺号；缺图注标 `[缺失]`。
- 摘要（若要求）与结果、正文与图注、方法与步骤之间不得有未说明冲突。
- 修改留痕：每次改动写 `change_log`（ts/step/note）。

## 7. 状态诚实

- `complete`：正文已产出、evidence_map 非空且 schema 完整、无 orphan claim、无
  unsupported/unmapped hedge、无 lost boundary、无无源数字句、字数在范围内。
- `partial`：产出不完整或有待核项。
- `insufficient_evidence`：无材料可据。
- `input_error`：case 文件坏 JSON/坏编码/顶层非对象。
- `failed`：脚本或关键步骤失败且无法降级。
不虚标 `complete`。

## 8. 最小示例（示意，非正式案例）

假设材料记录一句「共纳入 40 例患者，中位随访 12 个月，主要结局事件发生率 18%」，提纲写
「会不会还有未测量的混杂因素？」。三分类落笔：

| 主张 | 分类 | 正文处理 |
|-|-|-|
| 40 例、12 个月、18% | `finding` / `reported_finding` | 肯定表述：本组共纳入 40 例患者，中位随访 12 个月，主要结局事件发生率 18%。 |
| 提纲「会不会还有未测量的混杂因素」 | `question` | 不写成既成缺陷；转为前瞻：未测量的混杂因素可作为未来敏感性分析的方向（`future_suggestion`）。 |
| 样本为 40 例 | `boundary` / `design_boundary` | 写明适用条件：该结果适用于这一纳入人群，外推需谨慎。 |

对应 evidence_map 两条：

```json
[
  {
    "claim_id": "F-01",
    "category": "finding",
    "claim_type": "reported_finding",
    "claim_text": "本组共纳入 40 例患者，中位随访 12 个月，主要结局事件发生率 18%。",
    "source_locator": "materials/record.md#p2",
    "source_quote": "共纳入 40 例患者，中位随访 12 个月，主要结局事件发生率 18%。",
    "source_status": "explicit",
    "evidence_strength": "reported",
    "hedge": "none",
    "hedge_terms": [],
    "notes": ""
  },
  {
    "claim_id": "S-01",
    "category": "suggestion",
    "claim_type": "future_suggestion",
    "claim_text": "未测量的混杂因素可作为未来敏感性分析的方向。",
    "source_locator": "case.json#outline",
    "source_quote": "会不会还有未测量的混杂因素？",
    "source_status": "implicit",
    "evidence_strength": "hypothesized",
    "hedge": "supported",
    "hedge_terms": ["可能"],
    "notes": "提纲待核实项，转未来建议，不作为本研究缺陷。"
  }
]
```

若正文写「本结论可能受未测量混杂影响」而无材料依据，`audit` 应判 `unsupported_candidate`：
该削弱词需删除，或改写为上述 `future_suggestion` 句式。
