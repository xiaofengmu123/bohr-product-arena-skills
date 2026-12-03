# 输出契约与自检清单（contract-checklist）

本文件是本包侧重点「输出契约完整」的执行规范：result.json 的每个字段必须
**逐一对齐** case.json 的 `output_contract`，缺值给 `null`/`[]`/`{}`，不改名、
不删键，并附 `null_reasons` 说明该字段由哪个 Step 产出。所有过程留痕进
`change_log`。

## 1. 契约发现与镜像（核心规则）

`output_contract` 有四种可能形状，`scripts/main.py init-result` 全部处理：

| 形状 | 处理 |
|-|-|
| `dict` | 逐键镜像：`{k: 同型空值}`；嵌套 dict 保留键、叶子置 `null` |
| `list[str]` | 每个字符串作为一个字段，值 `null` |
| `list[{name}]` | 每个对象的 `name` 作为一个字段，值同型空值 |
| 缺失 | 用默认 schema（见 §3） |

镜像后**固定增补**可复核字段：`status`、`sources`、`uncertainty`、
`pending_human`、`errors`、`degradations`、`runtime`、`null_reasons`。
增补字段不得覆盖契约字段。

## 2. change_log 规范

`change_log` 是本次交付的「可审计轨迹」，每条含 `time`（ISO8601）、`action`、
`detail`。至少记录：`scaffold`（骨架落盘 + 契约形状）、每次箭头校正
（哪条边 from/to/type 从什么改成什么 + 证据 id）、`finalize`（终态统计）。
**不记录任何伪造的评测分数或运行结果。**

## 3. 默认 schema（契约缺失时）

```json
{
  "case_id": "unknown",
  "status": "running",
  "editable_source_files": [],
  "export_files": [],
  "figure_inventory": null,
  "correction_report": null,
  "provenance": [],
  "change_log": []
}
```

## 4. 证据溯源硬要求

- 每条 `evidence_map` 记录必须含 `locator`（结构化定位：文件 + 页/节/行）与
  `quote`（逐字原文）；缺任一者，`validate` 直接报错。
- 状态五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写
  推理）、`pending_human`（需人工）、`conflict`（两来源不一致，都记录）、
  `not_reported`（材料未记载，用于显式负向核验）。
- 冲突不隐藏；不虚构引用、DOI、数值、基因名、浓度、时间点、单位。

## 5. 自检清单（逐条可勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料/原图 → 校正模型 → 重渲染 → 导出」，不是套模板插画
- [ ] 每条校正后的箭头方向与类型和 ground truth 一致（抑制≠激活、方向不倒置）
- [ ] 图中不出现材料不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与关系类型逐项一致（legend 与 edges 同源）
- [ ] 覆盖实体、关系、图例、方向、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 correction_model.json 重跑 render）
- [ ] 输出可编辑 SVG，改标签/位置不整张重画
- [ ] change_log 如实记录每条箭头校正与返工轮次

**创新增益（15）**
- [ ] 原图图元清单 → 校正模型 的抽取方法可说明（§5）
- [ ] 数据表/关系表驱动图例重绘（legend 与 relations 同源）
- [ ] 导出前回读核对（verify）真实运行，篡改方向必被抓

**可靠体验（10）**
- [ ] 按 SKILL.md 步骤可独立完成一次校正出图
- [ ] 重复运行稳定产出（确定性布局 + 固定种子）
- [ ] 缺数据/缺软件/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

## 6. 降级与诚实标注

- 缺 PDF 文本层 → 记 `ocr_needed`，sources 标「OCR/图面推断，需人工复核」。
- 缺字体/渲染后端 → 用降级链，失败记 `failed` + `reason`，不伪造 PNG/PDF。
- 缺 ground truth → 无法判定哪些箭头错，status 降 `partial`，写 uncertainty，
  **不凭记忆或领域标签脑补关系**。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不在 result.json 冒充完成。
