# 结果契约与自检清单

## 1. result.json 契约

必须产出 `/app/output/result.json`。字段语义：

| 字段 | 含义 |
|-|-|
| `case_id` | 案例标识；缺填 `unknown` |
| `status` | `complete` / `partial` / `failed` / `insufficient_evidence` / `input_error` |
| `primary_outputs` | 主产物（`figure.svg`、`figure.png`） |
| `editable_source_files` | 可编辑源文件（SVG：`layers`、`editable_text`） |
| `export_files` | 导出件（PNG/PDF 及尺寸、dpi、font_check、tool） |
| `provenance` | `element -> evidence_id` 反查 |
| `evidence_map` | 逐条结论：locator + 逐字 quote + status + basis + maps_to |
| `sources` | 用到的来源文件与用途 |
| `uncertainty` | 每个不确定点：item / reason / impact / mitigation |
| `pending_human` | 需人工确认项 |
| `errors` | 运行错误 |
| `degradations` | 降级说明（字体、缺工具等） |
| `change_log` | ISO8601 时间 + action + detail |
| `runtime` | started_at + case_keys |

**output_contract 回填**：`case.json` 中若存在 `output_contract`，其全部键
必须原样回填（缺值给 `null`/`[]`），不改名、不删未知键；本包字段为超集追加。

## 2. 自检清单（交付前逐条勾选）

### 实际效果（对应评分维度 40）
- [ ] 走通「材料 → 抽取 → 成图 → 导出」，不是套模板插画
- [ ] 柱高 = 均值、误差线 = 来源误差、组别与方向逐项一致（不把 SD 当均值）
- [ ] 图中不出现材料中不存在的组名/数值/单位/n/显著性标记
- [ ] 原始重复计数时 SD 为样本标准差（ddof=1），n 为有效列数
- [ ] 图例、坐标、数值标注与数据表逐项一致
- [ ] evidence_map 每条都有 locator 与逐字 quote，可独立复核

### 使用增益（25）
- [ ] 改 spec 重跑 `render` 可重绘（确定性布局，同一输入逐字节一致）
- [ ] SVG 分层可编辑，改标签不整张重画
- [ ] change_log 如实记录步骤与返工，不虚报

### 创新增益（15）
- [ ] 文字/表格 → 实体关系清单的抽取方法可说明（references/plot-grammar.md §3）
- [ ] 数据表驱动图例重绘（legend 与 series 同源）
- [ ] `validate` 真实运行并输出 errors/warnings

### 可靠体验（10）
- [ ] 空输入 / 坏 JSON / 缺字体 / 缺导出器均不崩溃，如实标注
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 前 3 分钟先落盘 partial 骨架，之后只增量改进

### 生态贡献（10）
- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] 数据模型 / 配色 / 图面语法 / 导出预设可复用
- [ ] 沉淀案例经验，不预写正式答案

## 3. 提交前命令（退出码 0 为通过）

```bash
python -B scripts/selftest.py
python -B scripts/main.py --help
```

## 4. 诚实标注原则

- 缺 PDF 文本层 → 用 pdftotext；仍无则 sources 标「无文本层，需人工」。
- 缺字体/渲染器 → 降级并写 degradations + uncertainty，不伪造 PNG/PDF。
- 材料缺失或矛盾 → uncertainty；不确定的实体不画或标「推测」。
- 所有 limitation 写入 uncertainty 与 change_log，不在 result.json 冒充完成。
