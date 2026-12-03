# 输出契约与自检清单（contract-checklist）

## 1. 输出契约（result.json）

`/app/output/result.json` 必须满足以下约定：

1. **题目契约原样回填**：读取 `case.json.output_contract` 的全部键，缺值给
   `null`/`[]`，不改名、不删未知键（`main.py scaffold` 自动完成）。
2. **必含**：`case_id`（缺失填 `unknown`）、`status`
   （`complete|partial|failed`）、`primary_outputs`、`editable_source_files`、
   `export_files`、`sources`、`uncertainty`、`pending_human`、`change_log`。
3. **本包增补字段**：`plot_spec`、`data_index`、`provenance`、`evidence_map`、
   `errors`、`degradations`、`runtime`。
4. 各数组为空时必须在 `uncertainty` 或 `errors` 说明原因，不得静默省略。
5. 状态诚实：主产物齐全且 validate 通过才写 `complete`；缺 PDF 或缺数据写
   `partial` 并把原因写入 `uncertainty`/`degradations`，不冒充完成。

字段语义与图面语法见 `battery-plot-spec.md`。

## 2. 自检清单（对应评分维度，逐条勾选）

**实际效果（40）**
- [ ] 走通「材料→数据解析→成图→导出」，不是套模板插画
- [ ] 每个图元、曲线、坐标轴、单位、图例与来源数据逐项一致（充≠放、电压轴与容量轴不倒置、左轴与右轴不混用）
- [ ] 图中不出现材料中不存在的化学式/容量/电压/循环数/单位
- [ ] 图例项、颜色、标记与数据表分类逐项一致（同圈同色、充实放虚、CE 右轴）
- [ ] 覆盖曲线、图例、坐标轴标注、单位、子图编号/标题等必要图面元素
- [ ] `provenance`/`evidence_map` 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 `figure_spec.json` 重跑 `render`）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] `change_log` 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 表格→数据序列的抽取方法可说明（`battery-plot-spec.md` §2/§3）
- [ ] 数据表驱动图例重绘（legend 与 series 同源，改数据自动更新）
- [ ] 导出前合规检查 `validate` 真实运行

**可靠体验（10）**
- [ ] 按 SKILL.md 可独立完成一次出图
- [ ] 重复运行稳定产出（确定性，无随机数）
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖（纯标准库）、路径、边界与维护信息齐全
- [ ] 列名规则/配色/图例规范/导出预设可复用（沉淀于 references）
- [ ] 沉淀可分享的案例与经验，不预写正式测试答案

## 3. 降级策略（缺数据/缺软件）

| 场景 | 处理 |
|-|-|
| 空输入目录 | 退出码 0，写 `status=partial`，`uncertainty` 说明缺 case.json |
| 坏 JSON/坏编码 | 捕获并记 `errors`/`degradations`，继续处理其余材料 |
| 超限文件(>2MB) | 跳过并记 `degradations` |
| 二进制表格(xls) | 标准库不解析，`evidence.status=not_reported`，不编造数值 |
| 缺外部 SVG→PNG 渲染器 | 内置纯标准库光栅化产出 PNG，`tool=stdlib-rasterizer` |
| 缺 SVG→PDF 渲染器 | `export_files` 记 `failed+reason`，保留 SVG |
| 材料矛盾/列识别存疑 | 写 `uncertainty`，推断处 `status=inferred`，不静默省略 |

`scripts/selftest.py` 覆盖：空输入、坏 JSON、正常合成数据全管线、validate
捕获缺 locator/quote 四类场景；退出码 0 为通过。
