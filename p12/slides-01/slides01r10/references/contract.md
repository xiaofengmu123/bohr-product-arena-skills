# slides-01 契约与中间表示规范

本 Skill 的核心设计是**单一声明式中间表示 deck.json**：内容、证据、版面约束全部
落在这一份可校验的 IR 里，渲染只读它，不读零散状态。完整自检见 `checklist.md`。

## 1. 状态枚举（result.json.status）

| 值 | 含义 | 触发条件 |
|-|-|-|
| `ok` | 全链通过 | 契约齐备、deck 校验无 error、pptx 合法、PDF 页数 == pptx 页数 |
| `partial` | 已交付但有已知局限 | 有 warning / numeric_inference / PDF 未核验 / pptx 校验不过 |
| `insufficient_evidence` | 证据不足 | 无材料、无 slides、或 slide 缺 evidence/claim/role |
| `input_error` | 输入不可用 | case.json 缺失或坏 JSON（仍写 result.json，case_id=unknown-case） |

诚实优先：宁 `partial`/`insufficient_evidence`，不编造数据、软件状态或页数。

## 2. deck.json（schema=`slides01.deck.v1`）

```json
{
  "schema": "slides01.deck.v1",
  "meta": {"case_id": "...", "audience": "...", "duration_min": 0,
           "page_budget": 0, "template": ""},
  "spine": [{"seq": 1, "role": "problem", "claim": "一句话主张",
             "slide_indices": [2, 3]}],
  "slides": [
    {"index": 3, "role": "result", "title": "标题", "claim": "一句话主张",
     "points": ["要点1", "要点2"], "figure_refs": ["Fig. 3"],
     "numeric_inference": false, "speaker_notes": "过渡/强调/补充，不复读正文",
     "evidence": [{"id": "e7", "source_id": "materials/paper.pdf",
       "locator": "p7 §3.2 Fig.3", "quote": "逐字原文（含数字与单位）",
       "kind": "figure", "fidelity": "verbatim",
       "uncertain": false, "source_conflict": false, "conflict_note": ""}]}
  ],
  "evidence_flat": [],
  "uncertainty": [],
  "pending_human": []
}
```

- `spine` 是**叙事骨架**（问题→方法→结果→讨论→结论），先定主线；`slides` 是页级展开。
  每页只挂一个主张，页序跟随主线而非段落顺序。
- `evidence_flat` 可选：`slides[].evidence` 可写完整对象，也可只写 `evidence_flat` 里的 `id`
  字符串引用（去重、便于复用同一证据）。

## 3. 证据字段与 taxonomy

| 字段 | 必需 | 说明 |
|-|-|-|
| `source_id` | 是 | 材料相对路径（如 `materials/paper.pdf`），不假设固定文件名 |
| `locator` | 是 | 图/表/公式/章节/页码定位（如 `p7 §3.2 Fig.3`） |
| `quote` | 是 | **逐字**原文，含数字与单位，未改写 |
| `kind` | 是 | `figure|table|data|equation|schematic|text|unknown` |
| `fidelity` | 是 | `verbatim|paraphrase|numeric_inference|inference` |
| `uncertain` | 否 | 是否不确定 |
| `source_conflict` / `conflict_note` | 否 | 冲突信息两处都记并注明双方 |

`kind` 中 `figure/table/data/equation` 是**实验证据**；`schematic` 是示意图，**不能冒充数据**。
`result` 页至少一条 `figure/table/data/equation` 证据，否则打 warning。

## 4. 数字/单位逐字命中（硬规则）

- `validate` 阶段抽取 claim 中的「数字 + 紧随单位」片段，逐字比对 quote（空白折叠后）。
- 数字未命中 quote → 强制 `numeric_inference=true`，否则记为 error。
- 命中数字但单位未确认 → 标 warning，绝不静默改写单位。
- 跳过无单位、无小数、单数位的裸数字（如 `Fig. 3`、`T1` 中的编号），避免误判。

## 5. result.json（/app/output/）

必须同时含：
1. `case_id` + **`output_contract` 的全部字段**（字段名以运行时 case.json 为准，原样回填、
   不改名、不删未知键；缺值给 `null`/`[]`）。缺 `output_contract` 时回退七字段：
   `case_id,status,editable_source,export_artifact,content_map,compliance_checks,exceptions`。
2. 信封字段：`status`、`sources`、`uncertainty`、`pending_human`、`change_log`、`runtime`、
   `errors`、`degradations`、`evidence_map`、`artifacts`。若信封字段名与契约键冲突，
   契约键占顶层，信封值进 `_envelope`。

产物：`presentation.pptx`（可编辑源）、`presentation.pdf`（渲染预览，页数须一致）、`report.md`。

## 6. 版面预检（渲染前）

`render` 前跑 `deck.preflight`：估算每页标题宽度与正文行数，超阈值给**可执行建议**
（缩短标题/拆句/分页）。容量假设（16:9、正文 18pt、每行约 58 拉丁字符宽，CJK 按 2 计）
显式写入 `layout_preflight.json`，标注 `estimate:true`，不作精确承诺。

## 7. 模板继承

有模板（`/input` 下任意 `.pptx`）时：**保留模板 master/layout/theme/media，只替换
slide/notes 零件**，内容写入占位符 shape（按 `type`/`idx` 绑定版式），字体/配色/项目符号
继承模板主题。无模板时用内置最小 16:9 deck，并写 `degradations`。
