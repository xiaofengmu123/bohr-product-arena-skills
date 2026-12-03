# 方法说明：版式还原与证据规则

本文件是 `sci-pdf-contract-reader` 的算法与证据约定，供 Agent 在阶段 1–2 使用，也供他人复核方法本身。所有脚本只依赖 Python 标准库，路径相对调用。

## 1. 文本块归一化（blocks.jsonl）

Agent 用 pdf-text-tool 逐页提取文本与 bbox 后，转成一行一块的 JSONL：

```json
{"page":1,"x0":72.0,"top":90.0,"x1":250.0,"bottom":105.0,"text":"1. Introduction"}
```

坐标约定：原点在页左上，y 向下，`top < bottom`。若工具给出 bottom-origin 坐标（`top > bottom`），`layout.py` 自动交换两值；也接受 `y0/y1` 作为 `top/bottom` 别名。扫描件或无文字层页面，先用 pdf-render-tool 渲染、再用 ocr-tool 识别，块中加 `"source":"ocr"`，同一页面内不要混用 pdf 与 ocr 来源（避免重复块）。

## 2. 阅读顺序还原

`layout.py` 的执行顺序固定、无随机成分：

1. **页几何**：按各页块的右边界与下边界中位数估计页宽页高。
2. **页眉页脚分离**：位于页高前 8% 或后 6% 带内的块，若同一归一化文本在 ≥2 页出现，或匹配纯页码模式，标记为 `margin`，不混入正文，单独写入 `structure.headers_footers`。
3. **列识别**：忽略全宽块后，按块水平中心做一维聚类，相邻中心间距超过页宽 20% 视为列分界，得到列数。
4. **排序**：每页先按「列号（0 为全宽）→ top → x0」排序；列号按内容区均分页宽映射。全宽块（宽 ≥ 页宽 85%）不参与列聚类、按 y 插入，用于标题、跨栏图表与跨栏表格。
5. 每块生成 `locator`（见下节），正文输出到 `full_text.md`（每行 `locator + TAB + 原文`）。

确定性保证：块按 `(page, top, x0)` 稳定排序，JSON 输出 `sort_keys=True`，同一输入重复运行结果一致（时间戳由 bootstrap 管理，布局本身不产生时间戳）。

## 3. locator 方案

- 正文块：`p{page}.col{n}.b{idx}`，n 为列号（`full` 表示全宽），idx 为该页排序后的块序号。
- 页眉页脚：`p{page}.margin`。
- 表格：`p{page}.t{table_id}`；单元格如能定位到行列为 `p{page}.t{id}.r{row}c{col}`。
- 公式：`p{page}.eq{formula_id}`；图表题注：`p{page}.fig{id}` / `p{page}.t{id}`。

locator 是「回到原文」的最小指针；它与 `quote`（逐字原文）一起构成证据锚点，二者缺一不可。

## 4. 结构元素判定（启发式，可按案例微调）

- **标题**：编号（`1.` / `2.3.`）开头、或摘要/引言/方法/结果/讨论/结论/参考文献等关键词开头、或短且全大写，或块高 ≥14pt；满足任一强特征即判 `heading`，写入 `structure.sections`。
- **表格**：含 `|` 分隔、或 2+ 空格切分出 ≥4 个单元格、或连续多组数值对齐；判 `table`，`_split_cells` 按 2+ 空格切分。跨页续表：相邻页出现相同表头行时，在 `report.md` 注明续表关系，不强行合并错位行。
- **公式**：块中心接近页中线（±25% 页宽）且含公式符号（`= ∑ ∫ ∂ ^ _ { }` 等）、希腊字母，或行尾带 `(编号)`；判 `formula`，编号单独抽取。
- **图表题注**：`Fig(ure)/Table/图/表 + 编号` 开头；判 `caption` 并归类 figure/table。

这些是**结构识别**而非含义理解，符号保真优先（上下标、希腊字母原样保留），不做语义推断。启发式阈值是默认值，遇到特殊版式可在一个案例内调整并写进 `degradations` 说明，但**不得**跨案例保留未经说明的规则改动。

## 5. 证据与四态规则

- `reported`：字段有值，且至少一条 `locator + 逐字 quote`；quote 必须与材料原文逐字一致，不得改写或补全。
- `not_reported`：材料未提及该字段，写入 `uncertainty.not_reported`，值留 `null`。
- `source_conflict`：同一字段两处来源不一致时，**两处都记录**（≥2 条 quote），值取双方并写明分歧，不静默择一。
- `extraction_failed`：提取器或 OCR 读不出（如扫描模糊、乱码字体），写入 `uncertainty.low_confidence` 与 `limitations`，不猜值。
- `pending`：骨架初始态，最终交付前每个字段必须离开 `pending` 态（verify 会对 `pending` 以外的三态做结构检查）。

## 6. 诚实性与边界

- 不编造数值、引用、DOI 或缺失软件状态；缺软件写 `limitations=missing_software`，用 pdf-text-tool 可用部分降级为 `partial`。
- 单文件 >2MB 跳过并在 `degradations` 记录；加密 PDF、扫描件、图片型表格、乱码字体分别写 `limitations` 并列入 `pending_human`。
- 反复出现的「看起来像全文」而非结构化输出的写法在本 Skill 中被禁止：正文必须带 locator，表格必须带行列/单元格归属，读不出的部分必须显式标注。
