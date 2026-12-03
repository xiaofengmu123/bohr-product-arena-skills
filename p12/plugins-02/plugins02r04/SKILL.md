---
name: research-collab-screening
description: 科研协作插件：合并两位研究者对同一批文献的独立筛选记录，找出意见不一致的文献并生成可编辑的讨论与最终决定清单，全程可溯源。当需要把「双人独立筛选 → 合并 → 分歧讨论 → 共同决定」这一协作环节沉淀为可复核、可交接的流程时使用。
version: 1.0.0
---

# 科研协作插件：文献筛选合并与分歧解决

## 1. 角色与何时使用

本 Skill 解决课题组协作中的一类真实困难：两位（或多人）各自独立筛同一批文献，判断不完全一致，需要逐行对表、再去文献库翻摘要才能确定哪些文章要讨论。本 Skill 按文献编号合并各方判定，只把「需要讨论」的文章列出，并附摘要与各方理由，供合作者接着核对、补充并把最终决定记在同一处。

使用时机：输入目录里存在一份文献清单（编号 + 标题 + 摘要）与至少一份带判定（纳入/排除/待定 + 理由）的筛选记录时使用。不适用：与文献筛选无关的协作任务、纯聊天问答、一次性脚本。

## 2. 输入契约（运行时路径）

- 必读：`/input/case.json`（案例元数据，可含 `case_id`/`title`/`members`，也可内嵌文献或判定）；`/input/task.md`（题目说明与上下文）。
- 可选材料：`/input/` 下递归扫描，常见为 `materials/` 内的 `articles.json|csv|md` 与 `alice.json|csv|md`、`bob.*` 等。**不假定固定文件名或键名**，脚本按内容识别（文献清单 vs 筛选记录）。
- 产物一律写入 `/app/output/`；中间态写 `/app/work/`。
- 编码按 utf-8-sig → utf-8 → gb18030 → latin-1 容错；坏 JSON / 坏编码 / 单文件 >2MB 只记录不崩溃。
- 若 `case.json` 提供 `output_contract`，其全部键必须**原样回填**进 `result.json`（缺值给 `null`，不改名、不删未知键）。

## 3. 输出契约（/app/output/result.json）

必须生成以下文件；`result.json` 至少含 `case_id`、`status`、题目契约字段，以及 `sources`/`uncertainty`/`change_log`：

- `merged_screening.md`：全量合并明细表（编号、标题、摘要截断、各成员决定·理由、状态）。
- `disagreement_list.md`：仅列需讨论文献的可编辑清单，含「最终决定（待填）/决定理由（待填）」。
- `evidence_map.json`：逐条判定的证据映射（locator + 逐字 quote + 判定人）。
- `result.json`：

```json
{
  "case_id": "challenge-…",
  "status": "ok | partial | insufficient_evidence | input_error",
  "task": "literature_screening_reconcile",
  "summary": {"total_articles": 0, "screened_by": [], "conflict": 0, "agree_include": 0, "agree_exclude": 0, "missing": 0, "uncertain": 0, "discussion_needed": 0},
  "artifacts": {"merged_screening": "…", "disagreement_list": "…", "evidence_map": "…"},
  "sources": [{"file": "…", "type": "…", "role": "corpus|screening|metadata"}],
  "uncertainty": ["…"], "pending_human": ["…"],
  "change_log": [{"step": "…", "status": "…", "detail": "…"}],
  "errors": [], "degradations": [], "runtime": {"seconds": 0, "files_scanned": 0},
  "self_check": {"ok": true, "passed": [], "failed": []}
}
```

`status` 诚实标注：两方记录齐全且可合并 → `ok`；只有单方/只有文献清单 → `partial`；没有任何可解析材料 → `insufficient_evidence`；输入目录不可读 → `input_error`。**绝不编造判定、理由或引用。**

## 4. 执行流程（总预算 900 秒、64 次模型请求）

