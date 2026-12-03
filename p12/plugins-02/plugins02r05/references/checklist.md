# 交付前自检清单

逐条勾选，全部通过后再交付。

## 工程可运行

- [ ] `python -B scripts/main.py --help` 退出码 0。
- [ ] `python -B scripts/main.py --input <含材料目录> --output <临时输出目录>` 正常退出。
- [ ] 空目录运行：退出码 0，产出 `result.json`，`status == "insufficient_evidence"`。
- [ ] 坏 JSON 文件放在材料目录：不崩溃，`degradations` 有记录。
- [ ] 同一输入连跑两次：`summary` 计数一致（确定性排序）。

## 产物合法

- [ ] `result.json` 可被 `json.load` 解析，`status` ∈ `{ok, partial, insufficient_evidence, input_error}`。
- [ ] `case_id` 非空，`scenario` 非 `unknown`（有材料时）。
- [ ] `summary` 的 `agreed + single + disagreements` 与 `unique_ids` 自洽。
- [ ] `evidence_map` 每项都有 `locator` 与逐字 `quote`。
- [ ] 场景 A：`merge_report.md` 可打开，`disagreements.csv` 列名齐全，`merge.json` 可解析。
- [ ] 场景 B：`figure_check.md` 可打开，`figure_check.json` 可解析。

## 诚实性（评分维度：真实使用与科研收益 40 分）

- [ ] 无虚构数值、DOI、引用或最终决定。
- [ ] 只列真实分歧；单方记录标 `single` 并进 `pending_human`。
- [ ] 冲突信息保留两方原文并标 `source_conflict`。
- [ ] 缺材料写 `insufficient_evidence`，不填充示例。

## 验证命令

```bash
python3 - <<'PY'
import json, sys
r = json.load(open('result.json', encoding='utf-8'))
assert r.get('case_id') and r.get('status') in ('ok','partial','insufficient_evidence','input_error')
print('ok', r['status'], r['summary'])
PY
```
