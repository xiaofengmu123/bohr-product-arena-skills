# 复核清单（交付前逐条执行）

本清单供 Agent 与人工复核者复用，顺序对应"对得齐、填得准、说得清、查得回"四问。

## 1. 对得齐（字段对齐）

- [ ] 每篇文献都按 `field-dictionary.md` 的 13 个规范字段抽取，未用同义自造名。
- [ ] 同一字段在全部文档中语义一致：`metric` 都写指标名称、`metric_value` 都写数值、`units` 都写数值单位。
- [ ] `comparison_matrix` 的列是全部语料文档（`manifest.corpus_ids`），行是全部规范字段，无漏列漏行。
- [ ] 工作单 `comparison-workorder.json` 指定的 documents/fields 已全部覆盖；未指定的字段若无关，标 `not_reported` 并说明。

## 2. 填得准（取值回溯）

- [ ] 每个单元格取值来自它标注的那篇文献，未跨文档串值。
- [ ] 单位、数据集版本、指标口径随值记录，未丢单位、未混口径。
- [ ] 结论方向（positive/negative/neutral/mixed）与关系强度未被误读；原文"弱相关"不得写成"强相关"。
- [ ] 数值保留原文精度与符号，未四舍五入改写（91.5% 不得写成 92%）。

## 3. 说得清（可比性与归因）

- [ ] 定量综合前，task/metric/units/material/pollutant/budget 六轴已逐一判定。
- [ ] 任一轴 noncomparable/conflict 时 `synthesis_allowed=false`，未合并数值、未池化不同数据集或染料。
- [ ] 结论一致/部分一致/冲突给出了方向判定与归因（样本/方法/条件/指标/单位）。
- [ ] 冲突来源双方都保留在 `uncertainty.conflicts`，未静默择一。

## 4. 查得回（证据定位）

- [ ] 每个关键结论、数值、图元都有 `source_document_id` + `paragraph_id` + 逐字 `quote`。
- [ ] `quote` 是原文逐字片段，可通过段落定位回到原文；OCR 来源已标 `source=ocr`。
- [ ] `sources` 数组覆盖了 `comparison_matrix` 中所有 reported/conflict 单元格。

## 5. 诚实与鲁棒性

- [ ] `status` 诚实：材料不足为 `insufficient_evidence`，坏输入为 `input_error`，未编造结果。
- [ ] 未报告、冲突、低置信分别进 `uncertainty` 三个数组；缺软件/缺数据进 `limitations`。
- [ ] 空输入、坏 JSON、缺参数、>2MB 超大文件四种情况均产出合法 result.json，不崩溃。
- [ ] `change_log` 记录了 bootstrap 与 compare 两次落盘；重复运行结果一致。

## 6. 运行自检

```bash
python3 -B scripts/selftest.py self
python3 -B scripts/selftest.py verify --output /app/output/result.json
```

两者退出码均须为 0；verify 失败项须修复后重跑，直至通过。

## 7. 抽样核对示例

任取矩阵一格，例如 `pollutant` × `doc-01`，按其 `paragraph_id` 打开原文该段落，逐字比对 `quote`；再查 `comparability.pollutant` 的判定是否与两文档实际污染物一致。发现不符时，回填/修正 extracts.jsonl 后重跑 `compare.py`，不得直接手改 result.json。
