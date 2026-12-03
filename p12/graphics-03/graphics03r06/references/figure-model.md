# 中间表示规范：figure_model.json / plan.json / 版本清单

本包的可复核性来自三份结构化中间产物。三者都由脚本生成或校验，任何一份缺失/不可解析时
`validate` 应给出错误而非静默通过。

## 1. figure_model.json（schema `figure-model/1`）

把原图解析成「可机器核对 + 可确定性重渲染」的图元模型，作为后续所有修改与证据的锚点。

```json
{
  "schema": "figure-model/1",
  "kind": "svg | script | raster",
  "source": {"path": "...", "sha256": "...", "bytes": 0},
  "canvas": {"width": 0, "height": 0, "viewBox": "..."},
  "nsmap": {"": "http://www.w3.org/2000/svg", "xlink": "..."},
  "root": {"model_id": "e001", "ns": "...", "tag": "svg", "attrs": [["width", "400"]],
           "text": null, "children": [...], "tail": null},
  "index": [{"model_id": "e002", "tag": "text", "role": "label", "parent": "e001",
             "source_id": "t1", "x": "50", "y": "35", "text": "Control"}],
  "text_map": {"e002": "Control"},
  "relations": [{"model_id": "e004", "kind": "relation", "marker_end": "url(#arrow)"}]
}
```

- `root` 是保留全部属性与文本的 DOM 树，供 `render` 确定性重渲染；`index` 是展平的图元
  索引，供 Agent 定位目标、写 plan.json 的 `target`。
- `role` 取值：`entity / relation / label / axis / legend / decoration / group`。由标签名与
  `marker-end`/`fill` 等启发式推断，Agent 需按实际语义复核并可在 model 中改正（方向：
  激活≠抑制、上下游不倒置、包含≠并列）。
- `text_map` 记录每个带文本节点的 `model_id → 文本`，是图例、标注与数据表逐项一致的核对表。
- 关键图元必须补 `source_ref / locator / quote`（逐字原文）证据；缺证据的图元视为未证实。

三种 `kind` 的处理差异：

| kind | 来源 | 处理方式 |
|-|-|-|
| svg | 既有 SVG 源文件 | 解析为 DOM+index；改字/色/数值走 surgical patch，增删走 render |
| script | .py/.m/.r/.jl/.gnu 等 | 记录语言与源哈希；局部修改作用于脚本文本，产物由 Agent 运行脚本生成，脚本与产物均入版本库 |
| raster | PNG/PDF 等位图 | 记录像素尺寸；无矢量文本层时不硬抠文字，标注重建区域交人工确认 |

## 2. plan.json（schema `edit-plan/1`）

把用户修改请求编译为可审计的编辑操作清单，是「是否越界」的判定基准。

```json
{
  "schema": "edit-plan/1",
  "case_id": "...",
  "intent": "用户请求逐字原文",
  "scope": "local | rebuild",
  "must_preserve": ["未请求的文字/数值/方向/层级/配色/坐标", "原图版式与画布尺寸"],
  "allowed_to_change": [],
  "operations": [
    {"id": "op1", "target": "t1", "field": "text", "before": "Control",
     "after": "Vehicle", "rationale": "标签替换", "evidence_id": "ev1"}
  ],
  "version": {"from": "v1", "to": "v2"}
}
```

`field` 与语义：

| field | 含义 | 走法 |
|-|-|-|
| `text` / `value` / `label` | 替换文本内容 | surgical patch（唯一出现） |
| `attr.<name>` | 替换元素属性值，如 `attr.fill` | surgical patch（按 id 限定到元素） |
| `style.<prop>` | 替换 `style="prop:value"` 内属性 | surgical patch |
| `add` / `remove` | 增删元素 | render（从 model 重渲染） |

判定规则：`scope=local` 时，`operations` 之外的内容一律不得改动；`must_preserve` 列出必须
保持的内容，`allowed_to_change` 列出允许改动的边界。二者之外的修改视为越界。

## 3. 版本清单（schema `version-manifest/1`）

版本保护由 `versions/manifest.json` 实现。每个版本是**完整独立文件**，回滚即复制。

```json
{
  "schema": "version-manifest/1",
  "current": "v2",
  "items": [
    {"version": "v1", "role": "original", "path": "v1_original.svg",
     "sha256": "...", "bytes": 0, "parent": "", "message": "...", "created_at": "..."},
    {"version": "v2", "role": "modified", "path": "v2_modified.svg",
     "sha256": "...", "bytes": 0, "parent": "v1", "message": "...", "created_at": "..."}
  ]
}
```

- `apply` 在任何改动前先把原版快照为 `v1_original.<ext>`，改后快照为 `v2_modified.<ext>`。
- 内容哈希（sha256）用于检测漂移：重复运行同一 plan 应得到相同哈希；哈希变化说明非目标
  内容被改动，应判定本轮失败并保留上一版。
- 回滚：把 `versions/<target>_<role>.<ext>` 复制回主产物 `figure.svg` 并更新 `current`。

## 4. surgical patch 与 render 的取舍

- **优先 surgical patch**：改字、改色、改数值、改样式时直接对源文本做受限替换，未触及的
  字节保持不变，最大化「局部」。替换前用 `before` 在源中的出现次数校验唯一性；多出现时用
  `target`（元素 id）限定到元素内部，仍无法唯一定位则报错，不盲改。
- **render 兜底**：增删元素、重排结构、脚本/位图来源，或 surgical patch 无法唯一定位时，
  从 `figure_model.json` 的 `root` DOM 树确定性重渲染。重渲染会改变原文件排版（但不改变
  语义内容），必须在 change_log 标注「re-render，格式化可能变化」。
