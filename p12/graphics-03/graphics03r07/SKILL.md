---
name: sci-figure-patch
description: 对科研图（SVG/PDF/PNG）执行"局部修改 + 连续版本保护"：定位并只改受影响元素、其余字节不变、每轮编辑前自动快照版本并写 change_log，交付可编辑源文件与合规导出件。用于修字、改色、移标、删元素、加标注等局部编辑与版本回溯；不用于整图重绘、统计数值计算或海报美化。
version: 1.0.0
---

# 科研图局部修改与连续版本保护（sci-figure-patch）

## 1. 角色与适用场景

负责「已有图件 → 局部修改 → 版本受保护的交付件」链路。核心判定标准：
① 只改受影响元素，未涉及区域的图元、坐标、方向、颜色、文本字节级保持不变；
② 原图永不覆盖，每轮编辑产生可回溯的版本快照与 change_log；③ 交付物同时含
可编辑源文件与真实导出件。适用：修标签/数值、改配色、移动或删除局部图元、
追加标注、按审稿意见微调；不适用：整图重绘、数据重新统计、海报美化、正文写作。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料/源图路径、输出约束（`output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。

源图（`.svg`/`.pdf`/`.png`/`.eps`）由 `case.json` 或 `/input/` 子目录指定。
**必须先读实际文件内容**，禁止仅凭文件名或领域标签脑补图元、颜色、数值、单位。
SVG 读原文，PNG/PDF 只作参考位图；无源 SVG 的位图修改不伪造可编辑产物。
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：回填题目 `output_contract` 全部字段
（`case_id`、`editable_source_files`、`export_files`、`provenance`、`sources`
等，缺值给 `null`/`[]`，不改名不删键），并增补本包字段：

```json
{
  "case_id": "缺失填 unknown",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "tool": "rsvg-convert", "status": "ok", "note": ""}
  ],
  "provenance": [
    {"element": "label-a", "kind": "edit", "op": "set_text",
     "source_ref": "paper.pdf", "version": "v1", "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim": "...", "source_ref": "paper.pdf",
     "locator": {"page": 3, "anchor": "para 2"}, "quote": "逐字原文",
     "status": "confirmed", "maps_to": ["label-a"]}
  ],
  "sources": [{"ref": "figure.svg", "path": "/input/figure.svg", "used_for": "待修改原图"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与编辑语法见 `references/contract-checklist.md` 与
`references/svg-edit-grammar.md`。各数组为空时必须在对应字段或 `uncertainty`
说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段都不等收尾才写文件；
**前 3 分钟内必须落盘一版 `result.json`（status=partial），之后只做增量改进**。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 定位 | 3–7 min | ≤20 | 源图 + 修改要求 → edit_plan.json + evidence_map + sources |
| 2 局部编辑 | 7–12 min | ≤20 | edit_plan.json → 局部改 SVG → 快照 → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本均从 Skill 根目录用相对路径调用，只依赖标准库）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `partial/failed` 骨架，不留下不完整产物。
2. **定位目标**：`python scripts/main.py discover ...` 建立 SVG 的 id/文本索引，
   写 `/app/work/discovery.json`。逐条确认要改什么、改到什么值，每条写
   `locator + 逐字 quote`，构成 `/app/work/edit_plan.json`（语法见
   `references/svg-edit-grammar.md`）。
3. **局部编辑**：`python scripts/main.py edit --plan /app/work/edit_plan.json ...`。
   脚本只做文本级最小替换，自动快照上一版并写 `/app/work/edit_report.json`
   （含 diff 统计）；未命中目标会返回错误码并跳过，不重写整图。
4. **导出**：`python scripts/main.py export --svg /app/output/figure.svg ...`。
5. **合并校验**：`python scripts/main.py merge --result ... --plan ...`；
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
   逐条过 §5 清单，修复字段/方向/图例不一致，补 `uncertainty`，置 `status`。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「源图 → 局部编辑 → 版本快照 → 导出」，非套模板整图插画
- [ ] 只改目标元素：未涉及的文本/颜色/坐标/方向/层级与来源一致且字节不变
- [ ] 图中不出现材料中不存在的图元、数值、单位、基因名
- [ ] 改色/改标签后与数据表分类、图例逐项一致
- [ ] diff 报告证明修改是局部（`ratio` 接近 1、仅目标行变化）
- [ ] provenance/evidence_map 每条可定位到来源并附逐字 quote

**版本保护（25）**
- [ ] 原输入文件只读，`versions/` 中保留每轮快照与 `versions.json`
- [ ] change_log 如实记录每轮修改量、目标与返工轮次
- [ ] 可回溯：任意一版能独立复核并回退

**创新增益（15）**
- [ ] 定位方法可说明：ElementTree 建索引 → 原文最小替换（§4、references）
- [ ] diff 统计真实运行，量化「局部」边界，异常低 ratio 触发回滚
- [ ] validate 真实运行，校验契约与产物可打开性

**鲁棒性（10）**
- [ ] 空输入目录 → 退出码 0，写 `insufficient_evidence`，不抛异常
- [ ] 坏 JSON / 坏编码 / 超大文件 → 记录到 errors/degradations，继续处理其余材料
- [ ] 缺参数 → 缺省指向 `/input`、`/app/output`、`/app/work`

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] edit_plan 语法、导出预设、版本清单可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 降级与诚实标注

- 空输入/坏 JSON/坏编码 → 捕获并写 `degradations`，`status=insufficient_evidence` 或 `input_error`。
- 单文件 > 2 MB → 跳过并记 warning；PNG/PDF 位图无源 SVG → 标 `pending_human`，不伪造可编辑文件。
- 缺导出工具（rsvg-convert/inkscape/magick/chromium 均无）→ 保留 SVG 源文件，
  `export_files` 记 `status=failed + reason`，写入 `uncertainty`，不伪造 PNG/PDF。
- 缺字体 → 记录替换或 `font_check=none`；SVG 文本仍为可编辑文本，不栅格化冒充。
- 材料缺失或矛盾 → 写 `uncertainty`；不确定的图元不画或标「推测」，绝不编造。
- 所有 limitations 写入 `uncertainty` 与 `change_log`；不伪造评测分数与运行结果。

## 7. 脚本

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py discover --input /input --out /app/output --work /app/work`
- `python scripts/main.py edit --plan <edit_plan.json> --input /input --out /app/output --work /app/work`
- `python scripts/main.py export --svg <in.svg> --out /app/output --work /app/work`
- `python scripts/main.py merge --result /app/output/result.json --plan <edit_plan.json> --work /app/work`
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python -B scripts/selftest.py`

实现层 `scripts/core.py`；所有脚本仅用 Python 标准库，路径用相对路径。
