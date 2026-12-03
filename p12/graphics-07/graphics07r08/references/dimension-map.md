# 评分维度对齐表（本版本核心）

本 Skill 把题面五个评分维度逐条翻译为「流程步骤 + 可机器复核的检查项」。
`scripts/main.py scorecard` 对真实产物逐项打 `pass / fail / na`，写回
`result.json` 的 `selfcheck`；`selfcheck` 只记录检查结果，不伪造评测分数。

## 1. 五维 → 检查项映射

| 维度 | 权重 | 检查项 id | 检查内容 | 依据产物 |
|-|-|-|-|-|
| D1 实际效果 | 40 | d1_contract | result.json 契约完整 | result.json |
| | | d1_figure | figure.svg 可解析、含面板与比例尺 | figure.svg |
| | | d1_no_fabrication | evidence_map 每条含 locator+quote；µm 仅在标定时标注 | result.json + SVG |
| | | d1_evidence_links | SVG `data-evidence-id` 与 evidence_map 互指 | figure.svg + result.json |
| | | d1_elements | 面板编号/通道标记/比例尺/图题/图例齐全 | figure.svg + spec |
| D2 使用增益 | 25 | d2_redrawable | figure_spec.json 有效可重绘 | figure_spec.json |
| | | d2_editable_svg | SVG 分层（layer-*） | figure.svg |
| | | d2_change_log | change_log 如实记录动作 | result.json |
| D3 创新增益 | 15 | d3_extraction_documented | 抽取方法记录材料与工具探测 | extraction_report.json |
| | | d3_spec_driven | legend/scale 与 panels 同源 | provenance + spec |
| | | d3_validate_ran | validate 真实运行并记录 | change_log |
| D4 可靠体验 | 10 | d4_pipeline_artifacts | work 目录管线产物齐备 | /app/work |
| | | d4_deterministic | 同 spec 重渲染字节一致 | 重渲染比较 |
| | | d4_honest_degradation | 缺口/降级如实标注 | result.json |
| D5 生态贡献 | 10 | d5_frontmatter | SKILL.md frontmatter 齐备 | SKILL.md |
| | | d5_references | references/ 非空 | references/ |
| | | d5_reusable_presets | 配色/图例/比例尺规范可复用 | references/ |

## 2. 流程步骤 → 维度责任

| 步骤 | 子命令 | 服务的维度 |
|-|-|-|
| 落骨架 | scaffold | D4（先落盘合法 partial，异常可处置） |
| 抽取 | extract | D1、D3（材料→实体关系→spec，方法可说明） |
| 成图 | render | D1、D2（分层可编辑 SVG） |
| 导出 | export | D1、D4（导出并逐级降级） |
| 合并 | merge | D1、D2（provenance/sources/evidence 回填） |
| 校验 | validate | D3、D4（契约与产物可打开性） |
| 评分对齐 | scorecard | D1–D5（真实运行并写 selfcheck） |

## 3. 检查结果语义

- `pass`：该检查项对真实产物成立。
- `fail`：不成立，必须在 `uncertainty` / `limitations` / `change_log` 有对应说明。
- `na`：前置条件不满足而跳过（如 spec 缺失时跳过确定性重渲染），不得冒充通过。

`scorecard` 依据 D1 是否存在 `fail`、是否导出 PNG、是否有证据、是否有图，
把 `status` 定为 `complete / partial / failed`；这不是对分数的估算，而是
交付完整度的如实陈述。

## 4. 可复用默认规范

- **配色**：`DEFAULT_PALETTE` 十个高对比色，按面板顺序循环，不依赖随机源；
  面板伪彩必须与通道证据一致，缺证据时用 `#999999` 并标 `unknown`。
- **图例**：与 panels 同源于 `figure_spec.json` 的 `legend` 字段，改一处即重绘。
- **比例尺**：`confirmed` 才标 µm；`inferred`（仅 DPI）标 µm 但须写 limitations；
  `unknown` 只标 `N px (µm unknown)`。整数 µm 长度从 1/2/5/10/20/50/100/200/500/1000
  中选，使像素长度落在面板宽度 15%–55%。
