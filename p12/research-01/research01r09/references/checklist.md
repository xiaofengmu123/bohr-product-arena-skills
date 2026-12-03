# 复核清单与证据规范

本文件是 `SKILL.md` 的补充：把评分维度映射到可勾选的硬检查项，并规定证据卡与定位格式。运行时以 `scripts/main.py selfcheck` 的机器校验为准，本清单供人工复核与自查对照。

## 一、六类要点 → 字段映射

| 评分要点 | 落盘位置 | 通过标准 |
|---|---|---|
| 问题拆解 | `result.json.decomposition` | ≥2 个子问题，每个含 `id/question/evidence_target/stop_condition`，至少一条标注 `depends_on` |
| 检索覆盖 | `result.json.search_plan` | 有 `stages`（含顺序、来源范围、停止条件）与 `global_stop`，子问题与 stage 通过 `subquestion_ids` 关联 |
| 证据回链 | `result.json.evidence_matrix` + `research_product.conclusions` | 每行有 `locator.unit_type/unit_id` 与逐字 `quote`；每个 `evidence_ids` 都命中证据矩阵 |
| 冲突证据 | `result.json.uncertainty.conflicts` | 每条并列 `source_a/source_b/issue/resolution`，不静默择一 |
| 综合结论 | `result.json.research_product` | `question/summary/conclusions` 非空，结论与研究问题、证据范围一致 |
| 研究空白 | `result.json.uncertainty.gaps` + `pending_human` | 显式写出"缺什么材料/哪一步检索为空"，不用套话 |

## 二、工具调用记录规范

每步工具调用追加到 `/app/work/tool_calls.jsonl`，一行一条：

```json
{"step":"search","tool":"web_search","params":{"q":"..."},"ok":true,"retries":1,"result_summary":"命中 n 条，采纳 2 条"}
```

要求：保留输入参数、成功/失败、重试次数、返回摘要；失败要写清错误类型（限流/超时/无结果），使下一步能直接续用。

## 三、证据卡与定位格式

`/app/work/evidence_cards.jsonl` 一行一条，字段固定：

```json
{"id":"E1","subquestion":"SQ1","source":"materials/a.pdf",
 "locator":{"unit_type":"page","unit_id":"p3 §2.2"},
 "quote":"逐字引用原文","claim":"该证据支持的论断",
 "judgment":"supports","reason":"为什么支持/部分支持",
 "conclusion_ids":["C1"]}
```

- `judgment` 取值：`supports | partial | unsupported | conflicts | extraction_failed`。
- `quote` 必须逐字来自材料；PDF 取 `pdf-text-tool` 输出的文本层，不凭记忆改写。
- `locator.unit_type` 取值建议：`page | section | table | para | figure`，`unit_id` 写可复现位置（如 `p3 §2.2`、`Table 2 row 3`）。
- `conclusion_ids` 可空（视为孤儿证据，`evidence_map.json.orphan_evidence` 会标出），但结论的 `evidence_ids` 不得引用不存在的证据行。

## 四、output_contract 回填规则

- 在 `case.json` 顶层寻找 `output_contract / output_schema / result_schema / outputContract / outputSchema` 中第一个 dict。
- 该 dict 的每个键都必须在 `result.json` 顶层出现：缺值给 `null`/`[]`，结构按 schema 默认填充（`type=object` → 递归属性；`type=array` → `[]`；有 `default` 用 `default`）。
- 不重命名、不删除未知键；模型实值通过 `merge`/`synthesis.json` 增量覆盖，脚本不回退既有字段。

## 五、交付前人工自查

1. `python3 -B scripts/main.py --help` 退出码 0。
2. `python3 -B scripts/selftest.py` 三场景全 PASS（空输入 / 坏 JSON / 正常路径 + 重跑确定性）。
3. 对真实案例：`python3 -B scripts/main.py selfcheck` 输出 `valid: true`。
4. 抽查 2–3 条 `quote` 是否能在对应 `source` 文件中逐字找到；找不到的必须在 `quote_integrity.failed` 并降级结论强度。
