# 运行前检查单（交付/运行前逐条核对）

本检查单供作者自测与运行 Agent 在每阶段结束时核对。所有项都以脚本输出为准，不靠口头确认。

## A. 包结构（可靠体验·调用与易用性）

- [ ] 根目录有 `SKILL.md`，YAML frontmatter 含 `name`、`description`、`version`。
- [ ] `scripts/main.py`、`scripts/core_impl.py`、`scripts/selftest.py` 均存在且只用标准库。
- [ ] `python3 -B scripts/main.py --help` 退出码 0。
- [ ] `python3 -B scripts/selftest.py` 输出 `selftest: PASS`。

## B. 运行首 3 分钟（可靠体验·运行稳定性）

- [ ] 已执行 `discover`，拿到输入清单（含 `case_json` 与材料路径）。
- [ ] 已执行 `skeleton`，`result.json` 落盘且 `status` 为 `partial`/`insufficient_evidence`/`input_error` 之一。
- [ ] `output_contract` 全部字段已回填（`selfcheck V3`）。
- [ ] `run_state.json` 已写 `case_id`、`contract`、`inventory`、`started_at`。

## C. 拆解与检索（使用增益·质量/效率）

- [ ] `decomposition.md` 含 ≥2 个可独立检索子问题并标注依赖（`V4`）。
- [ ] `search_plan.md` 写清阶段顺序、来源范围、停止条件与去重规则（`V5`）。
- [ ] 无重复查同一来源范围；能并行的子问题已并行标注。

## D. 取证与回链（实际效果·正确性/可核验性）

- [ ] `tool_trace.jsonl` 每步有 `tool/params/result_summary/status`（`V6`）。
- [ ] `evidence_cards.jsonl` 每行有 `locator`（`unit_type`+`unit_id`）与逐字 `quote`（`V8`）。
- [ ] 每条结论的 `evidence_ids` 命中证据矩阵（`V7`）。
- [ ] `selfcheck V9` 逐字回源：`quote_integrity` 无 `mismatch`；无法回源的已标 `not_verifiable` 并降强度。

## E. 冲突、空白与综合（实际效果·完整性）

- [ ] 冲突证据逐条并列 `source_a/source_b/issue/resolution/status`（`V10`）。
- [ ] `gaps`/`pending_human` 每条带 `basis`/`reason`，非套话（`V11`）。
- [ ] `research_product.summary` 与 `conclusions` 非空、与研究问题一致。
- [ ] `rubric_coverage` 六类要点均已覆盖（`V13` + selfcheck 六类清单）。

## F. 收尾与降级（可靠体验·异常处理）

- [ ] `finalize` 已生成 `report.md`、`evidence_map.json`，并复制 work 笔记到 `/app/output/`。
- [ ] `selfcheck` 输出 `结论: PASS`。
- [ ] 缺数据/缺软件时 `status` 如实为 `insufficient_evidence`/`partial`，`limitations` 写明缺什么，未编造。
- [ ] 空输入、坏 JSON、坏编码、PDF 解析失败均记入 `errors`/`degradations` 且退出码 0。

## 通用调试命令

```bash
python3 -B scripts/main.py discover --input /input
python3 -B scripts/main.py skeleton --input /input --output /app/output --work /app/work
python3 -B scripts/main.py selfcheck --input /input --output /app/output --work /app/work
```

若 `selfcheck` 报 FAIL：先看 `failures` 列表，按 V 编号回到对应阶段补字段，再用 `merge --payload` 增量修补，**不要清空重建** `result.json`。
