# 自检与降级检查清单（可复用）

提交前与每次运行后对照此清单。机器自检用 `python3 -B scripts/main.py selfcheck`，退出码恒为 0；人工复核补上机器无法判定的语义项。

## A. 六类评分要点（对应"实际效果"）

- [ ] **问题拆解**：`decomposition.md` 含 ≥2 个可独立检索子问题，每个标注 `dependencies`（依赖边）与 `parallel_group`（可并行组），不是原句改写成关键词。
- [ ] **检索覆盖**：每个子问题都有一条以上证据记录，`subquestion_index` 无孤立节点。
- [ ] **证据回链**：每条结论 `evidence_ids` 命中证据矩阵，且矩阵每行有 `locator + quote`。
- [ ] **冲突证据**：`uncertainty.conflicts` 逐条并列 `source_a/source_b/issue/resolution/status`，不静默择一。
- [ ] **综合结论**：`research_product.summary` 与 `conclusions` 和研究问题、证据范围一致，不越界扩展。
- [ ] **研究空白**：`uncertainty.gaps`/`pending_human` 写的是基于检索缺口的具体缺失项（如"缺少某亚组的原始数据"），不是"尚需更多研究"式套话。

## B. 可靠体验（运行稳定性 + 异常处理）

- [ ] `main.py skeleton` 在任何输入（含空目录）下都写出合法 `result.json` 且退出码 0。
- [ ] 坏 JSON / 坏编码只记入 `errors`/`degradations`，其余材料继续处理。
- [ ] 前 3 分钟已落盘 partial 骨架；之后只 `merge`/`finalize` 增量更新，不清空重建。
- [ ] 重复运行同一输入，证据 id、结论、结构布局一致（仅 `change_log` 时间戳变化）。
- [ ] 未伪造软件状态、DOI、数值或 benchmark 分数；缺失写 `not_reported`/`pending_human`。

## C. 降级判定表

| 场景 | 处置 |
|---|---|
| 输入目录为空 | `status=insufficient_evidence`，`pending_human` 列缺口，退出码 0 |
| `case.json` 无法解析 | `status=input_error`，`limitations` 说明契约字段回退默认值 |
| PDF 无文本层/低质量扫描 | `judgment=extraction_failed`，建议 OCR 或人工，不硬读像素 |
| 缺软件/缺权限 | 记录到 `limitations`/`errors`，降级为最小合法产物 |
| 证据冲突且无法裁定 | 并列记录 + `status=unresolved` + 转 `undetermined` |
| quote 无法逐字回源 | `quote_integrity.failed` 记入该条，结论强度由 `established` 降为 `inferred` |

## D. 交付前命令序列

```bash
python3 -B scripts/selftest.py                     # 退出码 0，ALL PASS
python3 -B scripts/main.py --help                  # 退出码 0
python3 -B scripts/main.py skeleton
python3 -B scripts/main.py merge --payload /app/work/payload.json
python3 -B scripts/main.py finalize
python3 -B scripts/main.py selfcheck               # 结论: PASS
```

## E. 人工复核项（机器无法判定）

- [ ] quote 语义上确实支持其 `claim`，而非仅字符串命中。
- [ ] `research_product.type`（synthesis/screening/trend/proposal）与题面任务类型一致。
- [ ] `sources` 里的每个来源都真实存在且被实际使用。
- [ ] `gaps` 不是从别的案例复制的模板文本。
