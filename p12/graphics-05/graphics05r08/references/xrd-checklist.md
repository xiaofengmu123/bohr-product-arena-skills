# XRD 图稿检查规则与修复映射（xrd-checklist）

本文件是 Agent 做「自查」时的领域规则库，与 `scripts/core.py::check_model` 的
规则编号 X-01..X-07 对应。每条规则给出**判定**、**证据要求**与**修复动作**；所有数值
结论必须带 `locator`（文件 + 行/区）与逐字 `quote`，缺证据标 `pending_human` 或
`not_reported`。

## 1. 坐标轴标目与单位（优先级最高）

| 编号 | 检查项 | 正确写法 | 常见错误 |
|-|-|-|-|
| X-01 | 横坐标 | `2θ (°)` / `2θ/°` / `2θ (degree)` | 写成 `θ`、`2theta`、`angle`、无单位 |
| X-02 | 纵坐标 | `Intensity (a.u.)` / `Counts` / `I (a.u.)` | 写成 `强度` 无单位、错标波数 |
| X-03 | 量程 | 有限且 min<max，覆盖全部主峰，尽量 5°/10° 取整 | 只画部分峰、范围截断、min≥max |

修复：改 `figure_model.axes.*.label/min/max` 后重跑 `render`。若原始图是图片，凭图字迹
判断，识别不确定时在 `uncertainty` 标注「OCR/视觉识别，需人工复核」。

## 2. 峰位、晶面与物相标注

- 峰位取**峰顶（apex）**，不取峰基；每条 `peaks[]` 记录 `two_theta/hkl/phase/intensity/evidence_id`。
- 主峰标 `(hkl)`；标注或标「推测」须在 evidence_id 对应条目写推理依据。
- 物相归属须给 PDF 卡片号（如 `JCPDS PDF# 21-1276`）；卡片号只能来自材料，不得凭记忆补写。
- 峰位偏移（系统性 shift）应记原因（掺杂/应力/零点漂移），不要无证据归为「仪器误差」；
  材料未说明则写 `not_reported`。

## 3. 标准卡片刻度（reference_ticks）

- 标准物相以**垂直竖线（tick marks）**画在实验谱下方，位置严格对应 2θ 轴；严禁画成连续曲线
  （规则 X-04：`style` 非 `tick` 触发 error）。
- 竖线高度统一，不与实验谱基线重叠；每条 tick 标 `phase` 与 `pdf`，多相用不同颜色并进图例。

## 4. 图例与配色（legend）

- 图例项与 `series` 标签一一对应，无孤儿图例、无缺名曲线（规则 X-06：标签集合不等触发 warning）。
- 颜色对比鲜明、色盲友好优先（蓝/红/绿/紫），曲线线宽 0.5–1.4 pt。
- 多谱对比时每条曲线标样品编号，图例与正文/图注一致。

## 5. 数据处理诚实性（修复不是造假）

- 不做过度平滑/基线扣除；改了预处理必须保留原始数据并在 `change_log` 记录参数。
- 杂峰/未归属峰如实标 `unknown/impurity`，不强行归给主相。
- 缺失峰位、卡片号、浓度、时间点、单位一律写 `not_reported`，不脑补。

## 6. 出版参数

- 导出分辨率 ≥300 dpi（有真实渲染器时）；纯 Python PNG fallback 记 `dpi=192` 并标
  `font_check="rasterized-bitmap-partial"`；矢量 SVG 保留可编辑文本层。
- 字号 10–12 pt（正文标注）、轴标题 12–22 pt；背景白底、网格淡灰。
- 图注（caption）应含样品、辐射源、扫描范围、卡片引用等可复现信息（以材料为准）。

## 7. findings 与 fixes 产出格式

```json
{
  "finding_id": "F-001", "rule_id": "X-01", "field": "axes.x.label",
  "severity": "pass|error|warning", "desc": "…", "status": "pass|open",
  "evidence_id": "ev_003", "resolved_by": null, "resolution": null
}
```

每条规则都产生一条 finding（pass 也记录，用于证明「每项检查都做过」）。`fixes` 只记录
实际发生的修复；未修复的 `status=open` 项保留并进 `pending_human`。`change_log` 记录
人工修改量与返工轮次。
