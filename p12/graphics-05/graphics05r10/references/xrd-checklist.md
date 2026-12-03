# XRD 图稿审计规则表（xrd-checklist）

本文件是 `scripts/engine.py` 中 `XRD_RULES` 的逐条展开：每条规则给出判定标准、常见
错误、修复动作与证据要求。`audit` 阶段对每条规则产出一条 `pass/fail/na/pending` +
`severity` + 证据的审计项，Agent 必须补 `locator` 与逐字 `quote`，不得凭感觉打勾。

规则编号与 workbook `audit.checks[].rule_id` 一一对应，图面修复动作由审计结论派生。

## 1. 科学内容类（critical/major，权重最高）

### xrd-xaxis-2theta（critical）
- 判定：横轴必须是 **2θ（degree）**。若材料或数据表头写成 θ，属于单位级错误。
- 常见错误：把 θ 当作 2θ 直接画；横轴只写 angle/degree 不写 2θ；角度与 d 值混用。
- 修复动作：横轴标签改为 `2θ (degree)`；若原始数据是 θ，需按 `2θ = 2 × θ` 换算后再画，
  并把换算记录进 evidence_map 的 `notes`（推理依据）。
- 证据要求：quote 需含材料中角度列的表头或图轴文字。

### xrd-yaxis-intensity（major）
- 判定：纵轴为衍射强度，标签为 `Intensity (a.u.)` 或 `counts`（原始计数）。
- 常见错误：纵轴无单位；把 a.u. 写成无量纲还硬凑数值；把归一化强度当计数。
- 修复动作：补纵轴标签；叠图时注明是否做了竖直偏移（offset）。

### xrd-axis-range（major）
- 判定：2θ 范围覆盖主要衍射峰（Cu Kα 常规 5°–90°，视材料可窄可宽），横轴标题未被裁剪。
- 常见错误：横轴标题出界（图稿导出后被裁掉）；范围太窄切掉低角峰；刻度间隔不合理。
- 修复动作：按数据 min/max 扩展 ±0.5° 留白，重排轴标题位置。

### xrd-peak-hkl（critical）
- 判定：每个 (hkl) 标注的 2θ 峰位与布拉格位置/参考卡一致。
- 常见错误：(111) 标到 (200) 峰上；锐钛矿/金红石混标；峰位偏移不解释直接改标签。
- 修复动作：只标注有依据的 (hkl)；无依据的峰只画竖直标记线不写指数；偏移写进
  uncertainty（样品高度误差/晶格应变/择优取向等）而不是改数据。
- 证据要求：quote 需含参考卡的峰位或材料原文的归属说明。

### xrd-phase-match（critical）
- 判定：标注物相的衍射峰位与 PDF/ICSD 参考卡一致；系统性偏移需解释（制样高度、应力、
  掺杂），不得当作噪声抹掉。
- 常见错误：峰对不上就换卡片凑；忽略未知峰；把非晶包当背景强行扣除。
- 修复动作：逐峰核对；未知峰标 `pending_human`；不宣称物相已匹配。

### xrd-no-fabrication（critical）
- 判定：图中每个峰、物相、浓度、时间点、单位都能溯源到材料；**严禁编造**。
- 修复动作：材料未记载的一律 `not_reported` 或 `pending_human`，不画不标。

## 2. 版式类（major/minor）

### xrd-legend-series（major）
- 判定：图例项、颜色、线型与每个数据序列一一对应，无缺项、无多画。
- 修复动作：图例与 `workbook.plan.series` 同源生成；改数据重跑 render 自动更新。

### xrd-stack-order（major）
- 判定：多条谱叠放时，自下而上的顺序与图例/文字标注顺序一致。
- 修复动作：以 `plan.series[].offset` 控制竖直偏移，offset=0 在最底。

### xrd-labels-legible（major）
- 判定：峰标签不互相重叠、不压曲线、刻度值可读；PDF 卡线不与刻度线混淆。
- 修复动作：标签放在峰上方 30px 处；密集区删次要标签或改指引线。

### xrd-subfigure（minor）
- 判定：多子图时 (a)(b)(c) 编号齐全、顺序与正文一致。

## 3. 导出类

### xrd-font-embed（major）
- 判定：PDF 字体可嵌入，或导出 PNG 时栅格化；缺字体时 `font_check="none"` 并写
  uncertainty。外部转换器依次探测 rsvg-convert → inkscape → cairosvg → magick/convert，
  全缺则 export_files 记 `failed + reason`，不伪造 PNG/PDF。

## 4. 溯源类（critical）

### xrd-evidence（critical）
- 判定：`evidence_map` 每条含 `locator` 与逐字 `quote`，图元带 `data-evidence-id`。
- 修复动作：`validate` 缺任一字段直接报错，不静默通过。

## 5. 审计状态语义（与 evidence_map.status 共用五态）

| 状态 | 含义 | 使用条件 |
|-|-|-|
| `confirmed` | quote 支持 claim | 有逐字原文 + locator |
| `inferred` | 合理推断 | notes 必须写推理链（如 θ→2θ 换算） |
| `pending_human` | 需人工 | 材料不足或图稿模糊 |
| `conflict` | 两来源不一致 | 两个都记录，不取其一 |
| `not_reported` | 材料未记载 | 用于显式负向核验「无浓度/无时间点」 |

## 6. 判定顺序建议（Agent 执行）

1. 先读 `case.json` 的材料路径与 `task.md` 的评分维度。
2. `audit` 后读 workbook 的 `data_summary`（数据列、峰位、表头）与 `audit.checks`
   的 `auto` 字段，这些是脚本已做好的机械证据。
3. 打开原始 PDF/图稿，逐条核对规则，把逐字 quote 与 locator 填进对应 check。
4. 只有 `confirmed`/`inferred` 的结论才进入 `plan.annotations`（写 hkl）；其余保持
   峰位短标记或标「推测」。
5. `render` → `export` → `validate` → `finalize`，任何 fail 都要在 uncertainty/change_log
   留痕，不得在 result.json 里冒充完成。
