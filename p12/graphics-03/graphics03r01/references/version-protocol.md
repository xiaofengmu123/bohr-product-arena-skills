# edit_spec、证据映射与连续版本保护协议

本文件定义 `scripts/main.py edit` 的输入 `edit_spec.json`、`evidence_map.json` 的
推荐写法，以及版本链、匹配与降级规则。目的是让不同 Agent 产出的修改可复用、可复核。

## 1. edit_spec.json（编辑规格）

```json
{
  "source": "input/fig2.svg",
  "source_ref": "fig2.svg",
  "output_name": "figure.svg",
  "edits": [
    {"op": "set_text", "element_id": "n1-label", "new": "GeneY",
     "evidence_id": "ev_001"},
    {"op": "replace_text", "element_id": "dose-label", "old": "50", "new": "75",
     "evidence_id": "ev_002"},
    {"op": "set_attr", "element_id": "n1-rect", "attr": "fill",
     "new": "#ff0000", "evidence_id": "ev_003"},
    {"op": "remove_element", "element_id": "stale-annotation",
     "evidence_id": "ev_004"}
  ]
}
```

- `source`：待修改 SVG 的相对/绝对路径；缺省取材料中第一个 `.svg`。
- `output_name`：主产物文件名（默认取源文件名）。
- 每条 edit 必须有 `evidence_id`，指向 evidence_map 中的 `id`，否则不写入
  `data-evidence-id` 也不计入 provenance。

### 支持的操作

| op | 作用 | 必填参数 |
|-|-|-|
| `set_text` | 整段替换 `<text>/<tspan>` 文本内容 | `element_id`（或 `match_text`）+ `new` |
| `replace_text` | 在文本内容内替换子串（如 "50"→"75"） | `element_id`/`match_text` + `old` + `new` |
| `set_attr` | 改元素属性（如 fill/stroke） | `element_id` + `attr` + `new` |
| `remove_element` | 删除元素及其闭合标签 | `element_id` |

### 匹配规则

1. 优先按 `element_id` 精确匹配（id 唯一）。
2. 无 id 命中时按 `match_text` 匹配：先取**叶子文本节点**（不含子标签），再放宽到
   含子标签的文本；命中数 ≠1 时报错，不猜。
3. `set_attr` 属性不存在时在元素末尾**追加**该属性，XML 属性顺序无关紧要。

## 2. evidence_map.json（证据映射，本包强化点）

每条修改都要有对应证据条目，结构与 `SKILL.md` §3 一致，额外细化点：

- `edit.op / element_id / before / after`：把「结论」落到「具体图元改动」，机器可复核。
- `maps_to`：被改图元 id 列表，与 SVG 中的 `data-evidence-id` 一一对应。
- `locator`：结构化定位（page/section/anchor）；`quote`：逐字原文，不得改写。
- `basis`：`text`（文本层）或 `ocr`（OCR 识别）；后者必须在 sources 标
  「OCR 识别，需人工复核」。

写证据时先 `discover` 拿到 SVG 图元清单（id/文本），再按 case.json 的编辑要求逐条
落证据；每改一个图元至少一条证据，证据缺失就先写 pending_human。

## 3. 连续版本保护协议

`edit` 子命令自动落盘并保证：

1. **v0 原图永不覆盖**：源 SVG 复制到 `/app/output/versions/v0_original/<name>`。
2. **v1 修改件**：写入 `/app/output/<name>`，同时复制到
   `/app/output/versions/v1_modified/<name>`。
3. **可机器比对**：`edit_report.json` 记录 v0/v1 的 sha256 与 unified diff
   （`+`/`-` 行数、字节数）。
4. **链式扩展**：如需二次修改，把 v1 作为新 source 再跑 `edit`，在 result.json 的
   `versions` 追加 v2（parent=v1），change_log 追加记录，形成 v0→v1→v2 链。
5. **回退**：任何时候取 `versions/v0_original/<name>` 即为原图；diff 即为完整改动集。

## 4. 降级与失败语义

| 场景 | 行为 |
|-|-|
| 找不到源 SVG | `edit` 退出码 2，`ok:false`，不产出伪文件 |
| 某条 edit 匹配到 0 或 >1 个图元 | 该条记入 `errors`，退出码 3，不落盘修改件 |
| 修改后 SVG 不可解析 | 退出码 3，保留 v0，不写 v1 |
| 缺渲染器 | `export_files` 记 `ok:false` + reason，status=partial，不伪造 PNG/PDF |
| 缺文本层 | sources 标 OCR，evidence `basis=ocr`，写入 uncertainty |
| 材料矛盾/缺失 | 写 uncertainty 或 pending_human，不编造数值 |

所有失败都要在 result.json 的 `errors/degradations/uncertainty` 中留痕，change_log
如实记录返工轮次，不冒充完成。
