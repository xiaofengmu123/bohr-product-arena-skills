# 自检清单（对应评分维度，逐条勾选）

每页产出后逐条核对；未满足项写入 `uncertainty`，证据缺口写入 `pending_human`，
不假装通过。**自动可测**由 `scripts/main.py --phase validate` 与
`scripts/selftest.py` 执行；**仅人工**项由 Agent 核验并在 `render_record.checks`
或 `uncertainty` 记录结论。确定性边界：结构/魔数/定位/哈希可自动测；视觉套用、
数值语义、逐页渲染一致只能人工核。

## 实际效果（40）
- [ ] 源论文/材料真正写入指定模板，而非整段粘进默认模板；母版/版式/占位符继承关系在 pptx XML 可查（validate 的 `integrity.slide_layout_map/layout_master_map`）。〔自动可测：继承链；仅人工：视觉到位〕
- [ ] 页内文字、数字、图号与源材料一致；每条结论在 `evidence_map` 有 `locator + 逐字 quote`。〔自动可测：locator/quote 存在；仅人工：数值语义〕
- [ ] 覆盖封面→正文→结论的主要页类型，六类要素（主线/页结构/图引用/讲解逻辑/模板约束/导出渲染）齐全。〔仅人工〕
- [ ] 交付可打开、可继续编辑的 pptx + 真实渲染 PDF/PNG（`%PDF-` / `\x89PNG` 魔数通过）。〔自动可测：魔数；仅人工：逐页一致〕
- [ ] 源文件、模板、导出件与逐页偏差记录齐全，他人按 `sources + change_log` 复跑核对。〔自动可测：字段齐全；仅人工：复跑比对〕
- [ ] 图号与正文引用一致，图表与数据对应；矢量/位图混排不拉伸。〔仅人工〕

## 使用增益（25）
- [ ] 前 3 分钟先落骨架（init 阶段），之后增量改进，减少返工页数；每页 `notes` 即讲稿。〔自动可测：`runtime.phase_order` 含 init；仅人工：返工页数〕
- [ ] 记录实际消耗（`run_record.json` 时间戳、`change_log` 步骤、改页数），不以自述代替运行证据。〔自动可测：字段存在；仅人工：数值真实性〕

## 创新增益（15，本版=自检与确定性）
- [ ] 明确选定「自检与确定性」为突破方向，SKILL.md 第 1/5/7 节写明，与参考方案形成可辨识取舍。〔仅人工〕
- [ ] 同输入两次运行 `result.json` 字节一致：canonical 不含墙钟、`sort_keys`、稳定排序，`determinism.content_sha` 密封并由 selftest 证明。〔自动可测：selftest 幂等用例 + validate determinism 检查〕
- [ ] `build_manifest.json` 记录输入 sha256，输入变化可检测、产物可复现。〔自动可测：init 生成 manifest〕
- [ ] 字号/间距阶梯、图表等比缩放、批量一致性规则有可解释规则并在 SKILL.md/references 写明。〔仅人工〕
- [ ] 用 `selftest.py` 证明方法边界：哪些可自动测（结构/魔数/定位/确定性），哪些只能人工核（视觉/语义/渲染一致）。〔自动可测：selftest 通过〕

## 可靠体验（10）
- [ ] 输入输出路径（/input、/app/output、/app/work）、调用顺序、时间预算（900 秒/64 请求）写清；他人能复现「论文+模板→pptx+PDF」。〔仅人工〕
- [ ] 缺版式、占位符缺失、文本框溢出、字体缺失、图表失效、导出失败均有识别与处置路径（SKILL.md 降级策略）。〔自动可测：空输入/坏 JSON；仅人工：各异常分支〕
- [ ] 重复运行幂等：init 合并而非覆盖，change_log 去重，脚本退出码语义明确（0=成功，1=失败但已尽力落盘，2=参数错误）。〔自动可测：selftest 幂等用例〕

## 生态贡献（10）
- [ ] 模板准备规范、参数含义、导出设置、字体要求、限制与维护信息齐全（references/output_contract.md + 本文件）。〔仅人工〕
- [ ] 脚本只用标准库、路径相对可执行；证据引擎与 pptx 检查器可直接 import 复用。〔自动可测：`python scripts/selftest.py` 通过〕
- [ ] 沉淀可分享的规则/清单，不夹带预写答案、不预置正式测试产物（outputs/ 下无示例答案文件）。〔仅人工〕

## 提交前硬检查（必须全部通过）

```bash
python3 -B scripts/selftest.py        # 退出码 0
python3 -B scripts/main.py --help     # 退出码 0
```

检查 `outputs/` 下无正式案例答案、无预生成 pptx/PDF/PNG 产物。
