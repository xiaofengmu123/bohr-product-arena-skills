---
name: research-collab-merge
description: 合并课题组成员分散留下的科研记录（文献筛选意见、配图与原始图像关联、方法与数据交接），产出可核对、可接续使用的共同产物并写回 result.json。当需要两位及以上成员对照、合并或核验各自记录时使用。
version: 1.0.0
---

# 科研协作合并与核验 Skill

## 1. 角色与何时使用

本 Skill 把「一人留下材料，另一人接着使用 / 核对 / 补充」这一科研协作环节固化为可重复流程。典型场景：

- 两位研究者独立筛同一批文献，合并双方「纳入 / 排除 / 待议」及理由，只列出分歧项供讨论；
- 制图者给每幅小图关联原始图像与裁剪区域，审阅者据此核对并留下批注；
- 一方更新数据或方法后，另一方需要拿到差异并复现 / 复核。

不适用：一次性脚本、纯闲聊问答、无任何原始材料却要求产出结论。

## 2. 输入契约

运行时输入位于 `/input/`，至少包括：

- `/input/case.json`：案例元数据，可能含 `output_contract`（若有则原样回填全部键）与 `materials`；
- `/input/task.md`：题面说明；
- 其余材料（`materials/*.md|json|csv|tsv` 或任意可读文本）为成员留下的记录。

发现规则：递归扫描 `/input/`；单文件 ≤2MB，超出跳过并记入 `degradations`；按 `utf-8-sig → utf-8 → gb18030 → latin-1` 容错解码；坏 JSON 记入 `errors`，不影响其余文件；不假设固定文件名或键名。

## 3. 输出契约

全部产物写入 `/app/output/`，必须包含：

- `result.json`（必产出）：含 `case_id` 与 case.json `output_contract` 的全部字段（缺值填 `null` / `[]`），再加 `status`、`artifacts`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`；
- 主产物（Markdown 表格 + JSON/CSV，可打开、可编辑、可复现）：
  - 筛选合并 → `merged_screening.md` 与 `merged_records.json`；
  - 配图核对 → `figure_review.md` 与 `figure_review.csv`；
  - 其他 → `handoff_summary.md`。

`status` 取值 `ok | partial | insufficient_evidence | input_error`，必须诚实；材料不足即 `insufficient_evidence`，不得编造数据、结论、DOI 或分数。

## 4. 执行流程（总预算 900 秒、最多 64 次模型请求）

**时间纪律**：第 0–3 分钟必须先落盘一版合法 `result.json` 骨架（`--skeleton`），之后只做增量改进，任何时候中断都不留下空产物。

| 步骤 | 输入 | 输出 | 预算 |
| --- | --- | --- | --- |
| 1 骨架落盘 | 命令行参数 | `result.json`（status=insufficient_evidence，含全部契约键） | ≤3 min |
| 2 发现与解析 | `/input/` 全部文件 | 材料清单 + 记录列表 + `sources` | ≤2 min |
| 3 场景识别 | 记录字段 / 文件名 | scenario ∈ screening / figure / generic | ≤1 min |
| 4 合并 / 核对 | 各成员记录 | 主产物 + `evidence_map` | ≤6 min |
| 5 复核与收尾 | 主产物 | 最终 `result.json`（status 诚实标注） | ≤3 min |

请求预算：解析与合并应尽量由脚本完成；模型请求只用于理解材料结构、确认场景与写结论，避免逐行改写脚本输出。

## 5. 自检清单（交付前逐条勾选）

- [ ] `python scripts/main.py --help` 退出码 0
- [ ] 空目录运行：退出码 0，`result.json` 合法，`status=insufficient_evidence`
- [ ] 坏 JSON / 坏编码：不崩溃，错误记入 `errors` / `degradations`
- [ ] `result.json` 含 `case_id` + 全部 output_contract 键 + `status/sources/uncertainty/change_log`
- [ ] 每个关键结论 / 数值有 locator + 逐字 quote（对应「结果可靠」维度）
- [ ] 冲突不隐藏：同一指标来源不一致时均记录并标 `source_conflict`
- [ ] 主产物格式合法、可打开；两次运行结果一致（确定性）
- [ ] 换一份适用材料或修订一次仍能走通（对应「新增能力 / 结果可靠」）

## 6. 降级策略

- 缺数据 / 缺软件 / 缺字段：在 `uncertainty` 与 `errors` / `degradations` 如实标注，缺失值写 `not_reported`，不编造；
- 仅一位成员留有记录：标 `pending_human`，说明尚缺另一位成员，不假装已合并；
- 无法识别场景：退回 `generic`，输出 `handoff_summary.md` 列出现有材料与缺口；
- 写盘失败：降级为最小合法 `result.json`，进程退出码仍为 0；
- 所有模型生成的结论必须可追溯到输入材料；拿不到材料的结论一律标 `insufficient_evidence`。

## 7. 脚本调用（相对 Skill 根目录）

```bash
# 骨架（前 3 分钟必须执行）
python scripts/main.py --input /input --output /app/output --work /app/work --skeleton
# 完整运行（增量改进并最终写回 result.json）
python scripts/main.py --input /input --output /app/output --work /app/work
```

参数缺省值即 `/input`、`/app/output`、`/app/work`；本机复测时可显式传入 `--input ./demo/input --output ./demo/output`。
