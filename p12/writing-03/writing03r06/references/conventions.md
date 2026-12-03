# 契约与中间表示规范（Conventions）

本文定义本 Skill 的全部 JSON 契约与结构化中间产物。脚本侧由 `scripts/main.py` 与
`scripts/core_impl.py` 落地；凡与本文冲突之处，以 `challenge.json` 的 `output_contract`
与 `/input/case.json` 的实际字段为准。

## 1. 顶层 result.json（`/app/output/result.json`）

顶层键 = `case_id` + 题目 `output_contract` 全部字段 + 固定附加字段。

| 键 | 来源 | 语义 |
|-|-|-|
| `case_id` | case.json 的 `case_id`/`id`/`caseId`，缺省取输入目录名 | 固定案例编号 C01/C02/C03 |
| `result` | 契约字段 | 主结果：逐段改写稿 + 保真核对表 |
| `evidence` | 契约字段 | 来源、定位、依据或差异记录 |
| `status` | 契约字段 | `complete`/`partial`/`insufficient_evidence`/`input_error`/`failed` |
| `uncertainties` | 契约字段 | 未报告、冲突、权限和适用边界 |
| `sources` | 附加 | 材料与段落来源 |
| `uncertainty` | 附加 | `uncertainties` 的对象化摘要（`items`+`count`） |
| `pending_human` | 附加 | 需人工确认项 |
| `change_log` | 附加 | 每次改动 `ts`/`step`/`note` |
| `errors` / `degradations` | 附加 | 解析失败 / 降级记录 |
| `runtime` | 附加 | 运行时刻与请求计数 |

`result` 结构：

```json
{
  "targets": ["E01", "E02", "…", "E08"],
  "rewrites": {"E01": "可直接粘贴的替换正文", "E02": "…"},
  "fidelity_checklist": [{"target": "E01", "rows": [{"check": "…", "original_quote": "…", "new_quote": "…", "status": "preserved"}]}],
  "deliverable_files": ["rewrites.md", "fidelity_checklist.md", "passage_model.json", "plan.json"]
}
```

`evidence` 元素：

```json
{"target": "E01", "unit_id": "E01-a1", "kind": "research_state", "locator": "para 3", "quote": "逐字原文", "preserve": true}
```

规则：`status` 与实际完成度一致，不得虚标 `complete`；`complete` 当且仅当编号段齐、
每段 `rewrite` 非空、核对行齐备且 `check` 无 issue。

## 2. 结构化中间产物

本版核心设计：把"改写"拆成可复核的原子结构，评审能按行核对。

### 2.1 plan.json（改写计划，`/app/work/plan.json`）

```json
{
  "case_id": "C01",
  "language": "zh",
  "targets": [{"id": "E01", "status": "planned|rewritten|checked|blocked",
               "diagnosis": "识别到的 AI 式问题", "plan": "改写意图", "protected_points": ["…"]}],
  "global_rules": ["…"]
}
```

`global_rules` 固定包含：只改编号/高亮段、保留数值/单位/样本量/引文/术语/方向/范围、
不把计划/示例/解释写成已完成研究、不升级因果或外推、缺项显式标注。

### 2.2 passage_model.json（逐段结构化模型，`/app/work/passage_model.json`）

```json
{
  "case_id": "C01",
  "language": "zh",
  "source": "material 路径",
  "full_document_paragraphs": [{"index": 0, "text": "…"}],
  "targets": [
    {
      "id": "E01",
      "paragraph_range": [3, 5],
      "original_verbatim": "逐字原文（段落拼接）",
      "flagged_spans": ["黄色高亮原文片段"],
      "scope_note": "仅改本编号段及高亮表达所在句",
      "diagnosis": {"issues": [], "edit_intent": ""},
      "atomic_units": [
        {"id": "E01-a1", "kind": "research_state", "quote": "逐字原文", "locator": "para 3", "preserve": true, "note": ""}
      ],
      "rewrite": "替换后的完整段落正文",
      "fidelity_rows": [
        {"id": "E01-f1", "check": "研究状态与对象", "original_quote": "…", "original_locator": "para 3", "new_quote": "…", "status": "preserved"}
      ]
    }
  ],
  "conflicts": [], "gaps": [], "pending_human": []
}
```

硬约束：每条 `atomic_units` / `fidelity_rows` 必须含 `quote` + `locator`，`quote` 必须是
材料原文字串；取不到标 `[无法解析]`，不得凭文件名或领域标签补写。

## 3. 原子单元类别（对应评分 R1/R2）

| kind | 评分维度 | 保护内容 |
|-|-|-|
| `research_state` | R1 研究状态与对象 | 已做/未做、研究对象、阶段 |
| `data_baseline` | R1 数据及比较基准 | 数值、样本、对照、比较方向 |
| `term_definition` | R1 术语与定义 | 术语原文与定义范围 |
| `method_direction` | R1 方法步骤与方向 | 方法、步骤、先后顺序 |
| `citation` | R2 引文与归属 | 引文落点与作者归属，不搬家 |
| `premise_negation` | R2 共同前提与否定范围 | 前提、条件、否定词范围 |
| `obs_expl_plan` | R2 观测/解释/方案/示例区分 | 不把计划/示例写成结论 |
| `claim_strength` | R2 结论强度与适用边界 | 不升级因果、不外推 |
| `number_unit` | 跨类 | 数字/单位/样本量/显著性 |
| `locked_text` | 锁定文本 | 锁定段逐字符要求 |

## 4. 核对行状态

- `preserved`：原义保留，仅表达形式变化。
- `changed_intentionally`：有意调整，且 `note` 说明依据与无害性。
- `needs_review`：需要人工复核（缺证据/冲突/把握不足）。

凡 `needs_review` 必须同步写入 `uncertainties`/`pending_human`。

## 5. status 语义与降级

| status | 含义 |
|-|-|
| `complete` | 编号段齐、每段成稿可替换、核对行齐备、check 无 issue |
| `partial` | 已产出可替换稿但存在缺项/待复核 |
| `insufficient_evidence` | 无材料或无法定位编号段 |
| `input_error` | case.json 解析失败等输入问题 |
| `failed` | 脚本或流程异常 |

## 6. 交付文件

| 文件 | 说明 |
|-|-|
| `result.json` | 自包含主结果（机器可读） |
| `rewrites.md` | 逐段可替换改写稿（人可编辑） |
| `fidelity_checklist.md` | 保真核对表（人可逐行复核） |
| `passage_model.json` | 逐段结构化模型审计副本 |
| `plan.json` | 改写计划审计副本 |
