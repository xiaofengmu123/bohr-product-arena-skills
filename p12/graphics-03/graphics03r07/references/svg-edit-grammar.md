# SVG 局部编辑语法与最小替换保证

本文件规定 `scripts/main.py edit --plan <edit_plan.json>` 的输入模式与保证，
供 Agent 在运行时构造 `edit_plan.json`。所有编辑都作用于 SVG **原始文本**，
采用「定位 → 文本级替换」，未涉及的字节保持不变，以便 diff 可复核。

## 1. edit_plan 结构

```json
{
  "source": "figure.svg",
  "label": "reviewer-fix-1",
  "edits": [
    {"op": "set_text", "target": {"id": "label-a"}, "value": "Visual Encoder"},
    {"op": "set_attr", "target": {"id": "box-1"}, "attr": "fill", "value": "#2ca02c"},
    {"op": "set_style", "target": {"id": "box-1"}, "style": "stroke", "value": "#000000"},
    {"op": "remove", "target": {"id": "arrow-x"}},
    {"op": "append", "tag": "text", "attrs": {"x": "10", "y": "10"},
     "text": "n=12", "before": "</svg>"}
  ]
}
```

- `source`：相对 `/input/` 的源图路径；只读，绝不覆盖。
- `label`：本轮修改的版本标签，写入 versions.json 与 change_log。
- `edits`：按顺序应用；每条都带 `evidence` 语义（见 §4）后写入 provenance。

## 2. 操作类型

| op | 作用 | 必填字段 |
|---|---|---|
| `set_text` | 替换某文本元素的内容 | `value` |
| `set_attr` | 设置/改写某属性 | `attr`, `value` |
| `set_style` | 增改 `style` 中的单条键值 | `style`（属性名）, `value` |
| `remove` | 删除目标元素 | — |
| `append` | 在指定锚点前插入新元素 | `tag`, `attrs`，`text` 可选 |

## 3. 目标定位（target）

- `{"id": "..."}`：按元素 `id` / `xml:id` / `data-id` 定位（首选，最精确）。
- `{"label": "..."}`：按 `<text>`/`<tspan>` 的合并文本定位，需元素已有 id。
- `{"attr": {"fill": "#ff0000"}}`：按首个匹配的属性定位（仅用于无 id 的兜底）。
- 也可直接写顶层 `"id": "..."`，省略 `target`。

脚本先用 ElementTree 建 id / 文本索引做定位，再回到原文做最小替换；
解析失败会返回 `svg_unparseable` 并停止，不写坏文件。

## 4. 证据溯源（每条编辑都要能指回材料）

构造 `edits` 前，把「为什么改、依据哪段原文」写进 edit 对象：

```json
{
  "op": "set_text", "target": {"id": "label-a"}, "value": "Visual Encoder",
  "source_ref": "paper.pdf", "locator": {"page": 3, "anchor": "para 2"},
  "quote": "…CNN is renamed Visual Encoder…"
}
```

`merge` 阶段会把这些字段并入 result.json 的 `provenance`。没有依据的修改
应写入 `uncertainty`，不得仅凭文件名或领域标签脑补。

## 5. 最小替换保证与限制

- 未命中的目标返回 `target_not_found` / `label_not_found` 等代码并跳过，
  不把整张图重写。
- `set_text` 若目标内含有子元素（如嵌套 `<tspan>`），默认拒绝
  （`nested_content_protected`），需 `"force": true` 才整体替换，防止破坏结构。
- 所有属性值/文本按 XML 规则转义；SVG 命名空间前缀原样保留。
- 仅支持 SVG 的文本级编辑；PNG/PDF 是位图/不可文本编辑格式，若要求局部改
  PNG，先回退到源 SVG，无源 SVG 则在 `uncertainty` 声明「无可编辑源」并标
  `pending_human`，不得伪造可编辑产物。

## 6. 版本保护语义

- 编辑前自动快照上一版到 `versions/vN/`；源输入文件永远只读。
- 每次 `edit` 写当前版到 `/app/output/figure.svg`，并把当前版也登记为快照。
- `versions.json` 记录 `version / time / label / files(sha256) / changes / parent`。
- `diff_stats` 返回 `lines_added / lines_removed / ratio`，用于量化「局部」程度；
  若某轮 `ratio` 异常低（整图重排），说明编辑越过局部边界，应回滚并缩小目标。
