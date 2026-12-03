# patch_dsl.md — 定点局部修改语法与局部性证明

本包用 `patch_spec.json` 描述“改哪里、改成什么”。apply 只按目标元素 patch，整图其余
部分保持语义不变；局部性由逐元素 diff 证明，而非肉眼判断。

## 1. patch_spec.json 结构

```json
{
  "svg": "可选，指定源 SVG 绝对路径；缺省用 /app/work/current.svg 或 baseline",
  "ensure_ids": true,
  "ops": [
    {"op": "set_text",   "selector": {"id": "label-a"}, "text": "Mutant"},
    {"op": "set_attr",   "selector": {"id": "dot1"}, "attr": "fill", "value": "#d62728"},
    {"op": "add_child",  "selector": {"id": "legend"},
     "element": "<g id=\"lg-new\"><text x=\"0\" y=\"0\">New</text></g>"},
    {"op": "remove",     "selector": {"tag": "text", "text": "obsolete"}}
  ],
  "notes": "人类可读的修改说明，写入 change_log.detail"
}
```

## 2. op 语义

| op | 作用 | 必需字段 | 说明 |
|-|-|-|-|
| set_text | 替换元素可见文本 | selector, text | 清空 tspan/text 子节点后写单个文本节点 |
| set_attr | 改属性（fill/stroke/width/…） | selector, attr, value | value 转字符串 |
| add_child | 向父元素追加子元素 | selector, element | element 为合法 SVG 片段，深拷贝后追加 |
| remove | 删除匹配元素 | selector | 无父节点则跳过并 warning |

## 3. selector 匹配（AND 语义）

所有给定条件必须同时满足，任一条件不满足则跳过该元素：

- `id`：`el.get("id")` 精确相等；
- `evidence_id` / `data_evidence_id`：匹配 `data-evidence-id`（兼容证据溯源图稿）；
- `tag`：局部标签名（不含命名空间前缀），如 `text`、`g`、`circle`；
- `text`：元素的全部 itertext 拼接后**包含**该字符串（子串匹配）。

未匹配到任何元素时，该 op 记入 warnings 并跳过，不抛异常、不回退整体。

## 4. 可寻址 id（ensure_ids）

SVG 常有无 id 元素，导致定点修改无法定位。`ensure_ids: true` 时，apply 对 defs/
metadata/clipPath/mask/gradient/filter/marker/style 之外的所有无 id 元素，按文档序
确定性赋予 `e0, e1, …`。同一输入重复运行得到相同 id；补 id 不改变任何可见内容。
被补 id 的映射（id → XPath 路径）写入 patch_report 的 `id_mapping`，供复核。

## 5. 局部性证明

apply 前后分别生成元素库存（id → tag/text/attrs），diff 输出四类：

- `changed`：id 相同但 text 或 attrs 变化的元素；
- `added` / `removed`：新增 / 删除的元素 id；
- `untouched_count`：既未变化也未增删的已寻址元素数量。

判定标准：`touched_ids`（实际改动的元素）应收敛于 ops 的 selector 目标；
`untouched_count` 应远大于 changed 数量。两者共同证明“局部修改而非整图重绘”。

## 6. 版本链

- v0 = 原始输入（work/baseline 只读副本），不进入产物目录、不修改。
- 每次 apply 产出 `figure.vN.svg`（N 从 1 递增）与 `figure.svg`（当前指针）。
- 版本记录：`version / path / sha256 / parent / role / touched_ids / untouched_count`。
- 根元素写回 `data-skill / data-version / data-edited-at`，文件内可溯源。
- 同一会话连续 apply 得 v2、v3……；全新 work 目录重跑同输入得确定性 v1（幂等）。
