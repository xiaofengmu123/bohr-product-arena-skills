# 交付前检查清单与降级处置表

## 1. 交付前检查清单（对照评分维度逐条勾选）

运行 `python3 -B scripts/selftest.py` 应全部 PASS（退出码 0）；`python3 -B scripts/main.py --help` 退出码 0。

### 实际效果（40 分）

- [ ] 任务完成度：result.json 覆盖了 task.md 要求的所有动作，而非“一段看起来像全文的文本”。
- [ ] 结果正确性：正文逐字一致；多栏顺序不串栏、不错行；表格单元格归属准确；公式符号不失真。
- [ ] 结果完整性：覆盖标题、作者与单位、摘要、章节层级、图表与题注、公式编号、参考文献、页眉页脚与脚注。
- [ ] 结果可核验性：每个结论能指回页码/区块，locator + 逐字 quote 齐全且 `quote_verified=true`。

### 使用增益（25 分）

- [ ] 质量增益：相比基础 Agent，结构化结果（而非自由文本）使版式还原度与准确性可验证。
- [ ] 效率增益：`main.py` 单命令跑完整流水线；阶段可单独重跑（`--stage`），减少人工校对与重跑成本。
- [ ] 增益可验证性：`selftest.py` 的 T4/T5 以固定样例验证阅读顺序与证据回查，构成可复现对照。

### 创新增益（15 分）

- [ ] 新增能力：跨栏顺序还原、页眉页脚按“纯页码+跨页重复”分离、公式/图注/表注/脚注/参考文献结构标注。
- [ ] 方法改进：canonical IR + provenance-first + 校验顺序内插，比“最后统一 verify”更早暴露错误。
- [ ] 创新证据：`references/contract.md` 记录了 IR schema 与状态机边界，可被他人复核。

### 可靠体验（10 分）

- [ ] 调用与易用：SKILL.md 写清触发条件、输入/输出契约、调用命令。
- [ ] 运行稳定性：不同版式/页数/语言下确定性运行；重复运行结果一致。
- [ ] 异常处理：加密 PDF、无文字层扫描件、图片型表格、乱码字体、页码错乱均能识别并降级。

### 生态贡献（10 分）

- [ ] 文档完整性：SKILL.md + references/contract.md + references/checklist.md 覆盖用法、依赖、配置、限制、失败处理。
- [ ] 资源可复用性：三个标准库脚本无第三方依赖，`core_impl` 的 `discover_inputs/reading_order_page/classify_block/assemble_fields` 可被单独 import 复用。
- [ ] 分享推广价值：IR 规范可作为其他 PDF 解析 Skill 的中间表示基准。

## 2. 降级处置表

| 场景 | 识别方式 | status | limitations 标签 | 处置 |
|---|---|---|---|---|
| 无输入/无材料 | discover 无 PDF/图片/文本 | insufficient_evidence | `no_material_found` | 写骨架，not_reported 列缺口 |
| case.json 坏 JSON | parse_case 返回 `case_json_bad` | input_error | `case_json_bad` | 写合法骨架，不编造契约 |
| case.json 缺失 | parse_case 返回 `case_json_missing` | partial（有材料时） | `case_json_missing` | 用默认契约 `answer` |
| 单文件 >2MB | discover 尺寸检查 | 保持原状态 | `too_large` | 跳过该文件，记入 skipped |
| 加密 PDF | Harness 工具报错 | partial | `encrypted` | 只处理可读部分 |
| 无文字层扫描件 | pdf-text-tool 空输出 | partial | `scanned` | pdf-render-tool + ocr-tool，标 `source=ocr` |
| 图片型表格 | 无文本块/网格 | partial | `image_table` | 标人工接管位置，不猜数值 |
| 乱码字体 | 提取文本不可解码 | partial | `garbled_font` | 保留原始字节，标低置信 |
| OCR 不可用 | 工具缺失 | partial | `missing_software` | 用 pdf-text-tool 可用部分 |
| 写盘失败 | 异常捕获 | 降级最小产物 | `pipeline_crashed` | 至少 case_id+status+limitations |

## 3. 不编造的红线

- 不伪造缺失软件的运行状态；`missing_software` 只在实际调用失败后标注。
- 不生成示例答案冒充正式结果；示意输出必须标 `示例`。
- 不编造 DOI、引用、数值；缺失写 `not_reported` 或 `pending_human`。
- 不静默丢弃冲突；两条冲突证据都保留并标 `source_conflict`。
- 不依据错误的领域标签补造数据；以实际输入文件和原论文为唯一事实依据。
