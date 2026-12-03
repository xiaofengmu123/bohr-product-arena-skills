# 交付前自检清单（battery-plot）

交付前逐条勾选，并运行 `python -B scripts/selftest.py`（退出码 0 为通过）。
清单与评分维度一一对应；未勾选的项必须写进 `result.json` 的
`uncertainty` / `pending_human` / `degradations`，不得静默省略。

## 实际效果（40 分）

- [ ] 走通「材料 → 解析 → figure_spec → SVG → 导出」，不是套模板插画
- [ ] 图族判定正确：GCD 有 Branch 分组，cycle 图双 Y 且 CE 不换算，rate 有阶段
- [ ] 每个系列的方向、数值与源数据逐点一致（放电曲线下降、CE 上升等不倒置）
- [ ] 图中不出现材料中不存在的样品名 / 圈数 / 容量 / 效率 / 单位
- [ ] 轴标题与数据列语义一致（Specific capacity 不带成 mAh，fraction 不写 %）
- [ ] 图例项、配色、标记与 series 同源（改 series 自动改图例）
- [ ] `evidence_map` 每条有 locator + 逐字 quote，可独立复核

## 使用增益（25 分）

- [ ] 改数据后重跑 `render` 可重绘（spec 与 SVG 分离）
- [ ] 输出可编辑 SVG：文字、曲线、图例均为独立 `<g>`，改标签不整张重画
- [ ] `change_log` 如实记录 scaffold / merge 及各轮改动
- [ ] `sources` / `provenance` 能把图元指回源文件与数据行

## 创新增益（15 分）

- [ ] 文字描述 → 表头语义 → 图族判定的抽取方法可说明（见 input-schema.md）
- [ ] 图例、坐标轴、曲线全部由同一 figure_spec 驱动，无二次手写
- [ ] `validate` 真实运行：解析 SVG、读 PNG 头、查 result.json 必填字段

## 可靠体验（10 分）

- [ ] `python scripts/main.py --help` 退出 0；`run` 一键可复现
- [ ] 同一输入两次运行产出一致（无随机、固定配色与布局）
- [ ] 空输入 / 坏 JSON / 缺导出器不崩溃，如实标注 degradation
- [ ] 前 3 分钟先落盘 partial 骨架，之后只做增量改进

## 生态贡献（10 分）

- [ ] SKILL.md 写清角色、输入/输出契约、时间预算、脚本调用（相对路径）
- [ ] 配色 / 轴规则 / 图例规范 / 导出预设可复用（见 input-schema.md）
- [ ] 不预写正式答案；合成示例仅用于 selftest
