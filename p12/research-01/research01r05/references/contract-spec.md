# 输出契约完整规范与检查清单

本文件是 `SKILL.md` 第 3 节"输出契约"与第 6 节"自检清单"的展开说明，供实现者与复核者逐条对照。核心目标：**`result.json` 与题目 `output_contract` 字段逐一对齐，且每次落盘都可审计**。

## 1. 契约字段提取规则

- 从 `case.json` 依次查找 `output_contract`、`output_schema`、`result_schema`、`outputContract`、`output-contract`，取第一个是对象的键。
- 契约对象被递归展开为"叶子字段清单"：对象叶子、列表叶子、标量叶子各记一个点分路径（如 `research_product.conclusions`）。
- `case.json` 的 `case_id/caseId/id/armiId` 取第一个非空字符串作为 `result.json.case_id`。

## 2. 逐一对齐规则（field-by-field）

| 契约值类型 | 缺省回填 | 说明 |
|---|---|---|
| 标量（string/number/bool/null） | `null` | 研究未填时给 `null`，不造数 |
| 列表（list） | `[]` | 研究未填时给空列表，不预置样例条目 |
| 空对象（empty dict） | `{}` | 保持结构 |
| 非空对象（dict） | 递归 | 子字段同样逐一对齐 |

硬约束：**不改名、不删未知键**。研究过程可以新增字段（如 `sources`、`change_log`），但契约内已有的字段路径一个都不能少、不能换名。`finalize` 用 `ensure_contract_alignment` 重新对齐一次，即使 merge 中途误删，缺失叶子也会按类型补齐。

## 3. change_log 规范（本版侧重点）

每条记录必须含四个键：

```json
{"ts": "2026-12-04T08:00:00Z", "action": "skeleton|merge|finalize",
 "field_paths": ["research_product.conclusions", "evidence_matrix"],
 "detail": "一句话说明"}
```

- `ts`：UTC ISO 时间戳，由 `iso_now()` 确定性生成。
- `action`：本次落盘动作，取值 `skeleton`、`merge`、`finalize`。
- `field_paths`：本次**实际变化**的点分路径集合（由 `changed_paths` 对前后结果做递归 diff 得到），列表用 `[index]` 标注，如 `evidence_matrix[0].quote`。
- `detail`：人类可读的一句话说明，允许引用 payload 文件名。

判定标准：`skeleton` 至少 1 条、每次 `merge` 追加 1 条、`finalize` 追加 1 条；每条都必须有非空 `ts` 与 `action`。这是"前 3 分钟落盘骨架、之后只增量改进"的落盘证据，也是可回滚/可复核的依据。

## 4. 机器校验（contract_report.json）

`finalize` 生成 `contract_report.json`，结构如下：

```json
{
  "case_id": "…", "status": "partial",
  "contract_leaf_count": 9, "compliance": true,
  "missing_paths": [], "type_mismatches": [],
  "leaves": [{"path": "research_product.question", "kind": "scalar",
              "filled": true, "type": "str"}],
  "change_log_entries": 3
}
```

- `compliance` 为 `true` 当且仅当 `missing_paths` 与 `type_mismatches` 均为空。
- `leaves` 逐条给出 `path/kind/filled/type`，评审者可据此逐字段核对。
- 复核者只需运行 `python3 -B scripts/main.py selfcheck`，其 V4 检查即等价于 `compliance`。

## 5. 证据回链与逐字回源（与契约并列的硬要求）

- 每条结论 `evidence_ids` 必须命中 `evidence_matrix` 中某行的 `id`（V5）。
- 每行证据必须有 `locator`（对象含 `unit_type`+`unit_id`，或非空字符串）与非空 `quote`（V6）。
- `finalize` 生成的 `evidence_map.json` 对每个可解析文本源做逐字回源：把 `quote` 空白归一后，在源文件提取文本中做子串匹配，得到 `verified/unverified/unknown`。PDF 通过 `pdftotext -layout` 提取；无 `pdftotext` 时标 `unknown` 并记入 `limitations`，不编造。

## 6. 交付前检查清单

```bash
python3 -B scripts/selftest.py                # 空目录/坏JSON/正常路径，期望退出码 0
python3 -B scripts/main.py selfcheck          # 期望打印「结论: PASS」
python3 - <<'PY'
import json
r = json.load(open('result.json', encoding='utf-8'))
assert r.get('case_id') is not None and r.get('status')
print('result.json OK', r['status'])
PY
```

- 空目录：`status=insufficient_evidence`，退出码 0。
- 坏 JSON：`errors` 记录解析错误，其余材料继续处理，退出码 0。
- 缺 `pdftotext`/缺材料：记 `limitations`/`degradations`，不崩溃。
- 重复运行：`skeleton` 不覆盖已存在的合法 `result.json`，而是做契约对齐；证据 id 固定、输出布局确定，同一输入两次运行结果一致。
