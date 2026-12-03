# 局部修改与版本保护规则（versioning-rules.md）

本文件是 SKILL.md §5 的实现细则，供 Agent 与复核者共用。目标是让「改了什么、
为什么改、改了哪些图元、未改哪些图元」全部机器可核。

## 1. 图元定位（locator）

对既有 SVG 逐图元建立稳定定位，优先级：

1. `#id`：图元有 `id` 属性时用 `#<id>`，最稳定；
2. 结构路径：无 id 时用 `/svg/g[2]/text[1]` 形式（父链 + 同标签序号）；
3. 文本检索：`set_text_contains` 操作按「包含某段原文」定位文本图元，适合无 id 场景。

`scripts/main.py analyze` 输出的 `text_inventory` 就是 (locator + 逐字文本) 清单，
修改前必须先拿到这份清单，禁止凭「大概在左边」猜图元。

## 2. 最小修改判定（diff）

`scripts/main.py diff` 逐图元比较两份 SVG 的 `(标签, 排序后属性, 直接文本)` 三元组：

- `changed`：两版都存在的图元、属性或直接文本被改；
- `added`：新版多出的图元；
- `removed`：旧版有、新版删掉的图元；
- `unchanged`：两版逐字一致的图元数（用于证明未误伤）。

判定「改动最小」的经验阈值：`changed + added + removed ≤ 全图元数 / 2`，且
`changed/added/removed` 中的每个 locator 都能对上一条指令。若一次改动引发大范围
`changed`（例如只改标签却导致 30 个图元变动），说明序列化方式重排了整棵树，
必须回退并改用 `patch`（它保留未改动图元的原字节结构）。

## 3. 版本链（append-only 台账）

- `versions/original.svg`：v0 原件。**只在首次复制，之后任何操作不得覆盖**；
  需要回滚时直接从此文件重新开始。
- `versions/figure.<version>.svg`：每个已提交版本的编辑结果。
- `patches/patch.<version>.json`：该版本的 diff 快照与证据元信息。
- `/app/work/version_ledger.json`：append-only 台账，`entries` 数组按时间累积。
  同名版本重跑只替换该条，其余历史条目保留（幂等）。

每个版本条目（即 result.json 的 `change_log[].detail`）至少包含：
`evidence_id`、`locator`、`quote`（指令逐字原文）、`diff`（四计数）、
`changed_elements`（被改图元 locator 列表）、`files`（编辑件与 patch 的相对路径）。

## 4. 证据状态五态

- `confirmed`：quote 逐字支持本次修改；
- `inferred`：从材料合理推断（notes 写推理链）；
- `pending_human`：需人工确认才能改；
- `conflict`：两条指令/来源矛盾，都记录；
- `not_reported`：材料未记载，用于显式负向核验（例如「图中无浓度标注」）。

每条 `evidence_map` 必须含 `locator` 与 `quote`，缺任一者 validate 报错。

## 5. 诚实边界

- 不确定的图元不改或标「推测」，绝不编造标签/颜色/数值/单位。
- 渲染器缺失、PDF 无文本层、位图不可矢量编辑等限制必须进 `degradations`。
- 不伪造 PNG/PDF、不伪造 diff 数字、不伪造评测分数。
