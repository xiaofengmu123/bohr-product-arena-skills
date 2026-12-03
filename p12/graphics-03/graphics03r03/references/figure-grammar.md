# 图面语法与确定性渲染规范（figure-grammar）

本文件规定本 Skill 产出的 SVG 图面结构、命名、颜色、图例与溯源的机器可复核约定。
它是 `scripts/main.py render` 与 `scripts/main.py patch` 的共同语法依据；图面元素
与 `result.json` 的 `provenance` / `evidence_map` 通过 `data-evidence-id` 互指。

## 1. 分层结构（可编辑前提）

SVG 根元素固定携带：

```xml
<svg xmlns="http://www.w3.org/2000/svg"
     width="…" height="…" viewBox="0 0 … …"
     data-skill="sci-figure-patcher"
     data-version="…"
     data-deterministic="true">
```

按图层分组，图层 id 固定、顺序固定（背景 → 边 → 节点 → 图例 → 标注 → 标题）：

| 图层 id | 内容 | data-layer |
|-|-|-|
| `layer-background` | 画布底 `rect#bg` | background |
| `layer-edges` | 关系路径 + 箭头 marker | edges |
| `layer-nodes` | 实体方框 + 标签 | nodes |
| `layer-legend` | 图例 swatch + 文字 | legend |
| `layer-annotations` | 补充说明文字 | annotations |
| `layer-title` | 图题 | title |

分层使“改标签不整张重画”成立：修改只落在目标图层/目标元素，其余图层字节不变。

## 2. 元素命名与 ID

- 实体节点：`n1`、`n2`…（按 label 字典序稳定编号；同一内容同一序号）。
- 节点子元素：`n1-box`（矩形）、`n1-label`（文本）。
- 关系边：`e1`、`e2`…；边标签 `e1-label`。
- 图例项：`lg1`、`lg2`…；swatch `lg1-swatch`、文字 `lg1-label`。
- 标注：`an1`、`an2`…。
- ID 只含 `[A-Za-z0-9._-]`，不得有空格或中文；中文只进 `label` 文本。

补丁按 ID 定点命中：`{"id": "n2-label", "kind": "text", "old": "Gene B",
"new": "Gene C"}` 只替换 `n2-label` 的文本节点，不动 `n1-label` 与路径。

## 3. 溯源属性（evidence interlink）

每个承载科学结论的图元必须写两个属性：

- `data-evidence-id`：指向 `evidence_map[].id`；
- `data-source-ref`：指向 `sources[].ref`（如 `paper.pdf`）。

机器复核时可扫描 SVG 中出现的全部 `data-evidence-id`，与 `evidence_map` 的 id
集合比对，缺失即视为溯源缺口。`basis="ocr"` 的证据，其对应 `sources[]` 必须标注
“OCR 识别，需人工复核”。

## 4. 颜色与图例同源

- 实体 `fill` 取自 `PALETTE`（按 kind），或由 `figure_spec.json` 显式指定。
- 图例 `swatch` 必须与对应 kind 的实体 `fill` 相同，禁止手写不一致色值。
- 关系线色/箭头/线型取自 `EDGE_STYLES`：

| kind | 颜色 | 箭头 | 线型 | 语义 |
|-|-|-|-|-|
| activation | #2CA02C | 实心三角 | solid | 激活/促进 |
| inhibition | #D62728 | T 形 bar | solid | 抑制/阻断 |
| binding | #8C564B | 无 | dashed | 结合 |
| phosphorylation | #E377C2 | 三角 | dotted | 磷酸化 |
| causal | #17BECF | 三角 | solid | 因果 |

方向只允许“源 → 靶”，由 `source`/`target` 决定；不得把抑制画成激活、不得倒置。

## 5. 确定性布局

- 不使用随机数；节点位置由 `_grid_positions(n, width, height)` 按 `cols=ceil(sqrt(n))`
  网格、自左上至右下确定。
- 节点按 `id` 字典序排序后取位；同一 spec 两次 render 得到逐字节一致的 SVG。
- 文字颜色由 `fill` 亮度纯函数决定（亮度 >150 用黑字，否则白字）。
- 若改数据后需重绘，只改 `figure_spec.json` 再 `render`，布局随之确定性更新。

## 6. 局部修改语法（patches.json）

```json
{
  "base": "base.svg",
  "output": "figure.v2.svg",
  "patches": [
    {"id": "n2-label", "kind": "text", "old": "Gene B", "new": "Gene C",
     "evidence_id": "ev_003", "source_ref": "case.json", "note": "改标签"},
    {"id": "n1-box", "kind": "attr", "attr": "fill", "value": "#4C72B0"},
    {"id": "e1", "kind": "style", "prop": "stroke-width", "value": "3"}
  ]
}
```

- `kind=text`：替换目标元素文本节点（自动 XML 转义）。
- `kind=attr`：替换/新增目标元素属性值。
- `kind=style`：替换/新增目标元素 `style` 内单条属性。
- `old` 可选；给出则核对，不一致记 `mismatch` 但仍按新值应用。
- 输出路径不得与 `base` 相同（版本保护）；缺省用 `base` 推导 `figure.v2.svg`。

## 7. 连续版本保护

- 原文件只读；每次修改写新版本：`figure.svg → figure.v2.svg → figure.v3.svg`。
- `result.json.version_history` 记录父子关系与输入输出文件。
- `change_log` 逐条记录动作与修改量（不写墙钟时间，见 SKILL.md §7）。
