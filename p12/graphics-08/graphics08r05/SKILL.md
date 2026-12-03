---
name: errorbar-sample-counter
description: 从生物实验材料（数据表、文字、图片）抽取分组均值、误差（SD/SEM/CI/range）与样本量 n，生成带误差线与 n 标注的可编辑分层 SVG，并导出真实 PNG/PDF；每条数值结论带 locator 与逐字 quote，result.json 逐键对齐 case.json 的 output_contract 并维护确定性 change_log。适用于样本计数与误差线图；不用于统计方法选型、机制通路图或论文正文写作。
version: 1.0.0
---

# 生物实验样本计数与误差线（errorbar-sample-counter）

## 1. 角色与何时使用

负责「实验材料 → 误差线图稿 → 可编辑源 + 导出件 + result.json」的完整链路：抽取分组
均值、误差值与样本计数 n，按图形语法布局柱/点与带端帽的误差线，标注 n=，交付分层可
编辑 SVG 与可打开的 PNG/PDF，并把每一条数值结论溯源到材料逐字片段。

适用：条形/点状均值误差图、样本计数标注、误差类型（SD/SEM/CI/range）记录与图例一致
性检查。不适用：统计检验选型与显著性计算、机制图/通路图、海报美化、论文正文写作。

判定成功看三点可检验标准：① 图中每个分组、误差、n、单位都能追溯到材料（locator +
逐字 quote）；② 图例/配色/坐标与所依据数据逐项一致，改 draft.json 重跑 build 即重绘；
③ 交付物同时含可编辑 SVG、真实 PNG/PDF 与契约完整的 result.json。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、输出约束 `output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（CSV/TSV/表格/Markdown 等）由 `case.json` 指定路径或直接位于 `/input/` 下。
**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补分组名、均值、误差、n、单位。**
PDF/图片分别用 pdftotext/OCR 预处理后落盘文本再抽取，并如实标注识别来源。工作目录
`/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**以 `case.json.output_contract` 为准逐键回填**
（dict 或 list 两种形态都支持），不改名、不删未知键、缺值给 `null`/`[]`；缺失时用
graphics 产物型七字段兜底：`case_id`、`status`、`editable_source`、`export_artifact`、
`content_map`、`compliance_checks`、`exceptions`。另加统一信封字段：`sources`、
`uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`。

字段语义见 `references/contract_notes.md`。关键约定：

- `editable_source`：`{path, format:"svg", editable:true, layers[], text_count, sha256}`；
  也以 `editable_source_files`（数组）别名输出，兼容不同命名。
- `export_artifact`：`{png:{path,width,height,dpi,engine}, pdf:{path,pages,vector,engine}}`；
  同时以 `export_files`（数组）别名输出。
- `content_map`：分组/误差线/样本计数/图例逐条 `id` 与溯源；`id` 与 SVG 元素 id 一一对应。
- `evidence_map`/`provenance`：每条含 `source_id + locator + quote`，quote 必须在材料中命中。
- `change_log`：**确定性** `{seq, stage, action, detail}`；墙钟时间只进 `runtime.change_times`，
  保证同一输入两次运行除 runtime 外逐字节一致。

## 4. 执行流程与预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段都不等收尾才写文件；
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → init + partial result.json |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → show 读原文 → draft.json + evidence/uncertainty |
| 2 成图导出 | 7–12 min | ≤20 | draft.json → check → build → SVG/PNG/PDF + result.json |
| 3 复核收尾 | 12–15 min | ≤16 | selfcheck → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py init`。读 `/input/case.json`，建立材料索引，写
   `/app/work/index.json`、`/app/work/draft.skeleton.json` 与 partial 版 result.json。
   读不到 case.json 也要先写 `status=input_error` 骨架，退出码恒 0。
2. **读材料定数据**：`python scripts/main.py show`（可 `--source S2` 单看）打印带
   locator 的原文；分组名、均值、误差、n、单位逐字复制进 `/app/work/draft.json`。
3. **机械校验**：`python scripts/main.py check`。校验分组 id 唯一、mean 数值、error≥0、
   n 为正整数、quote 命中材料；FAIL 为 0 再 build。
4. **成图导出**：`python scripts/main.py build`。渲染 `figure.svg`（分层、`<text>`、
   误差线端帽、n= 标注）并导出 `figure.png`/`figure.pdf`，回填输出契约写 result.json。
5. **复核收尾**：`python scripts/main.py selfcheck`，逐条过 §5 清单，修复后重跑 build。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→draft.json→SVG/PNG/PDF→result.json」，不是套模板插画
- [ ] 每个分组、均值、误差方向、n 与来源一致（误差线上下界=mean±error）
- [ ] 图中不出现材料中不存在的分组名/数值/单位/样本量
- [ ] 图例/配色/坐标轴与数据逐项一致；误差类型（SD/SEM/CI/range）与图面编码一致
- [ ] 覆盖标题、坐标轴、单位、误差线端帽、n=、分组标签等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，quote 可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘：改 draft.json 重跑 build，布局与数值同步更新
- [ ] 输出可编辑 SVG：`<text>` 保留、`<g id="layer-*">` 分层，改标签不整张重画
- [ ] change_log 如实记录阶段、动作与结果，返工轮次可追溯

**创新增益（15）**
- [ ] 文字/表格→分组均值/误差/n 清单的抽取方法可说明（§4 与 references/contract_notes.md）
- [ ] 数据表驱动图例与柱高重绘：bar/legend 与 groups 同源
- [ ] 导出前合规检查真实运行：`selfcheck` 校验契约键、SVG↔content_map、PNG/PDF 魔数

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图；`python -B scripts/selftest.py` 退出码 0
- [ ] 重复运行稳定产出，异常可识别可处置；空输入/坏 JSON 均退出码 0 且 result.json 合法
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖（仅 Python 标准库）、路径、边界与维护信息齐全
- [ ] 误差线图模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（selftest 用合成数据，不预写正式答案）

## 6. 降级策略（诚实标注，不编造）

- 缺 case.json / 坏 JSON → `status=input_error`，`errors` 记录解析原因，退出码 0。
- 缺材料文本层 → 先 pdftotext/OCR 落盘再抽取；无法 OCR 时 `sources` 标「需人工复核」。
- 缺工作稿 → build 产出合法占位 SVG/PNG/PDF，`status=partial`，`exceptions` 说明缺口。
- 纯标准库渲染 → PNG 为光栅、PDF 为文本兜底，写入 `exceptions`；有平台渲染工具时优先调用并落盘。
- 输出目录不可写 → 依次兜底到 `work/output_fallback`、`./skill_output`，并记 `degradations`。
- 材料矛盾/缺失 → 写 `uncertainty`；不确定的数值不画或标「推测」，绝不编造均值/误差/n/单位。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不得在 result.json 冒充完成。

## 7. 脚本与参考

- `scripts/main.py`：入口（init/show/check/build/selfcheck），薄调度，实现见 `scripts/core.py`。
- `scripts/selftest.py`：端到端自检（主路径/兜底/空输入/坏 JSON/两次运行一致性），退出码 0 为通过。
- `references/contract_notes.md`：契约字段细节、误差线图面规范、一致性检查。
- `references/selftest.md`：本地冒烟步骤与提交前清理清单。

交付前运行：`python -B scripts/selftest.py`（退出码 0 为通过）。全部脚本只用 Python 标准库。
