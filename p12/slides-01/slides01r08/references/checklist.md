# slides-01 自检清单（逐条勾选，按评分维度对齐）

先跑 `python3 -B scripts/selftest.py`（退出码 0 才算过），再人工逐条核对下表。
每节标注对应评分维度：效果=实际效果40，增益=使用增益25，创新=创新增益15，
可靠=可靠体验10，生态=生态贡献10。

## A. 触发与调用（生态）
- [ ] SKILL.md 顶部 frontmatter 含 name / description / version，description 写清触发场景。
- [ ] `python3 -B scripts/main.py --help` 退出码 0；`inspect` 能打印 case_id + 契约键名。
- [ ] 脚本路径用相对路径 `scripts/xxx.py`，从任意 cwd 可运行；只用标准库。

## B. 输入契约（可靠）
- [ ] 先读 `/input/case.json` 的 `case_id` 与 `output_contract`，不假设字段名。
- [ ] 实际 PDF 用 `pdf-text-tool`/`pdftotext` 抽取真实文本；读不出写缺口，不按标签补造。
- [ ] 单文件 >2MB 跳过并记 `degradations`；坏 JSON/坏编码不崩溃（scaffold 兜底）。

## C. 前 3 分钟落盘（增益：时间纪律）
- [ ] 开跑即 `scaffold`，立刻得到合法 result.json 骨架（契约字段全占位 + 信封字段）。
- [ ] 之后每 40 秒至少重写一次 result.json；连续思考 ≤2 分钟；剩 5 分钟必须已落盘。

## D. 主线与页结构（效果：任务完成度）
- [ ] 页序按 问题→方法→结果→讨论/局限→结论，非按段落顺序搬运。
- [ ] 每页一个主张：有 `claim`/`role`/`evidence`；`role` 在允许集合内。
- [ ] 信息密度受控：标题 ≤12 字、要点 ≤5 条、每页 ≤1 个主图/表。

## E. 证据溯源（效果：结果正确性 + 创新）
- [ ] 每条结论 ≥1 条 evidence；每条有 `source_id` + `locator` + **非空逐字** `quote`。
- [ ] quote 逐字命中材料原文（数字、单位、方法名、结论表述一致），无改写。
- [ ] claim 中数字+单位逐字出现在 quote，或显式 `numeric_inference=true`。
- [ ] `kind` 区分 figure/table/data（实验证据）与 schematic（示意图），不张冠李戴。
- [ ] 冲突两处都记并标 `source_conflict`；缺失写 `uncertainty`/`pending_human`。

## F. 讲解备注（效果：完整性 + 创新）
- [ ] `speaker_notes` 写过渡、强调点、被问时的补充证据，不复读页面文字。

## G. 模板与导出（效果：结果完整性 + 可靠体验）
- [ ] 提供模板时 pptx **真继承** master/layout/theme，非「新建空白 + 贴文本框」。
- [ ] 提供模板时用 `build-pptx --template`；无模板用最小合法空白 deck 并写 exceptions。
- [ ] 导出 PDF 页数 == pptx 页数（`pdf-pages --pdf` 核对）。
- [ ] pptx 可打开可编辑；字体缺失用 `font-discovery` 查缺并记 `degradations`。

## H. result.json 与降级（可靠：异常处理）
- [ ] 回填全部 `output_contract` 键，且含 `case_id`/`status`/`sources`/`uncertainty`/
      `pending_human`/`change_log`/`runtime`。
- [ ] `status` 诚实：不足→`insufficient_evidence`；失败→`input_error`；部分→`partial`。
- [ ] 缺数据/缺软件如实写 `degradations`/`exceptions`，绝不编造软件状态或科学数据。
- [ ] 模板继承失败、页数超限、公式为图片、PDF 加密均有明确处置（记入 result）。

## I. 结果可核验性与增益证据（效果：可核验 + 增益：可验证 + 生态）
- [ ] 提供源文件 pptx + 导出 pdf + evidence_map + report.md（方法/版本/限制/复跑步骤）。
- [ ] 同输入重复运行结果一致（确定性布局，无随机种子漂移）。
- [ ] 复跑步骤完整：`scaffold → 写 draft → build-pptx → 导出 PDF → finalize`。
- [ ] 与不加载 Skill 的基础 Agent 相比，页级正确性/主线清晰度/版面合规可核验地更优
      （以同输入、同模板、同页数上限的对照为准，文字自述不能替代运行证据）。
