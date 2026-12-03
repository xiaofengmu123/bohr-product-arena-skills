---
name: sci-figure-patch
description: 对科研示意图（SVG/PDF/PNG）执行局部修改并保护连续版本：定位目标图元，按证据（locator+逐字 quote）做最小修改，记录版本链（version_id/parent/sha256/diff）与 change_log，导出并自检。适用于"改标签/改数值/改配色/改方向/增删标注"等局部编辑；不用于整图重绘、统计数值计算、海报美化或论文正文写作。
version: 2.0.0
---

# 科研示意图局部修改与连续版本保护（sci-figure-patch）

## 1. 角色与适用场景

负责「已有图稿 → 定位图元 → 最小局部修改 → 版本链保护 → 合规导出」的完整链路。
核心目标**不是重画**，而是：**改动最小、证据可溯、版本可回退**。

适用：机制图、流程图、结构关系图、图表等已有 SVG 的局部编辑（改标签、改数值、
改配色、改箭头方向、增删标注）。不适用：从零整图重绘、统计计算与统计方法选择、
海报封面版式、论文正文与文献综述。

判定成功看三点可检验标准：① 只改应改处，其余内容与布局字节级保留（diff 最小）；
② 每条修改都有 `locator` + 逐字 `quote` 证据，图元经 `data-evidence-id` 与证据互指；
③ 每次修改写入版本链（v0 原图永不覆盖，v1 记录 parent/sha256/diff），原图可回退。

## 2. 输入契约

运行时固定输入：

- `/input/case.json`：案例标识、编辑任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（原图 SVG/PDF/PNG、论文、数据表）由 case.json 指定，通常在 `/input/` 下。
**必须先读实际文件内容，禁止凭文件名或领域标签脑补基因名、浓度、时间点或单位。**
PDF 无文本层时用 pdftoppm/OCR，并在 sources/uncertainty 标注「OCR 识别，需人工复核」。
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：含 `case_id` 与 case.json 中 `output_contract` 的
全部字段（缺值给 null/[]，不改名、不删未知键），并增补以下标准字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true,
    "editable_text": true, "sha256": "<v1哈希>", "note": "仅局部修改"}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600,
    "height_px": 1000, "dpi": 300, "color_space": "RGB", "tool": "rsvg-convert",
    "ok": true, "note": ""}],
  "versions": [{"version_id": "v0", "parent": null, "role": "original",
    "path": "versions/v0_original/figure.svg", "sha256": "<v0哈希>", "note": ""},
    {"version_id": "v1", "parent": "v0", "role": "modified",
     "path": "versions/v1_modified/figure.svg", "sha256": "<v1哈希>",
     "diff": {"lines_added": 2, "lines_removed": 2}}],
  "provenance": [{"element": "n1-label", "kind": "edit", "evidence_id": "ev_001",
    "source_ref": "paper.pdf", "mapping": "set_text: GeneX -> GeneY",
    "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "edit", "claim": "...",
    "source_ref": "paper.pdf", "locator": {"page": 3, "anchor": "para 2"},
    "quote": "逐字原文", "status": "confirmed", "basis": "text|ocr",
    "edit": {"op": "set_text", "element_id": "n1-label", "before": "GeneX",
             "after": "GeneY"},
    "maps_to": ["n1-label"], "notes": ""}],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf",
               "used_for": ["edit", "value"]}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": [],
              "budget": {"total_seconds": 900, "max_requests": 64}}
}
```

字段语义、edit_spec 格式与匹配规则见 `references/contract-checklist.md` 与
`references/version-protocol.md`。数组为空时必须在对应字段或 `uncertainty` 中说明
原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取定位 | 3–7 min | ≤20 | 原图 + 材料 → discovery.json + evidence_map.json + edit_spec.json |
| 2 修改成版 | 7–12 min | ≤20 | edit_spec.json → 修改 SVG → 版本链 + diff → PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `status=partial/failed` 骨架。
2. **发现与抽取**：`python -B scripts/main.py discover ...` 清点材料、抽取 PDF 文本、
   列出 SVG 图元清单（id/文本/标签计数），写 `/app/work/discovery.json`。随后读实际
   文本，从 case.json 的编辑要求确定每处改动，逐条写 `/app/work/evidence_map.json`
   （locator + 逐字 quote）与 `/app/work/edit_spec.json`（op/element_id/before/after）。
3. **生成修改件**：`python -B scripts/main.py edit --spec /app/work/edit_spec.json ...`。
   只改目标图元，其余字节保留；自动落盘 `versions/v0_original/` 与
   `versions/v1_modified/`，写 `/app/work/edit_report.json`（sha256 + diff）。
4. **导出与自检**：`python -B scripts/main.py export --svg /app/output/figure.svg ...`；
   再 `python -B scripts/main.py validate --result /app/output/result.json ...`。
5. **合并收尾**：`python -B scripts/main.py merge --result ... --evidence ... --spec ...`，
   逐条过 §5 清单，修复方向/数值/图例不一致，补 limitations，置 status。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「已有图稿 → 局部修改 → 导出」，不是整图重画
- [ ] 只改应改处，diff 最小，方向/层级/关系与来源一致（抑制≠激活、上下游不倒置）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例、配色、标记与来源分类和数值逐项一致
- [ ] 覆盖实体、关系、图例、标注、单位、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 改 spec 重跑 edit 即可重出修改件（确定性，无随机布局）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log/versions 如实记录改动与返工轮次

**创新增益（15）**
- [ ] 局部修改方法可说明：id/文本定位 → 字节级最小替换 → 重新解析校验
- [ ] 连续版本保护真实运行：v0 原图、v1 修改件、sha256、unified diff 全部落盘
- [ ] 导出前合规检查（validate）真实运行，evidence 缺 locator/quote 直接报错

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次局部修改
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/缺渲染器时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] edit_spec/evidence_map/版本链规范可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 证据溯源与版本保护规范（本包侧重点）

- `evidence_map` 每条必须含 `locator`（page/section/anchor）与 `quote`（逐字原文），
  且增补 `edit`（op + element_id + before/after）与 `maps_to`（被改图元）；缺任一者
  validate 直接报错。`status` 五态：`confirmed` / `inferred` / `pending_human` /
  `conflict` / `not_reported`。
- 修改器把 `evidence_id` 写成被改图元的 `data-evidence-id`，图元与证据可机器复核；
  `basis="ocr"` 时 sources 标「OCR，需人工复核」。
- 版本链不可省略：v0 原图永不覆盖，v1 记录 parent/sha256/diff；改动多了可继续
  v2/v3 形成链。冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，并在 sources/uncertainty 标注「OCR 识别，需人工复核」。
- 缺字体 → 用 font-discovery 找替代并记录替换；无法嵌入则 export 记 failed+reason。
- 缺渲染器（rsvg-convert/inkscape/magick 均无）→ 保留 SVG 源文件，export_files 记
  failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py discover --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py edit --spec <edit_spec.json> --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py export --svg <out.svg> --out /app/output --work /app/work`
- `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python -B scripts/main.py merge --result /app/output/result.json --evidence <evidence_map.json> --spec <edit_spec.json> --work /app/work`
- `python -B scripts/selftest.py`（交付前自检，退出码 0 为通过）

## 9. 边界

- 不做「通用大而全」的绘图 Skill：本包只做**局部修改 + 版本保护**，整图重绘请用
  生成类 Skill。没有真实材料时输出「材料不足」，而不是示例填充。
- 交付前在非作者环境（不同机器/不同 Python 版本）重跑 selftest。
