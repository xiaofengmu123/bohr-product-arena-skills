# 输出契约与可勾选自检清单（contract-checklist）

本文件把 result.json 字段语义、text_plan/evidence_map 的确定性要求与评分维度
逐条对应，作为交付前逐项勾选的依据。所有空数组必须在对应字段或 uncertainty 中
说明原因，不得静默省略。

## 1. result.json 字段

| 字段 | 必填 | 语义 |
|---|---|---|
| `case_id` | 是 | 从 case.json 回填，缺失填 `unknown` |
| `status` | 是 | `complete \| partial \| failed`，诚实反映产物状态 |
| `primary_outputs` | 是 | 主产物路径与 kind（可编辑 SVG 等） |
| `editable_source_files` | 是 | 可编辑源文件（SVG 分层、文字可编辑） |
| `export_files` | 是 | PNG/PDF 及 width/height/dpi/tool/status |
| `provenance` | 是 | 图元 → evidence_id 的映射，可独立复核 |
| `evidence_map` | 是 | 每条结论的 locator + 逐字 quote + status |
| `sources` | 是 | 用到的材料及用途 |
| `uncertainty` | 是 | 不确定项及影响/缓解 |
| `pending_human` | 是 | 需人工确认的项 |
| `errors` / `degradations` | 是 | 错误与降级（如实记录） |
| `change_log` | 是 | 动作时间线（用于核算人工修改量） |
| `runtime` | 是 | started_at/finished_at/case_keys/determinism_key |

- 必须**原样回填** case.json `output_contract` 的全部键：缺值给 `null`/`[]`，
  不改名、不删未知键。脚本 `scaffold` 自动完成此回填。
- `evidence_map` 每条含 `locator`（结构化定位）与 `quote`（逐字原文）；缺任一者
  `validate` 报错退出码 1。
- `status` 五态证据语义（evidence 的 status）：`confirmed`（quote 支持）、
  `inferred`（合理推断，notes 写推理）、`pending_human`（需人工）、`conflict`
  （两来源不一致，都记录）、`not_reported`（材料未记载，用于负向核验）。

## 2. 确定性要求（本版侧重点）

同一输入、同一环境两次运行必须一致：

- 所有 JSON 用 `sort_keys=True` 写出，列表按 (y,x,文档序) 或 id 稳定排序；
- SVG 数值格式化用固定小数（如 dy/font-size 保留两位/一位），无随机种子参与；
- `runtime.determinism_key` = sha256（evidence/provenance/sources/uncertainty/
  change_log 的 action+detail/产物字节），**不含时间戳**；两次运行该值必须相同；
- `runtime.started_at/finished_at` 与 change_log.time 是唯一允许变化的运行时元数据，
  不参与内容确定性比较；
- `selftest.py` 会真实跑两遍并比较 SVG 字节、determinism_key、PNG/PDF 字节。

## 3. 可勾选自检清单

**实际效果**
- [ ] 走通「材料 → 文字抽取 → 纠错/翻译 → 双语 SVG → PNG/PDF」，非套模板
- [ ] 每个改动项的 original/corrected/translated 与来源逐字一致
- [ ] 未出现材料中不存在的基因名/术语/数值/单位
- [ ] keep_as_is 项（基因符号、单位、p 值、面板字母）逐字未变
- [ ] 双语排版为上下一体、主行在上译文在下、只改文字不改布局
- [ ] provenance/evidence_map 每条可定位到来源（locator + quote）

**使用增益**
- [ ] 改 text_plan.json 重跑 `render` 可重绘，无需整张重画
- [ ] 输出可编辑 SVG，双击即可改文字
- [ ] change_log 如实记录动作与返工轮次

**创新增益**
- [ ] 文字抽取→纠错/翻译清单的方法可说明（bilingual-rules.md）
- [ ] 双语排版由 text_plan 驱动（items 与 evidence 同源）
- [ ] 导出前 `validate` 真实运行，未通过则修复

**可靠体验**
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定、determinism_key 一致、异常可识别可处置
- [ ] 缺数据/缺字体/缺渲染器时如实标注，不编造产物

**生态贡献**
- [ ] 说明、依赖（仅标准库 + 可选外部渲染器）、路径、边界齐全
- [ ] 双语排版规则、术语保留清单、契约模板可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。
