# 可比性规则与合成门控

## 两级对齐（对得齐）

1. **第 1 级·逐篇抽取**：每篇论文独立产出 `document_record_<id>.json`，字段值只来自该篇，证据单元格带 `source_document_id + paragraph_id + quote`。
2. **第 2 级·统一对齐**：`main.py finalize` 把所有 record 对齐进统一 `comparison_matrix`（字段 × 文档），每个单元格仍保留原文证据，不合并、不改写原始取值。

两级分开的意义：先保证每篇"填得准"，再保证跨篇"对得齐"；任何一格都能单独回到出处复核。

## 六维可比性判定

对 `task / metric / units / material / pollutant / budget` 六个维度逐维判定，规则（脚本确定性执行）：

- 该维字段有 **≥2 篇** 取值相同（归一化后一致）→ `comparable`。
- 取值不同 → `noncomparable`。
- 报告不足 2 篇 → `insufficient`。

归一化只用于比较：小写、合并空白、去千分位逗号；**不改写**原始 value/unit。

## 合成门控（不混池）

- `material` 或 `pollutant` 任一 `noncomparable` → **禁止定量合成**（`quantitative_pooling = not_allowed`），理由固定写明"禁止混合不同数据集/染料"。
- 其他维度 `noncomparable` → 同样禁止定量合成，并在 `noncomparable_dimensions` 列出。
- 存在 `insufficient` 维度 → `restricted`（只能在可比子集内定性比较）。
- 六维全部 `comparable` → `allowed`。

Agent 可把语义判定的更细结论写入 `work/comparability_overrides.json`，finalize 会覆盖脚本初判并重算门控；但 `material/pollutant` 的硬性不混池规则不被覆盖放宽。

## 冲突检测与归因（说得清）

脚本自动检测"同一字段多篇均 reported 但取值不同"的 `value_mismatch`，逐条列出每篇取值与 locator/quote。Agent 随后为每条写 `explanation`（写入 `work/conflict_attributions.json`），归因方向限定为：

- 样本/数据集差异（dataset_source、sample_size、split_method 不同）；
- 方法/条件差异（method、baseline、conditions 不同）；
- 评价口径差异（metric_spec、unit 不同）；
- 研究对象差异（material、pollutant、research_object 不同）。

## 结论一致性与强度

- `conclusion_direction` 与 `conclusion_strength` 必须随值记录，不得把"部分一致"写成"一致"，不得把"弱证据"写成"强结论"。
- 两篇结论方向一致但指标口径不同时，结论一致性判定为"部分一致"，冲突归因指向 metric/unit 维度。
