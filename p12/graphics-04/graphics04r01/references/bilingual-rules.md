# 文字修正与中英双语排版规则（sci-text-fix-bilingual）

> 本文件规定「怎么改、怎么译、怎么排版」的硬规则与反例。原则：**只改文字，不改
> 科学内容与版面几何**；每条改动可回到逐字原文。

## 1. 文字修正规则

1. **精确引用锁定目标**：先逐字引用当前错误文字定位元素，再给出逐字修正结果。
   改一条只动一条，其余文字、配色、箭头、面板保持原样。
2. **分类归因**：每条修正标注 `issue_kind`（错别字/拼写/单位/命名/基因符号/一致性/
   标点/既有译文质量/缺失标签），并写 `reason`。
3. **基因符号规范化**：`PDL1 → PD-L1`、`celular → cellular` 这类格式与拼写错误必须修，
   但不得把受保护符号"翻译"掉。
4. **单位与数字本地化**：中文单位换标准 SI 缩写（mL、µg、°C），小数/千位分隔符按目标
   语言规则；数值本身不得改动。
5. **不得凭空补文字**：材料未记载的新标签、新数值、新单位一律不写；缺失标
   `not_reported` 或 `pending_human`。

## 2. 双语排版规则

1. **术语对齐**：用领域标准术语，禁止逐字直译。例：`signaling pathway → 信号通路`；
   `apoptosis → 凋亡`；`Western blot` 保留不译。
2. **保护符号不译**：基因名、蛋白质符号、缩写（TP53、AKT、EGFR、PCR、MAPK、IgG、
   mRNA、ELISA、TEM、XRD 等）在译文中原样保留。`protected=true` 时脚本做机器校验。
3. **语序与层级**：主语言在前（中文正文 + Times/Arial 数字；英文版英文在前）；
   双语版第二语言以更小字号、深灰或蓝色置于主语言下方/右侧，不遮挡数据点。
4. **字体降级**：中文优先 Noto Sans CJK SC / Source Han Sans；渲染环境缺中文字体时
   关键标签改用英文在前 + 中文原文入证据映射，并在 `exceptions` 记录替换。
5. **布局锁定**：翻译后标签放不下时只缩小字号，不移动元素、不重排面板；整体画布、
   配色（≤4 色且含义固定）、线型、箭头方向全部保持不变。

## 3. 证据结构（每条结论带 locator + 逐字 quote）

```json
{
  "id": "ev_003",
  "claim_kind": "correction",
  "claim": "Recetor → Receptor (typo)",
  "source_ref": "S1",
  "locator": "source.svg#t1",
  "quote": "Recetor",
  "status": "confirmed",
  "basis": "text",
  "maps_to": ["corr_001"],
  "notes": "拼写错误修正"
}
```

- `locator` 用 `source.svg#element-id` 或 `materials/notes.md#p2` 形式；`quote` 是材料中
  逐字片段，`check` 会去空白后匹配。
- `basis` 取值：`text`（文本层/文本材料）、`ocr`（位图识别，sources 标「需人工复核」）、
  `inferred`（合理推断，notes 写推理链）。
- 同一处冲突写两条并标 `conflict`；不虚构引用、DOI、数值。

## 4. 反例对照

| 错误写法 | 后果 | 正确做法 |
|---|---|---|
| 把整图翻译后重新生成 | 科学内容/布局漂移 | 原位改文字，锁定版面 |
| `TP53 → 肿瘤蛋白53` | 保护符号被译 | 保留 `TP53`，仅译前后文 |
| 改文字不记原文 | 无法复核 | 每条带 `original + quote + locator` |
| 缺中文字体仍出中文标签 | 渲染成空白/方块 | 英文在前 + 中文入证据映射，记降级 |
| 位图不 OCR 直接脑补文字 | 编造 | 标记 OCR 需人工复核，读不出写 `not_reported` |
