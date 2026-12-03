# 规则与约定（Rules & Conventions）

本文件是 SKILL.md 的细则补充：证据状态分级、防御性表达处置、输出 schema 与标记约定。
SKILL.md 是执行入口，本文件是判定依据。

## 1. 证据状态分级（claim status taxonomy）

把材料（研究记录、讨论提纲、逐案说明）中的**每一条论断**归入下列唯一状态。分级先于起草，
是"待核实问题不写成缺陷、有据发现不被冲淡"的机制保证。

| 状态 | 含义 | 正文处置 |
|-|-|-|
| `finding` | 研究记录中被观测/计算到的结果 | 可作为事实陈述；数值/单位/样本量必须逐字来自材料 |
| `inference` | 由结果支撑的解释，非直接测量 | 按证据强度措辞：有据推断用"提示/表明"，不得升级为"证实唯一机制" |
| `unverified_question` | 提纲提出、材料尚未证实的问题 | **不得写成研究缺陷或结论的否定**；写成待核实问题或作者待决项 |
| `future_recommendation` | 明确的下一步 | 写成未来工作，不写成对当前研究的自我批评 |
| `design_boundary` | 对象/人群/条件/纳入排除等设定 | 用正向范围陈述（"本研究聚焦于…"），不写成"本文不声称…" |
| `negative_result` | 被真实测量的空/阴性/无显著结果 | 如实报告，保留比较条件与指标，不病理化、不夸大 |
| `real_limitation` | 材料中明确报告的限制 | 保留其信息与对主张的影响，合并重复，不补写新缺陷 |
| `conflict` | 多来源不一致 | 并列各方＋来源，标 `[冲突待确认]`，需取舍时声明依据 |
| `missing` | 要求出现但材料中不存在 | 标 `[缺失]` 或 `[待确认]`，写入 uncertainty/pending_human，不硬填 |

**硬规则**：只有 `finding` / `negative_result` / `design_boundary` / `real_limitation`
（且带 locator + 逐字 quote）可作为"已发生的事实"进入正文；`unverified_question` 与
`future_recommendation` 一旦被写成缺陷，即为防御性表达错误。

## 2. 防御性表达处置（函数级判断，非禁词）

线索是"候选，非结论"。每个线索先判断**函数**，再决定保留、改写或删除。脚本
`scripts/main.py check` 输出候选清单供逐条判断。

### 2.1 六类线索

1. **道歉式（apology）**："遗憾的是""不幸的是""仅为""仅达到""尚不"。→ 事实本身已传达要点时删除道歉；结果确为不利时必须报告数据本身，不贴"差劲"标签。
2. **歉意开场（apologetic_opening）**：段首"虽然本文存在…不足"。→ 段落应以主张开头；必要限定的位置见 2.2。
3. **叠层对冲（stacked_hedge）**："可能或许""可能在一定程度上""大概也许"。→ 合并为一个校准过的表述；真实不确定需指出其来源。
4. **未声称之否认（claim_negation）**："本文不声称""并不意味着""不能排除"。→ 已有主张准确限定范围且无新增澄清作用时删除；真实概念区分与实质边界需保留。
5. **反射式对比（reflexive_contrast）**："与其说…不如说""不是…而是"。→ 只有对比本身承载论证时才保留。
6. **自我评级（self_grade）**："仍然有限""效果有限""存在严重不足"。→ 检查是否承载具体边界；只重复已有内容时删除，不替作者补缺陷、不改弱明确贡献。

### 2.2 必要限定保留五条件（Preserve Necessary Precision）

凡命中以下任一条件，限定**必须保留**（可改写更生硬，但不得删）：

1. 影响**论断有效性**；
2. 影响**证据解释**（关联≠因果等）；
3. 影响**应用范围**（对象、人群、条件、时段）；
4. 属于**研究设计**（纳入/排除、盲法、随机化、单中心、观察性）；
5. 影响**读者正确使用**结果。

保留时写一次、写清楚、放对位置（通常方法或讨论的相应小节）；同一阅读单元内同一边界已表达、
无新增作用时合并，不一词多段重复。

### 2.3 正向范围（positive scope）

优先把对象、条件、比较范围和确定程度**直接写进主张**，避免先留宽泛判断再靠免责声明收窄：

