# slides-01 契约与证据账本规范

本文件是 `SKILL.md` 的补充规范。字段名以运行时 `/input/case.json` 的
`output_contract` 为准；本文件给出本 Skill 固定使用的信封结构与枚举。

## 1. 输入契约（先发现，再假设）

- `/input/case.json`：`case_id` + `output_contract`（键名运行时才可知，缺省回退七字段）。
- `/input/task.md`：任务说明、听众/时长/页数上限、模板要求。
- `/input/` 其余材料：论文 PDF / 汇报稿 / 模板 pptx / 图。**不假设固定文件名**。
  用 `inspect` 扫描后分类；PDF 用平台 pdf-text-tool 或 pdftotext 抽真实文本
  （无预提取答案层），绝不依据标签补造内容。
- 读取容错：utf-8-sig 优先，坏编码 `errors="replace"`；单文件 >2MB 跳过并记 `degradations`。

## 2. 输出契约（写 /app/output/）

- `result.json`（必须，缺它 = 0 分）：`case_id` + `output_contract` 全部键 +
  信封字段（见下）。
- `presentation.pptx`（可编辑源）+ `presentation.pdf`（页数 == pptx 页数）+
  `report.md`（方法/版本/限制/复跑步骤）。

### 2.1 result.json 信封结构

```json
{
  "case_id": "…",
  "status": "ok|partial|insufficient_evidence|input_error",
  "output_contract_keys": ["…运行时键名…"],
  "editable_source": "/app/output/presentation.pptx",
  "export_artifact": "/app/output/presentation.pdf",
  "report": "/app/output/report.md",
  "content_map": [],
  "evidence_map": [],
  "numeric_facts": [],
  "sources": [{"source_id":"materials/paper.pdf","role":"paper","size":123,"sha256":"…"}],
  "uncertainty": [],
  "pending_human": [],
  "errors": [],
  "degradations": [],
  "change_log": [{"time":"…","step":"scaffold","detail":"…"}],
  "runtime": {"start_epoch": 0, "elapsed_seconds": 0,
              "wall_seconds_budget": 900, "model_requests_budget": 64}
}
```

### 2.2 content_map（页级计划）

每页一个主张，元素：

```json
{"index":1,"role":"result","title":"≤12字","claim":"一句话主张",
 "bullets":["…≤5条…"],"figure_refs":["Fig. 1"],
 "speaker_notes":"过渡/强调/补充，不复读正文",
 "evidence":[{"source_id":"…","locator":"…","quote":"…","kind":"…","fidelity":"…"}]}
```

`role` 枚举：`title|motivation|problem|method|result|discussion|limitation|conclusion|transition|references|appendix`。

### 2.3 evidence_map（证据账本，本版强化点：扁平化逐条核验）

每条结论 ≥1 条 evidence；每条 evidence 独立成记录，字段：

- `page_id`：所属页；`role`：页角色；`claim`：被支撑的主张；
- `source_id`：材料文件路径（相对 /input）；
- `locator`：章节/页码 + 图/表/公式编号，如 `p7 §3.2 Fig.3`；
- `quote`：**逐字原文**（含数字与单位，未改写，非空）；
- `kind`：`figure|table|data|equation|text|schematic|method|other`；
  `schematic` 显式标注示意图，不作实验证据；
- `fidelity`：`verbatim|paraphrase|numeric_inference|inference|unknown`；
- `numeric_inference`：claim 中数字+单位未逐字命中 quote 时为 true；
- `uncertain`：来源是否存疑；`check`：`verified|unverified`。

### 2.4 numeric_facts（数值事实）

模型写入 + 脚本自动抽取两部分：

```json
{"page_id":2,"value":"3.2","unit":"mg/mL","source_id":"…","locator":"…",
 "quote":"…逐字…","verified":true,"origin":"model|auto_extracted"}
```

脚本仅从 `kind∈{figure,table,data,equation}` 的 quote 中抽取「数字+单位」，
`origin=auto_extracted`；自动抽取结果需模型复核，不确定的在 `uncertainty` 记。

## 3. status 判定

- `ok`：契约键齐、校验无 error、pptx 与 pdf 均存在；
- `partial`：有骨架/部分内容，但缺产物或存在校验 error；
- `insufficient_evidence`：无 slides 或材料不足；
- `input_error`：case.json 缺失/坏 JSON。

## 4. 冲突与缺口

- 同一指标两处来源不一致：两处都记，并标 `source_conflict` 到 `uncertainty`。
- 读不出/无法判断：写 `uncertainty`/`pending_human`，绝不编造数据、DOI、软件状态。
- 缺数据/缺软件：写 `degradations`/`exceptions`，`status` 诚实降级。
