# slides-01 契约与结构规范

本文是 `SKILL.md` 的细则补充。运行时以 `/input/case.json` 的 `output_contract`
字段名为准，本文只定义本 Skill 自身产物的结构与状态语义。

## 1. 输入契约

- `/input/case.json`：`case_id` + `output_contract`。字段名运行时才可知，不得假设。
- `/input/task.md`：任务说明、听众/时长/页数上限、模板要求。
- `/input/` 其余材料：论文 PDF / 汇报稿 / 模板 pptx / 图。用 `inspect` 发现后分类，
  不假设固定文件名。
- 文本统一 `utf-8-sig` 读取，坏编码 `errors="replace"`；单文件 >2MB 跳过并记 `degradations`。
- PDF 必须用平台 `pdf-text-tool`/`pdftotext` 抽真实文本；不得凭领域标签补造内容。

## 2. 输出契约（写 /app/output/）

`result.json` 必须存在（缺它 = 0 分），结构如下：

```json
{
  "case_id": "运行时回填",
  "status": "ok | partial | insufficient_evidence | input_error",
  "<output_contract 各键>": "原样回填全部键，缺值给 null/[]，不改名不删键",
  "sources": ["相对输入目录的材料路径"],
  "uncertainty": ["无法判断之处"],
  "pending_human": ["需人工复核之处"],
  "change_log": [{"step": "...", "...": "..."}],
  "runtime": {"seconds": 0, "state": "finalized"},
  "errors": [], "degradations": [], "evidence_map": []
}
```

`status` 语义：

| 值 | 触发条件 |
|-|-|
| `ok` | 页序成立、每页均有 evidence、无阻断错误 |
| `partial` | 已有骨架但证据/页不完全（每阶段默认值） |
| `insufficient_evidence` | 材料缺失或读不出，无法建立页级主张 |
| `input_error` | case.json/task.md 缺失或坏，无法建立契约 |

## 3. draft.json 结构

```json
{
  "meta": {"title": "...", "audience": "...", "slide_limit": 12, "template": "materials/x.pptx"},
  "slides": [
    {
      "index": 1,
      "role": "problem|method|result|discussion|limitation|conclusion|cover|outline|backup|transition",
      "title": "≤14 字标题",
      "claim": "本页一句话主张",
      "bullets": ["要点 ≤5 条"],
      "figure_refs": ["Fig. 1", "Table 2"],
      "evidence": [{
        "source_id": "materials/paper.pdf",
        "locator": "p3 §2.2 Fig.1",
        "quote": "逐字原文（含数字与单位，未改写）",
        "kind": "figure|table|data|equation|schematic|text|quote",
        "fidelity": "verbatim|paraphrase|numeric_inference|inference",
        "uncertain": false
      }],
      "numeric_inference": false,
      "speaker_notes": ["过渡/强调/被问时的补充证据"]
    }
  ]
}
```

`role` 的页序建议：problem → method → result → discussion/limitation → conclusion；
cover/outline 可前置，backup/transition 按需插入。每页一个主张，不是按段落顺序搬运。

## 4. 证据溯源硬性项

- 每条结论 ≥1 条 evidence；每条 evidence 必有非空 `source_id` + `locator` + 逐字 `quote`。
- `claim` 中的数字+单位必须逐字出现在某条 `quote`，否则显式 `numeric_inference=true`。
- `kind=schematic` 是示意图，不得当实验数据（figure/table/data）引用。
- 冲突信息两处都记并标 `source_conflict`；缺失写 `uncertainty`/`pending_human`，绝不编造。

## 5. 时间预算与早落盘（本版侧重点）

总预算 900s / 64 请求 / 单响应 ≤16384 tokens。硬性规则：

| 阶段 | 内容 | 时间窗口 | 请求上限 |
|-|-|-|-|
| 0 骨架落盘 | 读 case/task → scaffold 写 result 骨架 + `checkpoint` | 0–150s | ≤6 |
| 1 主线抽取 | inspect 清点 → 写 draft.json 页级主张骨架 | 150–360s | ≤18 |
| 2 证据抽证 | 逐页补 locator+quote → `validate` | 360–600s | ≤20 |
| 3 成稿导出 | `build-pptx`（有模板必带 `--template`）+ PDF + 页数核对 | 600–810s | ≤14 |
| 4 收尾复核 | `finalize` + report.md + 自检 | 810–900s | ≤6 |

硬停止线：**150s 内必须已 scaffold 落盘**；每阶段结束写 `work/state.json` 台账；
每次填 draft 就重写一次 result.json（增量，不覆盖已填值）；810s 起只做收尾，
900s 必须已落盘最终 result.json。

## 6. 幂等与确定性

- `finalize` 是幂等合并：契约键只覆盖占位值（`null`/`[]`），不覆盖已填内容。
- 布局参数全部固定；同输入两次运行，pptx/result 内容一致（runtime 的 wall-clock 由平台记录）。
- 任何中途异常都保留最近一版合法 result.json，不留半成品。
