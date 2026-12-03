# 鲁棒性处置矩阵（本版侧重点）

本文件列出异常场景、处置方式与结果落点。核心原则：**任何异常都不崩溃，且如实标注，
不编造**。所有异常证据写入 `errors` / `degradations` / `uncertainty` 三处之一。

| 场景 | 识别方式 | 处置 | 结果落点 |
|-|-|-|-|
| 空输入目录 | `discover_inputs` 无文件 | 退出码 0，写合法 `failed` 骨架 | `uncertainty` |
| `case.json` 缺失 | 未发现 case 文件 | `case_id=unknown`，继续处理其余材料 | `uncertainty` |
| `case.json` 坏 JSON | `load_json_safe` 返回错误 | 记错误，仍写骨架，不抛异常 | `errors` |
| 坏编码（非 UTF-8） | `read_text_safe` 三级降级 | utf-8-sig → utf-8 → latin-1 | `degradations` |
| 缺参数 | argparse 缺省值 | `--input=/input --out=/app/output --work=/app/work` | — |
| 未知参数 | argparse 解析失败 | 退出码 2（可识别），不崩溃 | — |
| 单文件 > 20MB | `discover_inputs` 大小检查 | 跳过该文件，继续其余材料 | `degradations` |
| 文本 > 4MB / JSON > 8MB | `*_safe` 上限 | 跳过读取，返回错误说明 | `errors` |
| PDF 无文本层 | `extract_pdf_text` 返回空 | 提示 `pdftoppm`/OCR，标注识别来源 | `sources.note` |
| 缺 pdftotext | `run_cmd` 返回 -1 | 记工具缺失，标记需 OCR | `degradations` |
| 缺 rsvg-convert | 工具链探测 | 依次 inkscape → cairosvg → 标准库兜底 | `export_files.tool` |
| 缺全部导出工具 | 工具链全失败 | 纯标准库生成真实 PNG/PDF，标注局限 | `export_files.note` |
| CJK 文本无法栅格化 | 兜底字体仅 ASCII | PDF 近似为 `?`、PNG 画占位方框，SVG 保留全文 | `export_files.note` |
| 渲染/导出失败 | 子进程非零退出 | 保留 SVG，export 记 failed+reason，不伪造 | `export_files.status` |
| 写盘失败 | `save_json` 捕获 OSError | 降级到最小合法产物，进程不崩 | stderr + `errors` |
| 材料缺失/矛盾 | 人工核对 | 写 `uncertainty`；不确定实体不画或标「推测」 | `uncertainty` |
| 重复运行 | 确定性布局、无随机 | 同一输入两次产出字节一致 | — |

## 降级顺序（导出工具链）

1. `rsvg-convert`（PNG 300dpi + PDF）
2. `inkscape`（PNG + PDF）
3. `cairosvg`（可选 Python 依赖）
4. 纯标准库兜底：最小矢量 PDF（Helvetica）+ 最小位图 PNG（内置 5x7 点阵）

兜底件是**真实可打开**的产物，而非占位文件；其局限（CJK 近似、无字体嵌入）如实写入
`export_files.note` 与 `file_checks`，不得冒充完整导出。

## 诚实标注的底线

- 不虚构引用、DOI、数值、基因名、浓度、时间点、单位。
- 不伪造评测分数与运行结果；`status` 与实际完成度一致。
- 空数组必须在对应字段写 `[]` 并在 `uncertainty` 说明原因，不得静默省略。
