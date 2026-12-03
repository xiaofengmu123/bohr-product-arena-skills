---
name: arrow-relayout-lean
description: 科研关系图箭头校正与版面重排：从来源图（DOT/Mermaid/GraphML/JSON/SVG）与文字材料抽取实体与关系，按证据校正箭头方向与类型（激活/抑制/结合/包含），确定性重排并导出可编辑 SVG 与 PNG/PDF，产出带 locator 与逐字 quote 的可溯源 result.json。本包取舍是「精简与可读」：5 个文件、脚本仅标准库、单一 spec.md 收敛规范。用于机制图/通路图/流程图的关系校正与重排；不用于统计数值计算、海报美化或论文正文写作。
version: 3.0.0
---

# 关系图箭头校正与版面重排（arrow-relayout-lean）

## 1. 角色与何时使用

负责「来源材料 + 待校图 → 校正箭头 → 重排版面 → 合规导出」全链路。输入是一张
关系图（箭头方向/类型可能有错、版面拥挤）与说明真实关系的文字材料；本包抽取
实体与关系、逐条对照证据校正箭头、用确定性算法重排，交付可编辑 SVG 源文件与
导出件，并写可复核的 result.json。成功只看三点可检验标准：① 每个实体、关系、
箭头方向与类型都能追溯到材料逐字片段；② 图例/配色/端点标记与关系类型逐项一致；
③ 同一输入两次运行产物一致，`selftest.py` 通过。不适用：统计计算、海报美化、
论文正文。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`（若有）。
- `/input/task.md`：题目总体要求与评分维度。
- 材料由 case.json 指定或散落在 `/input/`：来源图（DOT/Mermaid/GraphML/JSON/SVG）
  与文字材料（MD/TXT/PDF）。

**先发现、后假设**：扫描 `/input` 而非假设固定文件名/键名；文本按 `utf-8-sig`
读并容错 BOM/坏编码/坏 JSON；单文件超 2MB 跳过并记录；PDF 无文本层时用
pdftoppm/OCR 并标注「需人工复核」。工作目录 `/app/work/`，最终产物写
`/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填**题目 `output_contract` 的全部字段
（缺失给 `null`，不改名、不删除），并增补 `case_id`、`status`、`primary_outputs`、
`editable_source_files`、`export_files`、`provenance`、`evidence_map`、`sources`、
`uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`。
字段语义、图面语法、逐条清单见 `references/spec.md`。空数组不得静默省略，必须在
对应字段或 `uncertainty` 说明原因。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段不等收尾才写文件。**前 3
分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取校正 | 3–7 min | ≤20 | 材料 → evidence_map.json + figure_spec.json + sources/uncertainty 增量 |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json |

步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `status=partial/failed` 骨架。
2. **抽取校正**：`python scripts/main.py extract ...` 发现材料、抽取 PDF 文本、解析
   来源图（自动识别 DOT/Mermaid/GraphML/JSON/SVG），从文字抽取关系断言（显式箭头
   优先、动词启发式兜底，带 locator + 逐字 quote），对照断言校正箭头方向/类型，
   写 `/app/work/evidence_map.json` 与 `/app/work/figure_spec.json`。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --input /input --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json`，
   逐条过自检清单，修复不一致，补 limits，置 status。

也可一步完成：`python scripts/main.py run --input /input --out /app/output --work /app/work`
（内部顺序执行 scaffold→extract→render→export→merge→validate，单步失败不中断）。

## 5. 箭头校正与证据溯源

- 关系五类：`activation`（实心三角）、`inhibition`（T 形平头）、`binding`（无箭头）、
  `contains`（源端空心菱形）、`undefined`（虚线）。校正铁律见 `references/spec.md`。
- 每个关键结论/数值/图元指回材料逐字片段；`evidence_map` 每条必含 `locator` 与
  `quote`，缺任一 `validate` 报错。
- 被校正边保留 `original`（原 source/target/type）并加 `data-corrected="true"`，
  写入 change_log；证据不足标 `inferred` 或 `not_reported`，不臆造基因名/浓度/
  时间点/单位。冲突信息不隐藏，不虚构引用、DOI、数值。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→图→校正→重排→导出」，非套模板插画
- [ ] 每个实体、关系、箭头方向/类型与来源一致（抑制≠激活、方向不倒置）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与关系类型逐项一致
- [ ] 覆盖实体、关系、图例、标注、溯源属性等必要图面元素
- [ ] provenance/evidence_map 每条能定位到来源（locator + 逐字 quote）

**使用增益（25）**
- [ ] 改 spec 重跑 `render` 能重绘（数据/标签驱动）
- [ ] 输出可编辑 SVG，标签为 text、改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字→实体关系清单的抽取方法可说明（显式箭头优先 + 动词启发式 + basis 标注）
- [ ] 图例与关系类型同源（legend 由 graph 类型驱动）
- [ ] `validate` 真实运行并拦截缺字段/缺产物

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定、同输入两次产物一致（确定性）
- [ ] 缺数据/缺字体/导出失败如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 箭头规范/版面规则/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 7. 降级与诚实标注

- 缺 PDF 文本层 → OCR/pdftoppm，sources 标「OCR 识别，需人工复核」。
- 缺字体 → font-discovery 找替代并记录；无法嵌入则 font_check="none" 写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 `failed`+原因，status=partial，
  不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定实体不画或标「推测」，绝不编造。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成。

## 8. 脚本与边界

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py {scaffold|extract|render|export|merge|validate|run} ...`
- `python -B scripts/selftest.py`（交付前必须运行，退出码 0 为通过）
- `python -B scripts/main.py --help`（退出码 0）

实现见 `scripts/core.py`；规范与清单见 `references/spec.md`。一个 Skill 只解决
「关系图箭头校正 + 版面重排」一类任务；无真实材料时输出「材料不足」，不填充示例
数据；交付前在非作者环境跑一遍 `selftest.py`。
