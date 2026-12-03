# slides-01 交付自检清单（逐条勾选）

交付前先跑 `python3 -B scripts/selftest.py`（退出码 0 才算过），再逐条人工核对。

## A. 触发与调用
- [ ] SKILL.md 顶部 frontmatter 含 name / description / version，description 写清触发场景
- [ ] `python3 -B scripts/main.py --help` 退出码 0；`inspect` 能打印 case_id + 契约键名

## B. 输入契约（先发现，再假设）
- [ ] 先读 `/input/case.json` 的 `case_id` 与 `output_contract`，不假设字段名
- [ ] 实际 PDF 用 pdf-text-tool / pdftotext 抽文本，无预提取答案层
- [ ] 坏 JSON/坏编码不崩溃（utf-8-sig 优先 + errors=replace）；单文件 >2MB 跳过记 degradations

## C. 前 3 分钟落盘（时间纪律）
- [ ] 开跑即 `python3 -B scripts/main.py scaffold --input /input --output /app/output --work /app/work`，
      得到合法 result.json 骨架 + 三份中间产物骨架
- [ ] 之后每 40 秒至少重写一次 result.json；连续思考 ≤2 分钟；剩 5 分钟必须已落盘

## D. 主线与页结构（对应实际效果 40 分）
- [ ] 每页一个主张，页序按 问题→方法→结果→讨论/局限→结论，非按段落顺序搬运
- [ ] 每页 claim/role/evidence 齐全，role 在允许集合内
- [ ] 标题 ≤ 12 字、要点 ≤ 5 条、每页 ≤ 1 个主图/表

## E. 中间表示与证据溯源（本包强化点，逐条硬性）
- [ ] 三份中间产物齐备：source_model → figure_model → plan，引用可解析
- [ ] figure_model 先于 plan 建立，plan 的每个 figure_ref 都能在其中解析
- [ ] 每条 evidence 有 source_id + locator + 非空逐字 quote
- [ ] claim 中数字+单位逐字命中 quote，否则显式 numeric_inference=true
- [ ] kind 区分 figure/table/data（实验证据）与 schematic（示意图），不张冠李戴
- [ ] 冲突两处都记并标 source_conflict；缺失写 uncertainty/pending_human

## F. 讲解备注（与页面内容分离）
- [ ] speaker_note 写过渡、强调点、被问时的补充证据，不复读页面文字

## G. 模板与导出（可靠体验）
- [ ] 有模板时用 build-pptx --template（尽力继承主题配色）或 office 工具真继承母版/版式
- [ ] 无模板时用最小合法空白 deck 并写 exceptions；导出 PDF 页数 == pptx 页数
- [ ] pptx 可打开可编辑（validate_pptx 通过：zip + XML 良构）；换机无字体崩坏（font-discovery 查缺）

## H. result.json 与降级
- [ ] 回填全部 output_contract 键 + case_id/status/sources/uncertainty/pending_human/change_log/runtime
- [ ] status 诚实：不足→insufficient_evidence；失败→input_error；部分→partial
- [ ] 缺数据/缺软件如实写 degradations/exceptions，绝不编造软件状态或科学数据

## I. 结果可核验性
- [ ] 交付源文件 pptx + 导出 pdf + evidence_map + 三份中间表示 + report.md（方法/版本/限制/复跑步骤）
- [ ] 同输入重复运行结果一致（确定性布局，无随机漂移）
