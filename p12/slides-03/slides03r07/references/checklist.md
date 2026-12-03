# 自检清单（academic-slides-robust，逐条勾选）

每页产出后逐条核对；未满足项写入 `uncertainty`，证据缺口写 `pending_human`，不假装通过。
「自动可测」由 `scripts/main.py --phase validate` 与 `scripts/selftest.py` 执行；
「仅人工」必须由执行 Agent 核，边界明确。

## 实际效果（40）
- [ ] 源论文/材料真正写入指定模板，而非整段粘进默认模板；母版/版式/占位符继承关系可在 pptx XML 查到（`render_record.integrity.pptx` + `layout_map`）。〔自动可测：继承关系；仅人工：视觉是否套用到位〕
- [ ] 页内文字、数字、图号与源材料一致；每条结论在 `evidence_map` 有 locator + 逐字 quote。〔自动可测：locator/quote/verbatim 存在；仅人工：数值语义正确性〕
- [ ] 覆盖封面→正文→结论的主要页类型，六类要素（主线/页结构/图引用/讲解逻辑/模板约束/导出渲染）齐全。〔仅人工〕
- [ ] 交付可打开、可继续编辑的 pptx，以及真实渲染的 PDF/PNG 预览（`%PDF-` / `\x89PNG` 魔数通过）。〔自动可测：魔数；仅人工：逐页渲染一致〕
- [ ] 源文件、模板、导出件与逐页偏差记录齐全，他人可按 `change_log` + `sources` 复跑核对。〔自动可测：字段齐全；仅人工：复跑后逐页比对〕
- [ ] 图号与正文引用一致，图表与数据对应；矢量图/位图混排不拉伸。〔仅人工〕

## 使用增益（25）
- [ ] 同一输入先落骨架（init 阶段）、后增量改进，减少返工页数；每页 `notes` 即讲稿。〔自动可测：`runtime.phase_order` 含 init；仅人工：返工页数对比〕
- [ ] 记录实际消耗（`runtime`、`change_log` 时间戳、改页数），供公平对照；不以自述代替运行证据。〔自动可测：字段存在；仅人工：数值真实性〕

## 创新增益（15，本版=故障隔离式鲁棒性）
- [ ] 明确选定「故障隔离式鲁棒性」为突破方向，在 SKILL.md 第 1/7 节写明，与「证据溯源强化」等参考方案形成可辨识取舍。〔仅人工〕
- [ ] 每条结论仍带 `locator + verbatim quote`，`evidence_map` 为 schema v2（claim 级 type/status + evidence 级 confidence/matcher/score）。〔自动可测：selftest 结构断言〕
- [ ] 鲁棒性四场景（空输入/坏 JSON/合成案例/幂等）由 `selftest.py` 证明，退出码 0。〔自动可测：`python scripts/selftest.py`〕
- [ ] 字号/间距阶梯、图表等比缩放策略、批量一致性规则有可解释规则并在 SKILL.md/references 写明。〔仅人工〕

## 可靠体验（10）
- [ ] 输入输出路径（/input、/app/output、/app/work）、调用顺序、时间预算写清；他人能复现「论文+模板→pptx+PDF」。〔仅人工〕
- [ ] 缺版式、占位符缺失、文本框溢出、字体缺失、图表失效、导出失败均有识别与处置路径（见 SKILL.md 降级策略）。〔自动可测：空输入/坏 JSON 处置；仅人工：各异常分支〕
- [ ] 重复运行幂等：init 合并而非覆盖，change_log 去重，脚本 exit code 语义明确（0=成功，1=失败但已尽力落盘）。〔自动可测：selftest 幂等用例〕

## 生态贡献（10）
- [ ] 模板准备规范、参数含义、导出设置、字体要求、限制与维护信息齐全（references/output_contract.md + 本文件）。〔仅人工〕
- [ ] 脚本只用标准库、路径相对可执行，证据定位引擎与 pptx 结构检查器可直接复用。〔自动可测：`python scripts/selftest.py` 通过即证明可运行〕
- [ ] 沉淀可分享的规则/清单，不夹带预写答案、不预置正式测试产物。〔仅人工：检查 outputs/ 无答案文件〕

## 鲁棒性边界（本版重点，自动可测）

| 场景 | 期望 | 验证 |
|---|---|---|
| 空输入目录 | 退出码 0，`insufficient_evidence`，不抛异常 | selftest A |
| 坏 JSON | 括号配平抢救 + `json_repaired` 降级记录，不丢 unknown 键 | selftest B |
| 合成最小案例 | init+evidence 全流程，quote 精确定位 | selftest C |
| 重复运行 | 幂等，`started_at` 保留，change_log 去重 | selftest D |
| 超大文件 | 只读前 N 字节并打 `[TRUNCATED]` 标记 | core_impl.read_text_robust |
| 缺参数 | `--input/--output/--work` 缺省 /input、/app/output、/app/work | main.py build_parser |

不能自动测的（视觉套用、数值语义、逐页渲染一致）必须在 `uncertainty` 注明，交给人工复核。
