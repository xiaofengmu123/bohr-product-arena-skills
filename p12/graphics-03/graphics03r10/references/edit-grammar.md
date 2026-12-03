# 原子编辑操作语法（edit-grammar）

本包把「局部修改」表达为**编辑计划（edit_plan.json）**，而非整图规格。计划只描述
**改变了什么、依据是什么、必须保护什么**，因此可以增量重放，且未改动内容天然保持。

## 1. edit_plan.json 顶层

```json
{
  "case_id": "case-xxx",
  "message": "本次修改的一句话意图（写入 change_log）",
  "protected": ["boxA", "boxB", "labelB"],
  "ops": [ ... ]
}
```

- `protected`：**必须保持不变**的元素 id 清单（版本保护的白名单）。这些 id 若在
  patch 后发生 changed/removed，会被判为 collateral 并降级为 `partial`。
- `ops`：有序原子操作数组；顺序即执行顺序（后写的操作可覆盖先写的，但应避免）。

## 2. 原子操作类型

### set_text —— 改标签（叶子文本节点）

```json
{"op": "set_text", "target": {"tag": "text", "id": "labelA"},
 "old": "CNN", "value": "Visual Encoder", "evidence": {...}}
```

- `old` 是前置条件：当前文本与 `old` 不一致则拒绝执行（防止在过期假设上改错）。
- 只用于无子元素的叶子节点；`<text>` 内含 `<tspan>` 时改为定位到具体 `tspan`。

### set_attr —— 改属性（配色/坐标/线宽/标记/字号）

```json
{"op": "set_attr", "target": {"tag": "path", "id": "arrow1"},
 "attr": "stroke", "old": "#1f77b4", "value": "#2ca02c", "evidence": {...}}
```

- 若目标元素没有该属性，则插入该属性；`old` 省略时表示「不校验旧值」。

### remove —— 删除局部图元

```json
{"op": "remove", "target": {"tag": "g", "id": "inset-panel"}, "evidence": {...}}
```

### insert_after —— 在目标元素后插入新片段

```json
{"op": "insert_after", "target": {"tag": "g", "id": "axes"},
 "adds_ids": ["newline"], "fragment": "<line id=\"newline\" .../>", "evidence": {...}}
```

- 新增元素**必须带 id** 并写入 `adds_ids`，否则被不变量核对判为 collateral。

### replace_global —— 全局 token 替换（统一风格/配色）

```json
{"op": "replace_global", "scope": "global", "old": "font-size:10",
 "new": "font-size:12", "count": 6, "evidence": {...}}
```

- `scope:"global"` 表示会影响多个未逐条声明的元素；`count` 为期望替换次数（可省略）。
- 全局替换仍会保护 `protected` 清单，且不允许未声明的 removed/added。

## 3. evidence（每条操作必带）

```json
"evidence": {
  "id": "ev1",
  "claim_kind": "label_change",
  "claim": "把标签 CNN 改为 Visual Encoder",
  "source_ref": "case.json",
  "locator": {"section": "task", "field": "task"},
  "quote": "把标签 CNN 改为视觉编码器",
  "status": "confirmed",
  "basis": "text",
  "maps_to": ["labelA"],
  "notes": ""
}
```

- `locator` + `quote` 缺一不可：缺则 `plan` 计入 `ops_missing_evidence`。
- `status` 五态：`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported`。
- `maps_to` 列出该证据对应的图元 id，与 provenance 互指。

## 4. 不变量核对（版本保护的核心）

patch 后引擎比较 before/after 的元素摘要（tag、直接文本、关键属性），判定：

| 元素状态 | 判定为 collateral 的条件 |
|---|---|
| changed | 在 `protected` 中；或非全局计划下不在 `targets` 中 |
| removed | 在 `protected` 中；或不在 `targets` 中 |
| added | 无 id；或 id 不在 `targets`（adds_ids）中 |

出现 collateral 时：SVG 仍落盘并提交版本（不隐藏），但 status 降为 `partial`，并把
collateral 详情写入 `degradations` 与 `uncertainty`。要撤销，用 `rollback --version` 检出父版本。

## 5. 版本链

- `v000`：只读原始基线；此后每次 patch 提交 `v001`、`v002` …。
- 每个版本：`work/versions/vNNN/figure.svg` 快照 + `journal.json` 条目（parent、ops、
  证据 id、sha256、message）+ `work/diffs/<parent>-<vNNN>.diff` 统一 diff。
- `rollback` 只检出到工作副本，不自动提交，由调用方决定是否以新版本记录该回滚。
