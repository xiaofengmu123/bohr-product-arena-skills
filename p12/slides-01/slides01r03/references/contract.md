# slides-01 输入/输出契约与证据溯源规范

## 1. 运行时路径（固定，勿改）

- 原始输入：`/input/case.json` + `/input/task.md`，其余材料可能位于 `/input` 任意子目录。
- 工作区：`/app/work`（`draft.json` 等中间产物）。
- 最终产物：`/app/output/`，**必须**包含 `result.json`；没有 `result.json` 视为 0 分。
- Skill 被安装到 `/skills/weekly-skill`；脚本用相对路径 `scripts/main.py` 调用，可自定位包根，任意 cwd 均可运行。

## 2. 输入契约（先发现，再假设）

1. `case.json`：读 `case_id` 与 `output_contract`（字段名以运行时为准，不预设键名）。
2. 其余材料：用 `scripts/main.py inspect --input /input` 扫描并分类
   （pdf / pptx / docx / markdown / text / json / yaml / image / tabular / latex / other）。
3. 文本读取：`utf-8-sig` 优先，坏编码 `errors="replace"` 降级；单文件 >2MB 跳过并记 `degradations`。
4. PDF 用平台 `pdf-text-tool`/`pdftotext` 抽真实文本（无预提取答案层），
   不凭文件名/标签补造内容。

## 3. 输出契约（写 `/app/output/`）

- `result.json`：回填 `output_contract` **全部键**（缺值 `null`/`[]`，不改名、不删未知键）
  + `case_id`，再附信封字段 `status` / `sources` / `uncertainty` / `pending_human` /
  `change_log` / `errors` / `degradations` / `evidence_map` / `artifacts` / `runtime` / `revision`。
- 缺失 `output_contract` 时回退七字段：
  `case_id,status,editable_source,export_artifact,content_map,compliance_checks,exceptions`。
- 主产物：`presentation.pptx`（可编辑源）、`presentation.pdf`（预览，页数 == slide 数）、`report.md`。
- 常见契约键自动映射：`editable_source→presentation.pptx`、`export_artifact→presentation.pdf`、
  `content_map→页级计划`、`compliance_checks→逐项检查结果`、`exceptions→degradations`。
- `status` 取值：`ok | partial | insufficient_evidence | input_error`，诚实标注，不夸大。

## 4. 页级计划（draft.json）

```json
{"title":"汇报标题",
 "sources":["materials/paper.pdf"],
 "slides":[
   {"index":1,"role":"problem","title":"短标题","claim":"一句话主张",
    "bullets":["要点≤5条"],"figure_refs":["Fig.1"],
    "speaker_notes":"过渡/强调/被问补充，不复读正文",
    "numeric_inference":false,
    "evidence":[{"source_id":"materials/paper.pdf","locator":"p3 §3.2 Fig.3",
      "quote":"逐字原文（含数字单位）","kind":"figure","fidelity":"verbatim",
      "uncertain":false}]}],
 "uncertainty":[],"pending_human":[]}
```

`role` 允许集合：`intro,background,problem,method,result,discussion,limitation,conclusion,takeaway`。
`kind` 允许集合：`figure,table,data,formula,schematic,text,section,reference,equation`。
`fidelity` 允许集合：`verbatim,paraphrase,numeric_inference,inference`。

## 5. 证据溯源硬规则（每条结论 ≥1 条 evidence）

1. 每条 evidence 必有 `source_id` + `locator`（图/表/公式/章节/页码）+ **非空逐字 `quote`**。
2. `kind` 区分实验证据（figure/table/data）与示意图（schematic）；schematic 不得充当实验数据。
3. claim 中的数字+单位必须逐字命中某条 quote，否则 `numeric_inference=true`（禁止静默改写）。
4. 两处来源冲突：两处都记并标 `source_conflict`；缺失写 `uncertainty`/`pending_human`，绝不编造。

## 6. 确定性保证（本版侧重点）

- 同输入两次运行：`presentation.pptx`、`presentation.pdf`、`report.md` **字节一致**；
  `result.json` 仅 `runtime` 字段随耗时变化。
- 实现手段：固定 zip 时间戳 + `ZIP_STORED` + 排序写出 + 无随机源 + 固定布局坐标与字号。
- 自检：`python3 -B scripts/selftest.py` 会跑两次管道并比对产物哈希（30 项断言，全部通过退出码 0）。

## 7. 失败与降级

| 场景 | 处理 |
|---|---|
| `/input` 缺失 / 坏 JSON | 仍写 `result.json`，`status=input_error`、`case_id=unknown-case`、`errors` 记原因 |
| 材料不足 / 读不出 | `status=insufficient_evidence`，列 `uncertainty`/`pending_human`，不填充示例答案 |
| 无 pdf 渲染工具 | `render-pdf` 生成最小合法 PDF 预览并记 `degradations`（CJK 需 office-renderer 导出正式版） |
| 无模板 | 用最小合法自建 master/layout/theme 空白 deck，写 `exceptions` |
| 字体缺失 | 用平台 `font-discovery` 查缺并写 `degradations`，不伪造字体/软件状态/科学数据 |
