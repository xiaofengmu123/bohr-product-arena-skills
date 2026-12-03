# 局部修改与连续版本保护规范（patch-and-version）

## 1. base + patch：局部修改的最小单元

`figure_spec.json` 中，当 `base.path` 指向既有 SVG 时，渲染器不重画，只在 base 原文上执行 `patches` 定向操作。目标：**未命中的部分逐字节保留**，只有被 patch 指向的元素发生变化。

```json
{
  "base": {"path": "base.svg", "kind": "svg"},
  "patches": [
    {"op": "set-text", "selector": "t1", "text": "AMP", "evidence_id": "ev_001"},
    {"op": "set-fill", "selector": "t1", "value": "#ff0000", "evidence_id": "ev_001"},
    {"op": "set-attr", "selector": "r1", "name": "width", "value": "40", "evidence_id": "ev_001"},
    {"op": "delete", "selector": "t2", "tag": "text", "evidence_id": "ev_002"},
    {"op": "append", "selector": "g1", "tag": "g", "svg": "<rect .../>", "evidence_id": "ev_003"}
  ]
}
```

## 2. patch 操作与选择器

| op | 作用 | 必填参数 |
|-|-|-|
| `set-text` | 替换文本内容 | `selector`、`text`；默认 `tag=text` |
| `set-attr` | 增/改属性 | `selector`、`name`、`value` |
| `set-fill` / `set-stroke` | 改 fill/stroke | `selector`、`value` |
| `delete` | 删除元素 | `selector`、`tag` |
| `append` | 在 group 内追加片段 | `selector`、`svg`；默认 `tag=g` |
| `insert-after` | 在元素后插入 | `selector`、`svg`、`tag` |

- 选择器优先用元素 `id`（如 `t1`）；文本选择器用 `text=原文字`。
- 每个 patch 都应带 `evidence_id`，与 evidence_map 互指。
- 未命中的 patch 写 `errors`/`degradations`，绝不静默忽略。

## 3. 何时退回从零生成

以下情况渲染器退回 `generate_svg`（按 spec 确定性生成），并在 uncertainty 记录原因：

- `base` 未提供，或 `base.path` 指向的文件不存在/不可读；
- base 文件不含 `<svg`，不是有效 SVG。

`generate_svg` 保证确定性：相同 spec 两次运行字节一致；实体按拓扑层级左→右、层内纵向排布；关系区分激活（实线箭头）、抑制（红色虚线 + T 形端）、其他（实线箭头）。

## 4. 连续版本保护

- 每次 `merge` 使 `runtime.version` 递增（从上一版 +1）。
- 终版产物快照进 `/app/output/version_history/vNNNN/`，含 result.json、figure.svg、figure_spec.json、evidence_map.json 与 `manifest.json`（每文件 sha256 + 字节数）。
- `change_log` 只追加；`versions` 每版记 `figure_sha256` 与对前版的 `diff 行 +n -m`。
- 回滚：从 `version_history/vNNNN/` 恢复文件；禁止用「整图重画」冒充「未改动」。

## 5. 局部修改的机器可复核

- 校验「未触碰字节保留」：selftest 中 patch 前在 base 放一个唯一注释（如 `<!--KEEP-THIS-COMMENT-->`），patch 后该注释必须仍在，且被改文本 `ATP` 必须不在输出中。
- 校验「证据互指」：SVG 元素写 `data-evidence-id` / `data-source-ref`；validate 核对 provenance 引用的 evidence_id 已登记。
