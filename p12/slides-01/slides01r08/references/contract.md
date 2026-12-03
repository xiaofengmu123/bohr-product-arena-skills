# slides-01 输入 / 输出契约与证据规范

本文是 SKILL.md 第 2/3/5 节的完整规范。字段名以运行时 `/input/case.json` 内
`output_contract` 为准；本文中的名称只是缺省回退。

## 1. 输入契约

| 路径 | 内容 | 处理 |
|-|-|-|
| `/input/case.json` | `case_id` + `output_contract` | 必读；字段名动态发现，不假设 |
| `/input/task.md` | 听众/时长/页数上限/模板要求 | 必读；页数上限进 `meta.slide_limit` |
| `/input/materials/*` 或根目录 | 论文 PDF / 汇报稿 / 模板 pptx / 图 | `inspect` 发现后分类；不假设文件名 |

- PDF 用 `pdf-text-tool` 或 `pdftotext` 抽取**真实文本**，无预提取答案层。
- 文本读取 `utf-8-sig` 优先，坏编码 `errors="replace"`；单文件 >2MB 跳过并记 `degradations`。

## 2. 输出契约（/app/output/）

| 文件 | 必需 | 说明 |
|-|-|-|
| `result.json` | 是 | 缺它 = 0 分 |
| `presentation.pptx` | 是 | 可编辑源；继承模板 master/layout/theme |
| `presentation.pdf` | 是 | 渲染预览；页数 == pptx 页数 |
| `report.md` | 是 | 方法/版本/限制/复跑步骤 |

### 2.1 result.json 信封

```json
{
  "case_id": "…",
  "<output_contract 各键>": "…",
  "status": "ok|partial|insufficient_evidence|input_error",
  "sources": [{"path": "materials/paper.pdf", "kind": "pdf"}],
  "uncertainty": ["…"],
  "pending_human": ["…"],
  "change_log": [{"t": "…", "action": "scaffold|extract|build|finalize", "detail": "…"}],
  "runtime": {"started": "…", "finished": "…", "seconds": 0},
  "evidence_map": [ …见 §3… ],
  "errors": [], "degradations": [], "exceptions": []
}
```

- 契约键缺省回退七字段：`case_id, status, editable_source, export_artifact,
  content_map, compliance_checks, exceptions`。
- `finalize` 会把 `draft.slides` 映射进 `content_map`（键名按值自适应），并把
  页级证据写进 `evidence_map`。

### 2.2 status 语义

| status | 何时使用 |
|-|-|
| `ok` | 主产物齐全、证据链完整、无阻断缺口 |
| `partial` | 已有可交接产物，但部分页缺证据/缺渲染 |
| `insufficient_evidence` | 材料不足，无法形成主线；列缺口，不编造 |
| `input_error` | `/input` 缺失或 case.json 坏，仍写 result.json |

## 3. evidence_map 结构（硬性）

每条结论 ≥1 条 evidence；每条 evidence 必须含：

| 字段 | 说明 | 必填 |
|-|-|-|
| `source_id` | 材料相对路径，如 `materials/paper.pdf` | 是 |
| `locator` | 图/表/公式/章节/页码，如 `p7 §3.2 Fig.3` | 是 |
| `quote` | **逐字**原文（含数字与单位，未改写） | 是，非空 |
| `kind` | `figure\|table\|data\|schematic\|formula\|text\|quote\|appendix\|other` | 是 |
| `fidelity` | `verbatim\|paraphrase\|numeric_inference\|inference` | 是 |
| `uncertain` | 来源不确定时 `true` | 否 |
| `source_conflict` | 与另一证据冲突时 `true` | 否 |

`validate --draft` 的硬性检查（error 级）：

- slide 非空、`role` 在允许集合、`claim`/`title` 非空；
- 每条 evidence `source_id`/`locator`/`quote` 齐全；
- claim 中的数字+单位逐字命中某条 quote，否则必须 `numeric_inference=true`。

`kind` 的判定规则：凡论文中的**示意图/流程图/框图**标 `schematic`，禁止当实验数据
（`figure`/`table`/`data`）引用；只有承载测量/统计结果的对象才用后者。

## 4. draft.json 结构（work/draft.json）

```json
{
  "meta": {"title": "…", "audience": "…", "duration_min": 0, "slide_limit": null,
           "cx": 12192000, "cy": 6858000},
  "slides": [
    {
      "index": 1, "role": "problem", "claim": "一句话主张", "title": "≤12 字标题",
      "bullets": ["要点 ≤5 条"], "figure_refs": [{"label": "Fig.3", "note": "…"}],
      "figure": {"file": "materials/fig.png", "caption": "Fig.3 …", "kind": "figure"},
      "speaker_notes": "过渡/强调/补充，不复读正文", "numeric_inference": false,
      "evidence": [ …见 §3… ]
    }
  ]
}
```

- `role` 允许集：`title, problem, background, gap, method, result, discussion,
  limitation, conclusion, summary, appendix`。
- 页序必须可讲：问题 → 方法 → 结果 → 讨论/局限 → 结论；`validate` 会对倒序给出 warning。
- `title` ≤12 字、`bullets` ≤5 条、每页 ≤1 个主图/表；超限给 warning（不是 error）。
- `speaker_notes` 与页面文字逐字重复时给 warning；应写过渡/强调/被问时的补充证据。

## 5. 渲染与页数一致性

- 提供模板时 `build-pptx --template` 复制模板包，**沿用其 slideMaster/slideLayout/theme**，
  仅替换幻灯片列表；模板缺失/失败回退最小合法空白 deck 并记 `degradations`。
- 用 `office-renderer` 导出 PDF；`pdf-pages --pdf` 返回页数，须 == pptx 页数。
- 无 PPTX 渲染能力时用 `pdf-render-tool` 产出真实 PNG 预览，写 `exceptions`。

## 6. 确定性

- 布局坐标只由 `cx/cy`（或模板 slide size）与内容决定，无随机种子、无时间依赖的版面；
  同一输入两次运行产出字节一致的 pptx（core-properties 时间戳除外）。
- 复跑步骤：`scaffold → 写 draft → build-pptx → 导出 PDF → finalize`，见 report.md。
