# slides-01 自检清单（交付前逐条勾选）

运行 `python3 -B scripts/selftest.py`（退出码 0 才算过），再逐条人工核对。

## A. 触发与调用
- [ ] SKILL.md frontmatter 含 `name` / `description` / `version`，description 写清触发场景与不确定性侧重点。
- [ ] `python3 -B scripts/main.py --help` 退出码 0；`inspect` 打印 case_id + 契约键名。

## B. 输入契约
- [ ] 先读 `/input/case.json` 的 `case_id` 与 `output_contract`，不假设字段名。
- [ ] PDF 用 `pdf-text-tool`/`pdftotext` 抽真实文本；读不出写缺口，不凭标签补造。
- [ ] 单文件 >2MB 跳过并记 `degradations`；坏 JSON/坏编码不崩溃。

## C. 前 3 分钟落盘（时间纪律）
- [ ] 开跑即 `python3 -B scripts/main.py scaffold --input /input --output /app/output`，得到合法骨架（契约字段全占位）。
- [ ] 之后每 40 秒至少重写一次 result.json；连续思考 ≤2 分钟；剩 5 分钟已落盘。

## D. 主线与页结构（对应 40 分实际效果）
- [ ] 每页一个主张：问题 → 方法 → 结果 → 讨论/局限 → 结论，非段落顺序搬运。
- [ ] 每页有 `claim`/`role`/`evidence`；`role` 在允许集合内。
- [ ] 标题 ≤12 字、要点 ≤5 条、每页 ≤1 个主图/表。

## E. 证据溯源（硬性）
- [ ] 每条结论有 `source_id` + `locator` + 逐字 `quote`。
- [ ] claim 中数字+单位逐字命中 quote，或显式 `numeric_inference=true`。
- [ ] `kind` 区分 figure/table/data（实验证据）与 schematic（示意图）。

## F. 不确定性显式化（本变体核心，降级不编造）
- [ ] 每个缺失/无法核验/冲突事实进 `uncertainty` 或 `pending_human`，带 `severity` 与 `handling`。
- [ ] 材料不足时 `status` 为 `insufficient_evidence` 或 `partial`，不填示例答案。
- [ ] 缺软件/缺字体/缺渲染如实写 `degradations`/`exceptions`/`limitations`，不伪造状态。

## G. 讲解备注
- [ ] `speaker_notes` 写过渡、强调、被问时的补充证据，不复读页面文字。

## H. 模板与导出
- [ ] 提供模板时 `build-pptx --template`，pptx 真继承 master/layout/theme（不贴文本框）。
- [ ] 无模板时用最小 16:9 空白 deck 并写 exceptions。
- [ ] 导出 PDF 页数 == pptx 页数（`pdf-pages` 核对）。

## I. result.json 与复现
- [ ] 回填全部 `output_contract` 键，且含 `case_id`/`status`/`sources`/`uncertainty`/`pending_human`/`change_log`/`runtime`。
- [ ] `status` 诚实；`report.md` 记录方法/产物/限制/复跑步骤。
- [ ] 同输入重复运行结果一致（确定性布局，无随机种子漂移）。
