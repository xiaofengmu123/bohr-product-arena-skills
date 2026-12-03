# slides-01 自检清单（交付前逐条勾选）

先跑 `python3 -B scripts/selftest.py`（退出码 0），再逐条人工核对。

## A. 触发与调用
- [ ] SKILL.md 顶部 frontmatter 含 name / description / version，description 写清触发场景。
- [ ] `python3 -B scripts/main.py --help` 退出码 0；`inspect` 打印 case_id + 契约键名。
- [ ] 脚本只依赖标准库，路径用相对 `scripts/xxx.py`，从任意 cwd 可运行。

## B. 输入契约
- [ ] 先读 `/input/case.json` 的 `case_id` 与 `output_contract`，不假设字段名。
- [ ] 实际 PDF 用 `pdf-text-tool`/`pdftotext` 抽真实文本；读不出写缺口，不凭标签补造。
- [ ] 单文件 >2MB 跳过并记 `degradations`；坏 JSON/坏编码不崩溃、退出码 0。

## C. 时间预算与早落盘（硬性）
- [ ] 开跑即 `scaffold --input /input --output /app/output`，150s 内落盘合法 result 骨架。
- [ ] 每阶段结束写 `checkpoint --phase N --seconds S --requests R` 台账，并据此判断是否收尾。
- [ ] 每次填一部分 draft 就重写一次 result.json；连续思考 ≤2 分钟；剩 90s 必须已 finalize。

## D. 主线与页结构（实际效果）
- [ ] 页序问题 → 方法 → 结果 → 讨论/局限 → 结论，每页一个主张，非按段落搬运。
- [ ] 每页 `claim`/`role`/`evidence` 齐全；`role` 在允许集合内。
- [ ] 单页信息密度受控：标题 ≤14 字、要点 ≤5 条、每页 ≤1 个主图/表。

## E. 证据溯源（逐条硬性）
- [ ] 每条结论有 `source_id` + `locator` + **逐字** `quote`。
- [ ] quote 逐字命中材料原文（数字、单位、方法名、结论表述一致），无改写。
- [ ] claim 中数字+单位逐字出现在 quote，或显式 `numeric_inference=true`。
- [ ] `kind` 区分 figure/table/data 与 schematic，不张冠李戴。
- [ ] 冲突信息两处都记并标 `source_conflict`；缺失写 `uncertainty`/`pending_human`。

## F. 讲解备注
- [ ] `speaker_notes` 写过渡、强调点、被问时的补充证据，不复读页面文字。

## G. 模板与导出
- [ ] 有模板时用 `build-pptx --template`，真继承模板 master/layout/theme。
- [ ] 无模板时用最小合法空白 deck，并在 exceptions/degradations 说明。
- [ ] 导出 PDF 页数 == pptx 页数（`pdf-pages --pdf ...` 核对）。
- [ ] pptx 可打开可编辑；换机无字体崩坏（用 `font-discovery` 检查缺失字体）。

## H. result.json 与降级
- [ ] 回填全部 `output_contract` 键 + `case_id`/`status`/`sources`/`uncertainty`/`change_log`。
- [ ] `status` 诚实：不足 → `insufficient_evidence`；失败 → `input_error`；部分 → `partial`。
- [ ] 缺数据/缺软件如实写 `degradations`/`exceptions`，绝不编造软件状态或科学数据。

## I. 结果可核验性
- [ ] 提供源文件 pptx + 导出 pdf + evidence_map + report.md（方法/版本/限制/复跑步骤）。
- [ ] 同输入重复运行结果一致（确定性布局、无随机种子漂移）。