| 步骤 | 动作 | 输入 → 输出 | 时间/请求预算 |
|---|---|---|---|
| 0. 读题 | 读 `/input/case.json`、`/input/task.md`，确认 case_id 与场景 | 题面 → 任务理解 | ≤60s / ≤4 次 |
| 1. 骨架落盘 | 运行 `python -B scripts/main.py --input /input --output /app/output --work /app/work`，脚本**先写合法 result.json 骨架**再分析 | /input → 骨架 result.json | ≤180s 内必须完成（含步骤 0） |
| 2. 发现解析 | 脚本递归扫描材料，识别文献清单与各成员判定，容错解析 | 材料 → 归一化数据 | 由脚本一步完成 |
| 3. 合并 | 按文献编号合并判定，分类：意见相反 / 一方待定 / 缺失 / 一致 | 判定 → 合并行 | 由脚本一步完成 |
| 4. 出报告 | 生成合并明细、讨论清单、证据映射 | 合并行 → 3 个产物 | 由脚本一步完成 |
| 5. 自检 | 脚本校验 result.json 与产物合法性并回写 | 产物 → 自检结果 | 由脚本一步完成 |
| 6. 增量改进 | 人工/Agent 复核讨论清单，必要时**只做增量修订**（补理由、改决定、修格式），重新跑脚本覆盖 | 复核意见 → 更新产物 | 剩余预算 |

要点：步骤 1 必须在 3 分钟内完成骨架落盘；此后只做增量改进，不重写已确定的分析逻辑；`main.py` 幂等可重复运行，重复运行结果一致。

## 5. 自检清单（逐条勾选，对应评分维度）

- [ ] 产物齐全：`/app/output/result.json`、`merged_screening.md`、`disagreement_list.md`、`evidence_map.json` 均存在且非空。→ 对应「插件解决问题的能力 / 新增能力」
- [ ] `result.json` 是合法 JSON，`case_id` 非空，`status` 取值合法，含 `sources`/`uncertainty`/`change_log`。→ 输出契约
- [ ] `merged_screening.md` 含合并表格（`|` + 「文献编号」），逐行对应输入文献。→ 结果可靠 / 可核对
- [ ] 每条判定在 `evidence_map.json` 有 locator 与逐字 quote，判定人可追溯。→ 结果可靠 / 各自贡献可核对
- [ ] 分歧只出现在 `disagreement_list.md`，一致项不混入；清单含「最终决定（待填）」可编辑区。→ 新增能力 / 讨论闭环
- [ ] 换一份适用材料或修订一次判定后重跑，仍能走通且结果一致。→ 结果可靠 / 可复测
- [ ] 空输入目录运行退出码 0，`status=insufficient_evidence`，不抛异常。→ 健壮性
- [ ] 坏 JSON/坏编码被记录到 `errors`/`degradations`，其余材料继续处理。→ 健壮性

评分维度对照（人评）：运行时脚本只客观覆盖「新增能力」（清单 1、5）与「结果可靠」（清单 3、4、6）及健壮性（7、8）；「真实困难」「开发理由」由输入材料与 README 佐证，脚本在 `summary` 给出分歧统计、在 `change_log` 记录流程作为客观依据；「实际使用」「实际改善」须另附合作者批注或共同产物，脚本只写入 `pending_human` 提示，不生成、不伪造（见第 6 节）。

## 6. 降级策略（如实标注，绝不编造）

- 缺文献清单：仍按判定中的编号合并，但标题/摘要留空，`uncertainty` 标注「未发现文献清单」。
- 只有单方记录：`status=partial`，`uncertainty` 标注「缺少另一方记录，无法合并分歧」。
- 无任何可解析材料：`status=insufficient_evidence`，列出缺口，不生成示例答案。
- 缺软件/依赖：本 Skill 仅用 Python 标准库；若 Python 不可用则写最小合法 result.json 并在 `errors` 说明。
- 无法识别的判定词：标 `unknown`，保留原文 quote，不猜成纳入/排除。
- 冲突信息不隐藏：同一文献同一人重复判定时保留后一条并在 `degradations` 记录；来源冲突两处都记。
- 真实使用证据（合作者批注/修订记录）不在输入中时，`uncertainty` 写明「需另附合作者使用证据」，**不伪造使用记录或收益**。

## 7. 边界

本 Skill 只解决「文献筛选合并与分歧解决」这一类任务，不扩展到其他协作场景；没有真实材料时输出「材料不足」而非示例填充。判定词表、文件识别启发式与边角处理见 `references/screening-rules.md`。
