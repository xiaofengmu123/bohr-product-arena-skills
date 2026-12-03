# 规范：契约、溯源与防御性表达（Conventions）

本文定义 `result.json` / `claim_map.json` 的字段、三类断言（研究事实 / 待核实问题 / 未来建议）
的边界、`locator + quote` 的书写规则，以及防御性表达候选的判定目录。脚本按此约定校验，
Agent 撰写时须遵守。

## 1. result.json（顶层契约）

顶层键 = `case_id` + **output_contract 全部字段** + 固定附加字段。

- `case_id`：取自 `/input/case.json`（`case_id` > `caseId` > `id`），缺省用文件名主干。
- output_contract 字段：以 case.json 的 `output_contract`（或 `outputContract` / `contract` /
  `result_schema` / `output_schema`）的键名为准，**原样回显**，未知键不删不改名，缺值给
  `null`/`[]`。未定义时默认三字段：
  - `deliverable`：主产物 `{"path": "discussion.md", "format": "markdown", "title", "word_count", "style"}`。
  - `fact_source_map`：事实-来源映射，指向 `/app/work/claim_map.json` 的摘要。
  - `version_limits`：版本与边界 `{"diff": [], "pending_human": [], "gaps": [], "anomalies": []}`。
- 固定附加字段：
  - `status`：`complete | partial | insufficient_evidence | input_error | failed`。
  - `sources`：每条事实/限定的来源 `[{claim_id, kind, locator, quote, strength, disposition}]`。
  - `uncertainty`：无法确认、冲突、缺失、需人工确认项 `[{what, status, evidence}]`。
  - `pending_human`：需作者决断的清单 `[{what, why}]`。
  - `change_log`：每次改动 `[{ts, step, status, note}]`。
  - `errors` / `degradations` / `runtime`：运行错误、降级记录、预算与时间。

## 2. 状态语义（status 要诚实）

| status | 含义 |
|-|-|
| `complete` | 讨论正文完成，无阻断错误，claim 溯源齐全，契约字段已回填 |
| `partial` | 已有骨架/初稿，但有未完成或未核项（骨架落盘阶段即为此态） |
| `insufficient_evidence` | 无材料或材料无法解析，无法产出可交付正文 |
| `input_error` | case.json 缺失/不可读/坏 JSON |
| `failed` | 运行异常，但 result.json 仍被写出 |

不得虚标 `complete`；缺项写 `partial` 并在 `uncertainty`/`pending_human` 说明。

## 3. 讨论正文的可编辑产物（discussion.md）

- 是**完整、可继续编辑的讨论正文**，不是提纲、写作建议或素材堆叠；按题面指定的文体与字数范围交付。
- **清洁正文**：正文内**不出现** `[S:]`/`[C:]` 内联溯源标记，不附来源表、证据表或自评表。
  来源核对与运行记录由执行器留档在 `result.json` 与 `/app/work/`，正文只交付讨论。
- 正文中需要复核但材料缺失的信息，不在正文里堆占位符；缺口记入 `result.json.uncertainty`。

## 4. claim_map.json（材料索引与三层分类）

```json
{
  "case_id": "...", "version": 1,
  "claims": [
    {
      "claim_id": "C01",
      "kind": "fact | unverified | future | limitation | defensive",
      "origin": "record | outline_supported | outline_question | outline_future | outline_note",
      "statement": "将写入正文的一句话表述",
      "locator": {"file": "records.md", "section": "结果2", "span": "L12-L15"},
      "quote": "材料原文字串（逐字）",
      "strength": "observed | supported | suggested | speculative",
      "disposition": "keep | keep_as_scope | rewrite_positive | move_to_future | mark_unverified | delete_defensive"
    }
  ],
  "conflicts": [{"claim_ids": ["C01","C02"], "note": "数值口径冲突"}],
  "gaps": ["缺少某某材料/图注/样本量"]
}
```

### 4.1 kind 语义（本题核心）

| kind | 含义 | 处置 |
|-|-|-|
| `fact` | 研究**已观察到**的事实，有材料支撑 | `keep`，正文直接陈述并带边界 |
| `unverified` | 提纲里的**待核实问题**（如“会不会还有别的因素”） | `mark_unverified`，不写成研究缺陷，记入 uncertainty |
| `future` | **未来建议/下一步工作** | `move_to_future`，不写成当前缺陷 |
| `limitation` | **真实限制**，只能来自设计边界、阴性结果或已报告缺陷 | `keep`，必须带 locator+quote |
| `defensive` | 防御性表达（多余免责/堆叠保留/笼统自评等） | `rewrite_positive` 或 `delete_defensive` |

**硬规则**：`unverified` / `future` 不得以“研究存在的缺陷”口吻进入正文；`limitation`
必须能回溯到材料（locator + 逐字 quote），不得凭领域常识补写缺陷。

### 4.2 locator（每条 fact/limitation 必填）

- `file`：材料相对路径；`section`/`span`：段落或行号区间，如 `L12-L15`；无法定位写 `null`。
- PDF/图片需真实解析（pdftotext/渲染/OCR），不依据文件名或领域标签补内容。

### 4.3 quote（每条 fact/limitation 必填，非空）

- 必须是材料中**原样存在**的字串（含数字、单位、符号），不是转述。
- 取不到原文时该 claim 不建立，改记 `gaps`，正文不写该事实；禁止补字。
- `unverified` 的 quote 放提纲原文问题句（用于 `check` 检测其是否以缺陷口吻泄漏进正文）。

## 5. 主张强度（strength，动词与证据匹配）

| strength | 适用 | 示例动词 |
|-|-|-|
| `observed` | 直接测量/观察到的结果 | 观察到、显示、测得 |
| `supported` | 有统计检验或设计支持的结论 | 表明、提示（有显著性） |
| `suggested` | 探索性/亚组/事后分析 | 初步表明、提示（探索性） |
| `speculative` | 机制解释/推测 | 可能、推测、尚需检验 |

**规则**：有依据的明确判断不自动加“可能/初步/仅供参考”；无依据时用匹配的强度动词并写明
不确定性来源，不堆叠模糊词。

## 6. 防御性表达候选目录（脚本 `scan` 只报候选，不自动删）

六类候选（详见 `scripts/core_impl.py` 的 `DEFENSIVE_RULES`）：
免责声明、叠加保留措辞、笼统自我评价、负向框架、无论证功能的“不是 X 而是 Y”、冗余转折强调。

**必要限定（保留，不得误删）**：具体对象/条件/时间/人群/样本范围；真实样本限制、未验证范围、
失败/阴性结果、方法约束；证据性限定（提示/相关/在本研究范围内）；真实概念区分与审稿质疑回应。

判定原则只有一条：**删去或改写后，读者对研究对象、证据、推理、适用范围或确定程度的理解是否会改变**。
会改变 → 保留（可改写为正向范围）；不会改变 → 删除或改写。

## 7. 确定性

- 脚本无随机数、无网络、无外部依赖；同一输入两次运行产物一致。
- 单文件解析上限 2MB，超限跳过并记 `degradations`。
- 文本按 `utf-8-sig → utf-8 → latin-1` 顺序容错解码；坏 JSON 捕获并降级，不崩溃。
