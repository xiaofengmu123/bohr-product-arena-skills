# slides-01 交付自检清单（逐条勾选）

运行 `python3 -B scripts/main.py self-test`（退出码 0 才算过），再人工逐条核对下表。
`self-test` 使用**合成演示输入**，不冒充正式案例结果。

## A. 触发与调用
- [ ] SKILL.md 顶部 frontmatter 含 `name` / `description` / `version`，description 写清触发场景。
- [ ] `python3 -B scripts/main.py --help` 退出码 0；`init` 能打印 case_id + 契约键名。

## B. 输入契约（先发现，再假设）
- [ ] 先读 `/input/case.json` 的 `case_id` 与 `output_contract`，不假设字段名。
- [ ] 材料清单由 `ingest` 扫描；PDF 用平台 `pdf-text-tool`/`pdftotext` 抽**真实文本**，
      读不出写缺口，不凭标签补造。
- [ ] 单文件 >2MB 跳过并记 `degradations`；坏 JSON/坏编码不崩溃。

## C. 前 3 分钟落盘（时间纪律）
- [ ] 开跑即 `python3 -B scripts/main.py init ...`，立即得到合法 result.json 骨架（契约字段全占位）。
- [ ] 之后每 40 秒至少重写一次 result.json；连续思考 ≤2 分钟；剩 5 分钟必须已落盘。
- [ ] 总预算 900 秒 / 64 次模型请求 / 16384 tokens·响应，先交粗稿再改进。

## D. 主线与页结构（对应实际效果）
- [ ] `deck.json.spine` 先写问题→方法→结果→讨论→结论的叙事骨架，再展开 `slides`。
- [ ] 每页一个主张；页序跟随主线，非按段落顺序搬运。
- [ ] 每页有 `claim`/`role`/`evidence`；`role` 在允许集合内。
- [ ] 信息密度受控：标题 ≤40 字、要点 ≤5 条、每页 ≤1 个主图/表。

## E. 证据溯源（逐条硬性）
- [ ] 每条结论有 `source_id` + `locator` + **逐字** `quote`。
- [ ] quote 逐字命中材料原文（数字、单位、方法名、结论表述一致），无改写。
- [ ] claim 数字+单位逐字出现在 quote，或显式 `numeric_inference=true`。
- [ ] `kind` 区分 figure/table/data/equation（实验证据）与 schematic（示意图），不张冠李戴。
- [ ] 冲突信息两处都记并标 `source_conflict`/`conflict_note`；缺失写 `uncertainty`/`pending_human`。

## F. 讲解备注（与页面内容分离）
- [ ] `speaker_notes` 写过渡、强调点、被问时的补充证据，不复读页面文字。

## G. 模板与导出（可靠体验）
- [ ] 有模板时 `render` 自动检测 `/input/*.pptx` 并**真继承** master/layout/theme，
      只替换 slide/notes 零件，不新建空白贴文本框。
- [ ] 无模板时用内置最小 16:9 deck，并在 `degradations` 说明。
- [ ] 用平台 `office-renderer` 导出 PDF；`verify` 核对 PDF 页数 == pptx 页数。
- [ ] pptx 可打开可编辑；换机/PDF 无字体崩坏（字体继承模板主题；必要时用 `font-discovery`）。

## H. result.json 与降级
- [ ] 回填全部 `output_contract` 键 + `case_id` + 信封字段（status/sources/uncertainty/
      pending_human/change_log/runtime/evidence_map/artifacts）。
- [ ] `status` 诚实：不足→`insufficient_evidence`；坏输入→`input_error`；有局限→`partial`。
- [ ] 缺数据/缺软件如实写 `degradations`/`exceptions`/`errors`，绝不编造。

## I. 结果可核验性
- [ ] 提供 pptx + 导出 pdf + evidence_map + report.md（方法/版本/限制/复跑步骤）。
- [ ] 同输入重复运行结果一致：确定性布局、固定 schema 版本、无随机种子漂移。
- [ ] 页面上的数字/单位/图表编号可与证据 locator + quote 一一回溯。
