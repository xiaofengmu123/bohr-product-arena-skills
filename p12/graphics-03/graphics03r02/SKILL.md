---
name: sci-figure-version-editor
description: 对科研 SVG 图稿做定点局部修改（patch 而非整图重绘），并以版本链（version_history + change_log + 逐版本 sha256/diff）保护连续版本。适用于“只改一处标签/颜色/数值/图例，且要保留可回退历史版本”的绘图任务；不用于从零生成统计图、海报美化或论文正文写作。
version: 2.0.0
---

# 科研图稿·局部修改与连续版本保护

## 1. 角色与何时使用

负责「已有图稿 → 定点局部修改 → 版本化交付」的完整链路：定位要改的元素，只 patch
该元素（文本/属性/增删子节点），整图其余部分保持语义不变；每一次修改都生成新版本
并记录 sha256、parent、touched_ids 与逐元素 diff，原始输入不可变。适用：科研 SVG
示意图/机制图/图表的标签、配色、图例、标注、单位、子图编号的局部修改与多版本保护。

不适用：从零绘制统计图、统计数值计算与统计方法选择、海报封面版式、论文正文写作。
判定成功不看美观，只看五点可检验标准：① 改动局部（只碰目标元素，其余逐项不变）；
② 每个版本可回退、可 diff、可机器复核；③ 版本链完整且无覆盖原始输入；④ 交付物
含可编辑源文件与真实导出件（缺失则如实标注）；⑤ result.json 回填题目 output_contract
全部字段，不静默省略。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、修改请求、材料文件路径、输出约束（`output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（SVG/PNG/JPG/PDF 图稿）由 case.json 指定或散落在 `/input/` 下。**必须先读
实际文件内容与修改请求，禁止仅凭文件名脑补标签、基因名、浓度、时间点或单位。**
扫描用 `discover_inputs`，不假设固定文件名/键名；文本按 utf-8-sig 容错；单文件 >2MB
跳过并记录。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：先回填题目 `output_contract` 全部字段（缺值给
`null`/`[]`，不改名、不删未知键），再增补本包的版本保护强化字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.v1.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.v1.svg", "kind": "svg", "version": "v1"}],
  "export_files": [{"path": "figure.png", "format": "png", "tool": "rsvg-convert"}],
  "version_history": [
    {"version": "v1", "path": "figure.v1.svg", "sha256": "<hex>",
     "parent": "v0", "role": "edited", "touched_ids": ["label-a"],
     "untouched_count": 3}
  ],
  "provenance": [{"element": "label-a", "kind": "patch", "op": "set_text",
                  "old": "Wild type", "new": "Mutant", "confirmed": true}],
  "sources": [{"ref": "figure.svg", "path": "/input/figure.svg",
               "used_for": "局部修改基底（baseline）"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "local_patch", "version": "v1",
                  "touched_ids": ["label-a"], "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与 patch 语法见 `references/patch-dsl.md` 与
`references/contract-checklist.md`。各数组为空时必须在对应字段或 `uncertainty` 中
说明原因，不得静默省略。导出失败的文件只写 `degradations`，不写进 `export_files`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段都不等收尾才写文件。**前 3 分钟
内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 盘点 | 3–7 min | ≤20 | 实际图稿 → baseline.json + 元素库存 + patch_spec.json |
| 2 定点修改/导出 | 7–12 min | ≤20 | patch_spec.json → figure.vN.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架，再继续。
2. **盘点基线**：`python scripts/main.py inspect ...`。发现图稿，复制为不可变
   baseline，计算 sha256 与元素库存（id/text/attrs），栅格图包成 SVG 画布。
3. **读图并写 patch**：读实际 SVG 与修改请求，把“改哪里、改成什么”写成
   `/app/work/patch_spec.json`（ops 列表，见 references/patch-dsl.md）。
4. **定点应用**：`python scripts/main.py apply --spec /app/work/patch_spec.json ...`。
   产出 `figure.vN.svg`（版本化）与 `figure.svg`（当前指针），写版本状态。
5. **导出与自检**：`python scripts/main.py export --svg ...`；再
   `python scripts/main.py validate --result ... --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py merge --result ... --patch-report ...`，
   把版本历史/改动/导出记录合入 result.json，置 status，补 limitations。

重复运行幂等：同一输入同一 patch 产出同一 v1；同一会话连续修改依次 v2、v3……

## 5. 局部修改与版本保护规范（本包侧重点）

- **定点不重绘**：一切改动通过 `patch_spec.json` 的 ops 表达（set_text / set_attr /
  add_child / remove），按 id / data-evidence-id / tag / 文本匹配目标元素。未匹配到
  元素时跳过该 op 并写 warning，不抛异常、不整图重画。
- **可寻址性**：`ensure_ids` 给无 id 元素补确定性 id（e0, e1, …），使局部修改可定位；
  补 id 不改任何可见内容。
- **局部性证明**：apply 前后做逐元素 diff，记录 changed / added / removed /
  untouched_count；untouched_count 高而 touched_ids 收敛到目标，即证明是局部修改。
- **版本不可变**：原始输入只读，复制到 work/baseline 作为 v0；每次编辑产出新版本，
  根元素写回 `data-version`/`data-edited-at` 实现文件内溯源；version_history 记录
  sha256、parent、touched_ids，可回退、可 diff。
- **诚实溯源**：provenance 每条对应一个被改元素，记录 op、old、new；不虚构引用、
  DOI、数值；缺失写 pending_human 或 uncertainty。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「读图 → 定点 patch → 版本化导出」，不是套模板插画
- [ ] 只改目标元素，其余实体/关系/方向/层级与来源逐项一致
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例、配色、标记与数据分类逐项一致；改动处与修改请求一致
- [ ] 版本链完整：v0 baseline 不变，vN 有 sha256/parent/touched_ids/diff
- [ ] provenance/change_log 每条可定位到被改元素，可独立复核

**使用增益（25）**
- [ ] 改 patch_spec 重跑 apply 即可得到新版本，不重画整图
- [ ] 输出可编辑 SVG，改标签不整张重画；version_history 可回退
- [ ] change_log 如实记录修改量与返工轮次

**创新增益（15）**
- [ ] 局部修改方法可说明（§5：定点 patch + 可寻址 id + 逐元素 diff）
- [ ] 版本保护真实运行（sha256 + parent + diff 由脚本计算，非手写）
- [ ] validate 真实运行，失败导出件只进 degradations

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次局部修改并保留版本
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] patch DSL / 版本链 / 导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 SVG（仅 PNG/JPG）→ 包成 SVG 画布做叠加修改，sources 标「栅格叠加，非矢量重绘」。
- 缺 PDF 文本层/PDF 基底 → 记录 `needs_conversion`，写 uncertainty，不伪造 SVG。
- 缺渲染器 → 保留 SVG 源文件，export_files 置空、degradations 记 reason，
  status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的标签/数值不改或标「推测」。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py inspect --input /input --out /app/output --work /app/work`
- `python scripts/main.py apply --spec <patch_spec.json> --input /input --out /app/output --work /app/work`
- `python scripts/main.py export --svg <in.svg> --out /app/output --work /app/work`
- `python scripts/main.py validate --result <result.json> --output-dir /app/output`
- `python scripts/main.py merge --result <result.json> --patch-report <patch_report.json> --work /app/work`
- `python scripts/selftest.py`（自检，退出码 0 为通过）

实现：`scripts/main.py`（调度）、`scripts/core_impl.py`（逻辑）、`scripts/selftest.py`。
规范：`references/patch-dsl.md`、`references/contract-checklist.md`。
