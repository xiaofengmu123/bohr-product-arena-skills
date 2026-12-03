# 自检清单与确定性契约

交付前在包根目录运行 `python -B scripts/selftest.py`，退出码 0 为通过。以下清单
逐条勾选，与评分维度一一对应；未勾选的项写入 result.json 的 `uncertainty`。

## 1. 实际效果（40）

- [ ] 走通「材料 → figure_spec → SVG → PNG/PDF → check → result.json」，不是套模板
- [ ] 每个实体、关系、方向、层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与数据分类和数值逐项一致（legend 与 elements 同源）
- [ ] 覆盖实体、关系、图例、标注、单位、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都有 locator + 逐字 quote，可独立复核

## 2. 使用增益（25）

- [ ] 改 spec 重跑 `render` 可重绘，无需整张重画
- [ ] 输出可编辑 SVG（分层 `<g>`、`<text>` 非路径），改标签不重画
- [ ] change_log 如实记录人工修改量与返工轮次

## 3. 创新增益（15）

- [ ] 文字描述→实体关系清单的抽取方法可说明（evidence_map 五态 + locator/quote）
- [ ] 数据表驱动图例重绘（legend 与 elements 同源，改一处全联动）
- [ ] 导出前合规检查真实运行（`check` 产出 file_checks，不空转）

## 4. 可靠体验（10）

- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定：同输入两次产物字节一致（见下方确定性契约）
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

## 5. 生态贡献（10）

- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用（figure-grammar.md）
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

## 6. 确定性契约

同一输入两次运行，以下内容必须字节一致：

1. `figure.svg`（内置渲染，无随机数、无墙钟时间）；
2. `figure.png` / `figure.pdf`（`--engine builtin` 时，纯标准库渲染）；
3. `result.json` 在剥离 `runtime.started_at`、`runtime.finished_at`、
   `change_log[].time` 三个墙钟字段后内容一致。

`runtime.build_fingerprint` 是对（evidence_map、figure_spec、sources、
file_checks、case_id）的 SHA-256 前 16 位，锁定科学内容；两次运行该值必须相同。
外部渲染器导出的 PNG/PDF 属于功能升级，记录 `deterministic=false`，不参与确定性
断言；权威可复现产物始终是内置渲染链。

## 7. 自检脚本断言

`scripts/selftest.py` 在临时目录生成【合成】fixture（明确标注 synthetic，不构成
正式答案），跑两遍完整管线并断言：SVG/PNG/PDF 字节一致、result.json 归一化后一致、
build_fingerprint 一致、status=complete，最后清理临时目录。