- 用"本研究聚焦于 2015—2023 年三地案例"替代"本文不声称案例具有代表性"。
- 用"干预组延迟由 100 ms 降至 60 ms，准确率为 89%（基线 90%）"替代"准确率较低，说明方法仍存在明显局限"。
- 摘要、图注等需独立阅读的部分保留各自必要限定，不因"别处已写"而删。

### 2.4 通用句式对照（方法示例，非任何固定案例的答案）

| 防御性写法（冗余设防） | 正向/校准写法 | 依据 |
|-|-|-|
| 遗憾的是，本研究仅为单中心、样本量仍然有限 | 本研究为单中心队列，纳入 n=120 | 设计边界写清即可，去掉自我评价 |
| 这可能或许、可能在一定程度上提示相关 | 该证据提示在观测条件下存在相关 | 合并叠层对冲，保留"提示"的真实不确定性 |
| 本文不声称结果具有普遍性 | 结果适用于本队列的随访窗口 | 正向范围替代对未提出主张的否认 |
| 我们不能排除其他混杂因素 | （仅当材料给出具体竞争解释时才写） | 无依据的"不能排除"是空防御，删 |
| 该效果仍有较大差距、不尽如人意 | 准确率为 89%（基线 90%） | 并列报告数据，不替读者下负面结论 |
| 待核实：是否受单中心影响 | 其跨中心可推广性需进一步验证 | 待核实问题写成未来工作，不写成缺陷 |

### 2.5 证据强度动词

- 直接观测/统计结果 → "观察到/测得/组间差异为"（finding）；
- 有据解释 → "提示/表明/支持"（inference），**不**用"证实唯一机制/证明因果"；
- 未来验证 → "需进一步验证/可在…中检验"，**不**写成"本研究存在缺陷"。

## 3. 标记约定

- **内部草稿** `/app/work/discussion.draft.md`：每个事实断言挂 `[S:claim_id]`，可选引用挂
  `[C:key]`；`claim_id`/`key` 必须能在 `/app/work/material_index.json` 的 `claims`/`citations`
  中查到，且每条含 `locator` + 逐字 `quote`。
- **最终正文** `/app/output/discussion.md`（文件名以 output_contract 为准）：由
  `scripts/main.py finalize` 去除 `[S:]`/`[C:]` 标记生成，**不含来源表、自评表**。引用按常规
  学术样式写在正文内（如 "Smith 等 [1] 报告…"）；来源核对与运行记录留在 material_index 与
  result.json，不进入正文。
- 未决项在内部草稿中用 `[待确认]` / `[缺失]` / `[冲突待确认]` / `[无法解析]` / `[待核]` 标记；
  收口前须把这些项写回 result.json 的 `uncertainty`/`pending_human`，并从最终正文移除或转化为
  正文内具体的未来工作/待核实表述。

## 4. 输出 schema

### 4.1 result.json（`/app/output/result.json`）

顶层 = `case_id` + output_contract 全部字段（原样回填，缺值 `null`/`[]`，不改名不删未知键）+
固定附加字段：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 为准；未定义时默认 `deliverable`、`fact_source_map`、
  `version_limits`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每条事实/引用的来源（claim_id + status + locator + quote + source）；
- `uncertainty`：无法确认、冲突、缺口、缺 trace 项；
- `pending_human`：需作者决定项（未决标记、文体未指定、悬空引用等）；
- `change_log`：每次改动的 ts/step/note（骨架→成稿全留痕）；
- `errors` / `degradations` / `runtime`：失败原因、降级记录、起止时间与请求预算。

### 4.2 material_index.json（`/app/work/material_index.json`）

```json
{
  "case_id": "...",
  "materials": [{"path": "...", "locator": "...", "size": 0, "status": "ok"}],
  "claims": [{"claim_id": "S1", "status": "finding", "locator": "...", "quote": "逐字原文", "source": "...", "note": ""}],
  "citations": [{"key": "C1", "authors": "...", "year": 0, "journal": "...", "doi": "unknown", "locator": "..."}],
  "conflicts": [], "gaps": [],
  "contract": {"style": "...", "word_unit": "cjk_chars|words", "word_min": 0, "word_max": 0}
}
```

quote 必须是材料原文字串；取不到就标 `[无法解析]`，不凭文件名或领域标签补写。

### 4.3 主产物

`/app/output/discussion.md`（或 output_contract 指定的文件名）：完整可编辑的讨论正文，保留
Markdown 层级与段落，无内部标记、无来源表、无自评表；文体与字数范围与逐案要求一致。
