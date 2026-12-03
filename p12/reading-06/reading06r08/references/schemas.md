# 结构化产物 Schema（可复用模板）

以下为阶段 1–4 产物的最小字段约定，Agent 按此写入 `/app/output/` 下的可编辑产物，并在 result.json 的 `artifacts` 里登记路径。所有示例仅为字段示意，不冒充正式案例结果。

## params.json — 参数复原表（数组）

```json
[{"name": "learning_rate", "value": 0.001, "basis": "paper_stated",
  "paper_locator": "p4.sec3.1", "paper_quote": "learning rate 0.001",
  "code_default": 0.01, "code_locator": "train.py:23",
  "conflict": true, "resolution": "以论文正文为准；代码默认值 0.01 仅记录不复用"}]
```

`basis` 三值：`paper_stated` / `code_inferred` / `agent_set`。冲突时 `conflict=true` 且三来源并列，不静默择一。

## environment snapshot — 环境快照（对象）

```json
{"os": "linux", "python": "3.11.8", "seed": 42,
 "dependencies": [{"name": "numpy", "version": "1.26.4", "source": "requirements.txt"}],
 "hardware": {"cpu": null, "gpu": null, "driver": null},
 "declared_in_paper": [], "deviations": [
   {"item": "torch", "paper": "2.0", "actual": "2.1", "cause": "仓库未锁版本"}]}
```

未记录的项给 `null` 并写入 `uncertainty.not_reported`，不猜测。

## comparison.json — 结果对比表（数组）

```json
[{"metric": "accuracy", "ref": 0.835, "got": 0.831, "tol": 0.01, "mode": "abs",
  "ref_locator": "p6.t2", "ref_quote": "0.835", "verdict": "match",
  "delta": -0.004, "cause": "numeric_noise"}]
```

`verdict` 取自 `verify.py compare`；`cause` 见 references/protocol.md 归因分类。

## attribution.json — 归因条目（数组）

```json
[{"metric": "f1", "ref": 0.72, "got": 0.61, "tol": 0.02, "mode": "abs",
  "verdict": "mismatch", "cause": "impl_diff", "confidence": "high",
  "evidence": [{"locator": "impl.py:41", "quote": "eps=1e-3  # not in paper"}],
  "conclusion": "实现中正则项 eps 与论文不一致，属方法性差异而非数值波动"}]
```

`confidence` 四值：`high` / `medium` / `low`（low 须同时写 `uncertainty.low_confidence`）。

## sources 条目（result.json 内）

```json
{"locator": "p3.col2.b12", "quote": "our method achieves 0.835 accuracy",
 "page": 3, "type": "paragraph"}
```

`type` 建议值：`paragraph` / `table` / `figure` / `formula` / `code` / `ocr`。

## 复现结论分级

- `reproduced`（可复现）：关键指标在事前容差内，且环境/参数/命令记录可重跑；
- `partially_reproduced`（部分复现）：部分指标在容差内，其余已归因；
- `not_reproduced`（不可复现）：关键指标超容差且归因明确，或关键材料缺失无法运行；
- `inconclusive`（无法判断）：证据不足，写入 pending_human，不写成事实。

每级结论必须附 `evidence` 定位与 `change_log` 记录，不允许只给结论不给依据。
