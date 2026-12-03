# slides-01 契约与数据模型

本文是 SKILL.md 的规范性补充。所有 JSON 均为 UTF-8（无 BOM 优先，兼容 utf-8-sig）。

## 1. 输入

- `/input/case.json`：`case_id`（或 `caseId`/`id`/`armiId`）与 `output_contract`。契约键名以实际文件为准，运行前不假设。
- `/input/task.md`：任务说明、听众/时长/页数上限、模板要求。
- `/input/` 其余材料：论文 PDF、汇报稿、模板 pptx、图。用 `inspect` 盘点，不假设固定文件名。
- PDF 用平台 `pdf-text-tool`/`pdftotext` 抽真实文本；无预提取答案层时不得凭标签补造。
- 单文件 >2MB 跳过并记 `degradations`。

## 2. 输出（写 `/app/output/`）

| 文件 | 要求 |
|-|-|
| `result.json` | 必需，缺失即 0 分 |
| `presentation.pptx` | 可编辑源文件 |
| `presentation.pdf` | 平台 office-renderer 导出的权威渲染预览，页数 == pptx 页数 |
| `presentation_preview.pdf` | 降级文本预览（office-renderer 不可用时），页数 == 幻灯片数 |
| `report.md` | 方法、产物、不确定性、复跑步骤 |

### result.json 顶层字段

- 信封字段（恒有）：`case_id`、`status`、`editable_source`、`export_artifact`、
  `preview_artifact`、`content_map`、`evidence_map`、`sources`、`uncertainty`、
  `pending_human`、`limitations`、`errors`、`degradations`、`change_log`、
  `runtime`、`contract`。
- 契约字段：把 `output_contract` 的每个键**原样回填**到顶层，缺值给 `null`，不改名、不删未知键。
- `status ∈ {ok, partial, insufficient_evidence, input_error}`，由 `finalize` 依据证据台账推导，禁止手写 `ok` 掩盖缺口。

## 3. 页级结构（draft.json 的 slides[]）

```json
{
  "index": 3,
  "role": "result",
  "title": "结果：准确率提升",
  "claim": "准确率较基线提升 3.2%。",
  "bullet_points": ["3.2% 提升", "条件：..."],
  "figure_refs": [{"label": "Fig. 3", "locator": "p7 §3.2"}],
  "numeric_inference": false,
  "speaker_notes": "过渡与补充，不复读页面文字",
  "evidence": [
    {"source_id": "materials/paper.pdf",
     "locator": "p7 §3.2 Fig.3",
     "quote": "accuracy improved by 3.2% over baseline",
     "kind": "data",
     "fidelity": "verbatim",
     "confidence": "high",
     "uncertain": false}
  ]
}
```

- `role ∈ {title, problem, method, result, discussion, conclusion, transition, limitations}`。
- `kind ∈ {figure, table, data, equation, schematic, text, method, quote}`；`schematic` 不得冒充实验数据。
- `fidelity ∈ {verbatim, paraphrase, numeric_inference, inference}`。
- 主线/讨论/局限页必须 ≥1 条 `evidence`；每条 evidence 必有非空 `source_id`、`locator`、`quote`。
- claim 中数字+单位必须逐字命中 quote；否则 `numeric_inference=true` 或 `fidelity=numeric_inference`。

## 4. 不确定性台账（本变体侧重点）

顶层三个列表显式记录“已知不知道”，`finalize` 据此推导 status，绝不静默补造：

- `uncertainty[]`：`{id, where, issue, severity: blocking|nonblocking, handling}`。`blocking` 会把 status 降到 `partial` 或更低。
- `pending_human[]`：需要人工确认的事实（如原文缺失、图注不可读、单位冲突）。
- `limitations[]`：方法/材料层面的限制（缺图、缺软件、字体缺失、页数超限等）。

冲突信息不隐藏：同一指标两处来源不一致时两处都记，并标 `source_conflict`。

## 5. 状态推导规则（compute_status）

1. 有 `errors`（坏 JSON 等）→ `input_error`。
2. 无 slides → `insufficient_evidence`。
3. 主线（problem/method/result/conclusion）不足 3 页、有证据页 <2、或缺 result 页 → `insufficient_evidence`。
4. 有 blocking 缺口、契约字段未填满、产物缺失/页数不一致、或主线证据置信度全 low → `partial`。
5. 其余 → `ok`。

`finalize` 支持 `status_override`（须给 `status_reason`），但会把 derived 与 override 一并记入 `change_log`，供复核。

## 6. 脚本契约

- 脚本自定位包根（`scripts/` 与 `core_impl.py` 同目录），任意 cwd 可运行。
- 纯标准库：`argparse/json/re/xml.etree/zipfile/pathlib`，无第三方依赖。
- 缺省路径：`--input /input`、`--output /app/output`、`--work /app/work`。
- 退出码：0 成功；1 业务性失败（已写 errors）；2 意外异常（尽力落盘 `result.json`）。
