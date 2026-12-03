# 输出契约与交付前检查清单

`result.json` 是唯一对外的机器可读交付物，必须同时满足两件事：
① case.json 中 `output_contract` 的全部键原样存在（缺值填 `null`/`[]`）；
② 本包标准字段齐全且与图稿一致。

## 1. result.json 标准字段

| 字段 | 语义 | 空值规则 |
|---|---|---|
| `case_id` | 案例标识，缺失填 `unknown` | 字符串 |
| `status` | `complete/partial/failed/insufficient_evidence/input_error` | 必填 |
| `primary_outputs` | 主产物（figure.svg） | 无则 `[]` |
| `editable_source_files` | 分层可编辑源文件 | 无则 `[]` |
| `export_files` | PNG/PDF 导出件及 `status: ok/failed` | 无则 `[]` |
| `assets` | SVG 外部引用或转换的栅格副本 | 无则 `[]` |
| `panels` | 面板元数据（标签/源图/像素尺寸/通道/比例尺） | 无则 `[]` |
| `scale_bars` | 每条比例尺的 µm、px、来源、状态 | 无则 `[]` |
| `provenance` | 图元 → 证据映射 | 无则 `[]` |
| `evidence_map` | 每条含 `locator` + `quote` | 无则 `[]` |
| `sources` | 实际读取的材料文件 | 无则 `[]` |
| `uncertainty` / `pending_human` | 缺口与需人工项 | 无则 `[]` |
| `errors` / `degradations` | 失败与降级记录 | 无则 `[]` |
| `change_log` | 每次落盘的 ISO 时间 + 动作 | 至少 1 条 |
| `runtime` | 启动时间、case 键、契约键 | 必填 |

数组为空时必须在对应字段给出空数组，并在 `uncertainty` 说明原因，不得静默省略。

## 2. 交付前检查清单（逐条勾选）

**科学正确性（实际效果）**

- [ ] 比例尺 `scale_bar_px = scale_bar_um / pixel_size_um` 成立，单位正确
- [ ] 每个像素尺寸/比例尺数值都能指回材料的逐字 quote 与 locator
- [ ] 图中不出现材料未记载的 µm、nm、像素尺寸、放大倍率
- [ ] 面板顺序、标签、通道标注与材料一致（抑制≠激活、上下游不倒置）
- [ ] 无像素尺寸的面板不画比例尺，并在 `uncertainty` 说明

**可复现与可编辑（使用增益）**

- [ ] 改 `figure_spec.json` 后重跑 `render` 可重绘，比例尺随之更新
- [ ] SVG 分层、文本可编辑，图元带 `data-evidence-id`
- [ ] `change_log` 如实记录 scaffold/extract/render/export/merge 各步

**证据溯源与自动化（创新增益）**

- [ ] 文本描述 → 事实清单的抽取方法可说明（键值对 + JSON 结构双通道）
- [ ] 比例尺由 material 数值驱动，不是写死的模板插图
- [ ] `validate` 真实运行并检查 locator/quote/产物可打开性

**鲁棒性与诚实降级（可靠体验）**

- [ ] 空输入、坏 JSON、缺参数、超大文件均不崩溃且有记录
- [ ] 重复运行同一输入，SVG 逐字节一致
- [ ] 缺导出工具时保留 SVG，`export_files` 记 `failed` + reason，不伪造 PNG/PDF

**可维护与生态（生态贡献）**

- [ ] 说明、依赖（仅标准库）、路径、边界齐全
- [ ] 图面语法与比例尺规则沉淀在 `references/figure-grammar.md`
- [ ] 无预写正式答案、无示例填充

## 3. 通过标准

```bash
python -B scripts/selftest.py   # 退出码 0
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

`validate` 退出码 0 且无 `errors` 为可交付；`warnings` 需在 `uncertainty` 有对应说明。
