# 文字修正与中英双语排版规则

本文件是 `figure_spec.json` 填写与 `render` 渲染的规范依据。改字与双语都要回到证据，不得脑补。

## 1. 改字类型（fix_kind）

| fix_kind | 含义 | 判定与证据要求 |
|-|-|-|
| `none` | 无错，仅需双语 | 原文与材料一致，仍需给 quote 佐证「无错」 |
| `typo` | 拼写/错别字 | 用材料正确写法逐字 quote 替换 |
| `term` | 术语错或逐字直译 | 用领域惯用名；quote 给出标准术语出处 |
| `unit` | 单位错/格式错 | 数值不变只改单位；缺单位证据则 `pending_human` |
| `number` | 数值错 | 需强证据（原文+材料两处一致）；否则 `pending_human` |
| `gene_symbol` | 基因/蛋白符号被翻译或改错 | 符号两端不变，斜体/大小写按来源 |
| `mojibake` | 乱码/编码损坏 | 记录损坏字节来源，修正值须有依据 |
| `punct` | 全半角、标点、连字符 | 遵循目标期刊规范 |
| `translation` | 翻译错 | 中英语义一致，术语按惯用名 |
| `missing` | 漏字/漏标签 | 补齐后给出证据；无证据标 `pending_human` |

## 2. 双语布局规则

- **主次语言**：默认 `zh_first`（中文在上、英文在下），由 spec 的 `order` 决定；主语言字号继承原图，副语言 `secondary_font_scale`（默认 0.8）。
- **对齐与间距**：副行用 `<tspan dy>` 相对位移（`line_gap` 默认 1.25 倍字号），x 对齐主行，`text-anchor` 继承源图。
- **不变的符号**：基因/蛋白符号（TP53、BRCA1、AKT）、化学式、缩写（PCR、IgG、DNA）在 zh/en 两端保持一致，不翻译、不改大小写。
- **数字与单位**：数字用半角阿拉伯数字，数值 zh/en 两端一致；单位按期刊规范（如 `μmol/L` 不写成 `umol/L`）。
- **术语**：用领域惯用名而非逐字直译（如 Western blot 不译作「西方印迹」）。
- **长文本处理**：双语后超宽时先缩副行字号，仍放不下则保持原位并写 `uncertainty`（注明「可能裁切，需人工复核」），不擅自移动图元。

## 3. 字体栈与缺字

默认字体栈：`Noto Sans CJK SC, Source Han Sans SC, WenQuanYi Micro Hei, Microsoft YaHei, SimHei, PingFang SC, Arial, sans-serif`。
`discover_fonts()` 检查常见 CJK 字体文件；缺失时记录替换或 `font_check="none"`，并在 uncertainty 说明导出件可能缺字形。

## 4. 证据回写（data-* 属性）

渲染器把每个文本元素回写：`data-role`、`data-fix-kind`、`data-status`、`data-evidence-id`、`data-source-ref`。复核时可用：
`data-evidence-id` 反查 `evidence_map`，比对 quote 与 claim，验证改字有据。

## 5. 确定性

无随机数；`render` 仅依赖 spec 与源 SVG，同一 spec 两次运行输出一致。改数据/改标签只改 spec 重跑 render，不整图重画。
