# result.json 输出契约

`/app/output/result.json` 是每个案例的唯一结构化交付。以下字段由
`scripts/main.py --phase init` 保证落盘（空值/null 也先写好，后续只填充），
`--phase evidence/validate/finalize` 做增量补充。若 `case.json` 自带
`output_contract`，则以题目契约键为准并补齐下述规范字段；未知键一律保留。

## 顶层字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `case_id` | string | 是 | 案例标识；从 case.json 的 `case_id/id/armiId` 或 task.md 的 challenge_id 提取，取不到为 `unknown_case` |
| `status` | string | 是 | `ok \| partial \| insufficient_evidence \| input_error \| failed`，按真实完整性定级 |
| `presentation` | object | 是 | 可编辑演示产物（见下） |
| `evidence_map` | object | 是 | 页级证据映射，schema `evidence-map/v2.1`（见下） |
| `render_record` | object | 是 | 渲染与版本记录（见下） |
| `sources` | list | 是 | 输入来源清单：`{rel, path, kind, size_bytes}` |
| `uncertainty` | list | 是 | 不确定项：`{code, page?, detail}` |
| `pending_human` | list | 是 | 待人工核验项：`{code, detail}` |
| `errors` | list | 否 | 运行错误：`{code, detail}` |
| `degradations` | list | 否 | 降级记录：`{code, detail}` |
| `runtime` | object | 是 | `{started_at, finished_at, phase_order}` 运行证据 |
| `change_log` | list | 是 | 变更记录：`{at, phase, detail, status?}`，幂等去重 |

`status` 定级规则（诚实优先）：无来源 → `insufficient_evidence`；有来源且
pptx/evidence_map/page_plan 齐全 → `ok`；三者有其一 → `partial`；来源缺失且
无产物 → `failed`；case.json 解析失败且无产物 → `input_error`。

## presentation

| 字段 | 类型 | 说明 |
|---|---|---|
| `pptx_path` | string\|null | 可编辑演示文件绝对路径 |
| `pdf_path` | string\|null | 真实导出的 PDF 预览 |
| `png_paths` | list | 逐页 PNG 预览路径 |
| `slide_count` | int\|null | 实际页数（validate 阶段从 pptx 结构读出） |
| `page_plan` | list | 页计划，每项 `{index, title, claim, layout, notes, claim_ids, refs}` |

`page_plan[].refs` 为轻量引用：`{locator, quote}`；完整证据在 `evidence_map`。

## evidence_map（schema v2.1）

```json
{
  "schema": "evidence-map/v2.1",
  "pages": [
    {
      "page_index": 0,
      "page_title": "研究问题",
      "claims": [
        {
          "claim_id": "c1",
          "claim": "……",
          "type": "motivation|problem|method|result|limitation|design",
          "status": "verified|partial|pending_human|source_conflict|not_reported",
          "slide_refs": [0],
          "evidence": [
            {
              "locator": {"source": "paper.pdf", "page": 3,
                          "line_start": 12, "line_end": 15, "section": "Results"},
              "quote": "……",
              "verbatim": true,
              "confidence": 1.0,
              "matcher": "exact|casefold|fuzzy|missing",
              "score": 1.0
            }
          ]
        }
      ]
    }
  ]
}
```

### 设计要点（本包突破方向：证据溯源强化）

1. **claim 级 + evidence 级两层粒度**：结论（claim）先声明 `type` 与
   `status`，再挂多条 evidence，每条 evidence 都有独立 locator。
2. **claim ↔ slide 双向溯源**：claim 有 `slide_refs`，page 的 `page_index`
   对应 claim 所在页；`presentation.page_plan[].claim_ids` 反向引用 claim。
3. **逐字 quote 只取原文**：`verbatim=true` 表示 quote 可在源文本中定位；
   `matcher` 说明定位方式——`exact`（折叠空白后逐字）、`casefold`（仅大小写
   差异）、`fuzzy`（difflib ≥ 0.75）、`missing`（未定位）。
4. **`score` / `confidence` 可解释**：exact=1.0，casefold=0.98，fuzzy=相似度，
   missing=0.0；不是自述分数，而是匹配算法输出。
5. **未定位即 `pending_human`**：quote 留空或 matcher=missing 时，结论 status
   不得为 `verified`；多来源数值冲突标 `source_conflict` 并保留两个来源。

## render_record

| 字段 | 类型 | 说明 |
|---|---|---|
| `source_files` | list | `{rel, path, sha256}` 源文件哈希（可复核） |
| `template_file` | string\|null | 实际套用的模板路径 |
| `layouts_used` | list | 实际使用的版式及替代关系 |
| `fonts` | list | 使用字体与回退记录 |
| `exports` | list | `{type, path}` 导出件 |
| `integrity` | object | `{pptx, pdf, pngs}` 结构/魔数检查结果 |
| `media` | list | 媒体资源（图表）记录 |
| `checks` | list | 校验项：`{code, detail, valid?, slide_count?, slide_layout_map?}` |

`integrity.pptx` 含：`valid`、`slide_count`、`masters`、`layouts`、
`slide_layout_map`（页号→版式名）、`layout_master_map`（版式→母版）、
`placeholders`、`overflow_hints`（溢出启发式）、`content_texts`（页文本）。
这些字段证明「母版/版式/占位符继承关系真实发生」且可被他人复核。

## 幂等与部分结果

- 重复运行：`change_log` 去重、`sources` 去重、未知键保留、已填字段不覆盖。
- 任何阶段失败：`main.py` 捕获异常，尽力把当前结果写回 result.json 并退出码 1，
  不留下不完整产物（init 阶段已落骨架）。
- 出口码：0=成功（含诚实降级）；1=已尽力落盘但出现异常；2=参数错误。
