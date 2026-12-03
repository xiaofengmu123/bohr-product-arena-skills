# slides-01 交付自检清单（逐条勾选）

先跑 `python3 -B scripts/selftest.py`（退出码 0 才算过），再人工逐条核对。
每条对应评分维度，用 [效果/增益/创新/可靠/生态] 标注。

## A. 触发与调用 [可靠]
- [ ] SKILL.md 顶部 frontmatter 含 name / description / version，description 写清触发场景。
- [ ] `python3 -B scripts/main.py --help` 退出码 0；`inspect` 打印 case_id + 契约键名。
- [ ] 脚本路径全部用相对路径（scripts/xxx.py），自定位包根，任意 cwd 可运行。

## B. 输入契约 [可靠]
- [ ] 先读 `/input/case.json` 的 `case_id` 与 `output_contract`，不假设字段名。
- [ ] 实际 PDF 用 pdf-text-tool / pdftotext 抽真实文本；读不出写缺口，不凭标签补造。
- [ ] 单文件 >2MB 跳过记 `degradations`；坏 JSON / 坏编码不崩溃（退出码 0 落骨架）。

## C. 前 3 分钟落盘（时间纪律）[可靠]
- [ ] 开跑即 `scaffold --input /input --output /app/output`，立刻得到合法 partial 骨架。
- [ ] 之后每 40 秒至少重写一次 result.json；连续思考 ≤2 分钟；剩 5 分钟已落盘。
- [ ] 先交粗稿再改进，不一遍追求完美；总预算 900 秒 / 64 请求。

## D. 主线与页结构 [效果]
- [ ] 页序 问题→方法→结果→讨论/局限→结论，非按段落顺序搬运。
- [ ] 每页一个主张：`claim`/`role`/`evidence` 齐全，`role` 在允许集合内。
- [ ] 标题 ≤12 字、要点 ≤5 条、每页 ≤1 个主图/表；长段改写为可讲短语。

## E. 证据溯源（本版强化，逐条硬性）[效果/创新]
- [ ] 每条结论 `source_id` + `locator`（图/表/公式/章节/页码）+ 逐字非空 `quote`。
- [ ] quote 逐字命中材料原文（数字、单位、方法名、结论表述一致），无改写。
- [ ] claim 中数字+单位逐字出现在 quote，否则显式 `numeric_inference=true`（脚本会拦截）。
- [ ] `kind` 区分 figure/table/data（实验证据）与 schematic（示意图），不张冠李戴。
- [ ] 冲突两处都记并标 `source_conflict`；缺失写 `uncertainty`/`pending_human`。

## F. 讲解备注 [效果]
- [ ] `speaker_notes` 写过渡、强调点、被问时补充证据，不复读页面文字（脚本告警重复）。

## G. 模板与导出 [效果/可靠]
- [ ] 有模板时 `build-pptx --template`，新幻灯片**引用原 layout**，保留 master/layout/theme。
- [ ] 无模板时用最小合法空白 deck 并写 `exceptions`/`degradations`。
- [ ] 导出 PDF 页数 == pptx 页数（`pdf-pages --pdf …` 核对）。
- [ ] pptx 可打开可编辑；用 font-discovery 检查缺失字体并记 `degradations`。

## H. result.json 与降级 [效果/可靠]
- [ ] 回填全部 `output_contract` 键 + `case_id`/`status`/`sources`/`uncertainty`/
      `pending_human`/`change_log`/`runtime`。
- [ ] `status` 诚实：不足→`insufficient_evidence`；失败→`input_error`；部分→`partial`。
- [ ] 缺数据/缺软件如实写 `degradations`/`exceptions`，绝不编造软件状态或科学数据。

## I. 结果可核验与复用 [生态]
- [ ] 提供 pptx + pdf + evidence_map + numeric_facts + report.md（方法/版本/限制/复跑步骤）。
- [ ] 同输入重复运行结果一致（确定性布局，无随机种子漂移）。
- [ ] 说明适用范围、限制与维护信息；最小调用示例标注为示意，不冒充正式案例。
