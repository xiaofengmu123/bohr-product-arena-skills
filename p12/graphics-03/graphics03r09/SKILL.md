---
name: sci-figure-patch
description: 对科研示意图（SVG/PDF/PNG）执行可复核的局部修改并做连续版本保护：按 element_id 定位目标图元，做跨度级最小修改（改标签/数值/配色/增删标注），记录证据（locator+逐字 quote）、版本链（v0 永不覆盖，vN 追加 sha256/diff）与 change_log，支持回滚，并导出 PNG/PDF 与自检。适用于已有图稿的局部编辑；不用于整图重绘、统计计算、海报美化或论文正文写作。
version: 3.0.0
---

# 科研示意图局部修改与连续版本保护（sci-figure-patch）

## 1. 角色与何时使用

负责「已有图稿 → 定位图元 → 最小局部修改 → 版本保护 → 合规导出」链路。核心目标不是
重画，而是**改动最小、证据可溯、版本可回退**。适用：机制图、流程图、图表等已有 SVG
的改标签、改数值、改配色、改方向、增删标注。不适用：从零整图重绘、统计方法选择、海报
版式、论文正文。

成功看三点可检验标准：① 只改应改处，其余内容与布局字节级保留（unified diff 最小）；
② 每条修改都有 `locator` + 逐字 `quote`，图元经 `data-evidence-id` 与证据互指；
③ v0 原图永不覆盖，每次修改追加 `vN`（parent/sha256/diff），可回滚到任意历史版本。

## 2. 输入契约

运行时固定输入：

- `/input/case.json`：案例标识、修改请求、材料路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料（原图 SVG/PDF/PNG、论文、数据表）由 case.json 指定，通常在 `/input/` 下。**必须先
读实际文件内容，禁止凭文件名或领域标签脑补标签、数值、方向、单位**；PDF 无文本层时用 `pdftotext`/OCR 并在 sources 标注。工作目录 `/app/work/`，产物写 `/app/output/`。

## 3. 输出契约

必须产出 `/app/output/result.json`：含 `case_id`（缺失填 `unknown`）与 case.json 中
`output_contract` 的**全部字段**（缺值按类型给 `""`/`[]`/`{}`/`null`/`false`，不改名、
不删未知键），并增补：

```json
{
  "case_id": "unknown", "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "sha256": "", "note": "仅局部修改"}],
  "export_files": [{"path": "figure.png", "format": "png", "tool": "rsvg-convert", "ok": true}],
  "versions": [{"version_id": "v1", "parent": "v0", "role": "modified", "path": "versions/v1_modified/figure.svg", "sha256": "", "diff": {"lines_added": 1, "lines_removed": 1}}],
  "provenance": [{"element": "n1-label", "kind": "edit", "evidence_id": "ev_001", "source_ref": "paper.pdf", "mapping": "set_text: GeneX -> GeneY", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "edit", "claim": "", "source_ref": "paper.pdf", "locator": {"page": 3, "anchor": "para 2"}, "quote": "逐字原文", "status": "confirmed", "basis": "text|ocr", "edit": {"op": "set_text", "element_id": "n1-label", "before": "GeneX", "after": "GeneY"}, "maps_to": ["n1-label"], "notes": ""}],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "used_for": ["edit"]}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "edit", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "output_contract": {}, "budget": {"total_seconds": 900, "max_requests": 64}}
}
```

字段语义、edit_spec 格式、版本链规则与交付检查见 `references/contract-checklist.md`。
数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；**前 3 分钟内必须先落盘一版
`result.json`（status=partial），之后只做增量改进**。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 定位抽取 | 3–7 min | ≤20 | 原图 + 材料 → discovery.json + evidence_map.json + edit_spec.json |
| 2 修改保版 | 7–12 min | ≤20 | edit_spec.json → 修改 SVG → 版本链 + diff → PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `status=partial/failed` 骨架。
2. **发现抽取**：`python -B scripts/main.py discover ...` 清点材料、抽 PDF 文本、列 SVG
   图元清单（id/文本/计数），写 `/app/work/discovery.json`。随后读实际文本，按 case.json
   修改请求逐条确认实体、方向、数值、单位、图例，写 `evidence_map.json` 与 `edit_spec.json`。
3. **生成修改件**：`python -B scripts/main.py edit --spec /app/work/edit_spec.json ...`。
   只改目标图元，其余字节保留；落盘 `versions/v0_original/` 与 `versions/vN_modified/`，
   写 `/app/work/edit_report.json`（sha256 + diff + manifest）。
4. **导出与自检**：`python -B scripts/main.py export --svg /app/output/figure.svg ...`；
   再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python -B scripts/main.py merge --result ... --evidence ... --spec ...`，
   逐条过 §5 清单，修复方向/数值/图例不一致，补 limitations，置 status。
6. **回退（可选）**：`python -B scripts/main.py rollback --version vN --name figure.svg ...`。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「已有图稿 → 局部修改 → 导出」，不是整图重画
- [ ] 只改应改处，diff 最小，方向/层级/关系与来源一致（抑制≠激活、上下游不倒置）
- [ ] 图中不出现材料中不存在的标签/数值/时间点/单位
- [ ] 图例、配色、标记与来源分类和数值逐项一致
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 改 edit_spec 重跑 edit 即可重出修改件（确定性，无随机布局）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log/versions 如实记录改动与返工轮次

**创新增益（15）**
- [ ] 局部修改方法可说明：id 定位 → 跨度级最小替换 → 重新解析校验
- [ ] 连续版本保护真实运行：v0 原图、vN 修改件、sha256、diff、manifest 全落盘，可回滚
- [ ] 导出前合规检查（validate）真实运行，evidence 缺 locator/quote 直接报错

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次局部修改与回滚
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/缺渲染器时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] edit_spec/evidence_map/版本链规范可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 降级与诚实标注

- 缺 PDF 文本层 → `pdftotext`/OCR，并在 sources/uncertainty 标注「OCR 识别，需人工复核」。
- 缺字体 → 找替代并记录替换；无法嵌入则 export 记 failed+reason。
- 缺渲染器（rsvg-convert/inkscape/magick 均无）→ 保留 SVG 源文件，export_files 记
  failed+reason，status=partial，**不伪造 PNG/PDF**。
- 材料缺失或矛盾 → 写 uncertainty/pending_human；不确定的标签/数值/单位不画或标「推测」。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造
  评测分数与运行结果。

## 7. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 探测调用）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py discover --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py edit --spec <edit_spec.json> --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py export --svg <out.svg> --out /app/output --work /app/work`
- `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python -B scripts/main.py merge --result /app/output/result.json --evidence <evidence_map.json> --spec <edit_spec.json> --work /app/work`
- `python -B scripts/main.py rollback --version <vN> --name figure.svg --out /app/output --work /app/work`
- `python -B scripts/selftest.py`（交付前自检）

## 8. 边界

本包只做**局部修改 + 版本保护**，不做通用大而全的绘图 Skill；整图重绘请用生成类 Skill。
没有真实材料时输出「材料不足」，而不是示例填充。交付前在非作者环境重跑 selftest。
