# slides-01 交付自检清单（逐条勾选，对应评分维度）

先跑 `python3 -B scripts/selftest.py`（退出码 0 = 30 项断言全过），再人工逐条核对下表。

## A. 触发与调用（可靠体验 · 调用与易用性 3 分）
- [ ] `SKILL.md` 顶部 frontmatter 含 `name` / `description` / `version`，description 写清触发场景。
- [ ] `python3 -B scripts/main.py --help` 退出码 0；`inspect` 打印 `case_id` + 契约键名 + 材料清单。

## B. 输入契约（可靠体验 · 异常处理 3 分）
- [ ] 先读 `/input/case.json` 的 `case_id` 与 `output_contract`，不假设字段名。
- [ ] 材料扫描不假设文件名；PDF 用 `pdf-text-tool`/`pdftotext` 抽真实文本。
- [ ] 坏 JSON / 坏编码不崩溃；单文件 >2MB 跳过并记 `degradations`。

## C. 前 3 分钟落盘（效率增益 · 端到端耗时）
- [ ] 开跑即 `scaffold`，立刻得到合法 `result.json` 骨架（全部契约键占位）。
- [ ] 之后每填一部分用 `checkpoint`/`finalize` 增量重写；每 40 秒至少写一次文件。
- [ ] 总预算 900 秒 / 64 次模型请求；连续思考 ≤2 分钟；剩 5 分钟必须已落盘。

## D. 主线与页结构（实际效果 · 任务完成度 15 分）
- [ ] 页序为 问题→方法→结果→讨论/局限→结论，每页一个主张，不按段落顺序搬家。
- [ ] 每页 `claim`/`role`/`evidence` 齐全；`role` 在允许集合内。
- [ ] 单页信息密度受控：标题 ≤24 字、要点 ≤5 条、每页 ≤1 个主图/表。

## E. 证据溯源（实际效果 · 结果正确性 15 分）
- [ ] 每条结论有 `source_id` + `locator` + **逐字** `quote`，数字、单位、方法名、结论表述与原文一致。
- [ ] claim 中的数字+单位逐字出现在 quote，或显式 `numeric_inference=true`。
- [ ] `kind` 区分 figure/table/data 与 schematic，示意图不当实验数据。
- [ ] 冲突信息两处都记并标 `source_conflict`；缺失写 `uncertainty`/`pending_human`，不编造。

## F. 讲解备注（实际效果 · 结果完整性 5 分）
- [ ] `speaker_notes` 写过渡、强调点、被问补充证据，不复读页面文字。

## G. 模板与导出（实际效果 · 结果可核验性 5 分）
- [ ] 有模板时 `build-pptx --template`，master/layout/theme 真继承，非空白贴文本框。
- [ ] `presentation.pdf` 页数 == `presentation.pptx` slide 数（`pdf-pages` 核对）。
- [ ] pptx 可打开可编辑；`validate-pptx` 通过；无字体崩坏（用 `font-discovery` 查缺）。

## H. result.json 契约与诚实状态（可靠体验 · 运行稳定性 4 分）
- [ ] 回填全部 `output_contract` 键，且含 `case_id`/`status`/`sources`/`uncertainty`/
      `pending_human`/`change_log`/`errors`/`degradations`/`evidence_map`/`artifacts`。
- [ ] `status` 诚实：不足→`insufficient_evidence`；失败→`input_error`；部分→`partial`。

## I. 创新与确定性（创新增益 · 方法与创新证据 15 分）
- [ ] 证据逐条校验、模板占位符复用、页级引用对齐等能力由脚本程序化实现，非口头声称。
- [ ] `selftest.py` 30 项断言全过：空输入、坏 JSON、最小全流程、确定性、证据校验、契约回填、模板继承。
- [ ] 同输入两次产物一致（pptx/pdf/report 字节一致；result.json 仅 runtime 变化）。

## J. 生态与可复用（生态贡献 · 资源可复用性 4 分）
- [ ] 说明适用场景、局限、依赖、复跑步骤；`report.md` 记录方法/版本/限制/产物清单。
- [ ] 脚本纯标准库，无未声明依赖；他人可按 `references/contract.md` 复跑同输入得同产物。
