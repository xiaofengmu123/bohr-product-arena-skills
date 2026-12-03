# 输出契约与健壮性检查清单

## 1. result.json 契约（必填字段）

result.json 必须含题目 `output_contract` 声明的全部字段（缺值给 `null` / `[]`，
不改名、不删未知键），并至少含以下字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 来自 case.json 的 id / case_id / caseId；缺失填 `unknown` |
| `status` | string | `complete` / `partial` / `failed` / `insufficient_evidence` / `input_error` |
| `primary_outputs` | list | 主产物 `[{path, kind}]` |
| `editable_source_files` | list | 可编辑源文件（SVG 标 layers=true, editable_text=true） |
| `export_files` | list | 导出件，带 format/尺寸/dpi/color_space/tool/note |
| `provenance` | list | 图元→证据映射，含 element/kind/evidence_id/source_ref/mapping/confirmed |
| `evidence_map` | list | 每条含 id/claim/source_ref/locator/quote/status/maps_to |
| `check_report` | object | 自查结果 summary + checks + issues |
| `sources` | list | 使用过的材料，含 ref/path/locator/used_for |
| `uncertainty` | list | 缺项/矛盾/推测，含 item/reason/impact/mitigation |
| `pending_human` | list | 需要人工确认的事项 |
| `errors` | list | 已捕获错误 |
| `degradations` | list | 降级处理记录 |
| `change_log` | list | 每次改动含 time/action/detail |
| `runtime` | object | started_at/case_keys/python 版本 |

数组为空时必须在该字段或 `uncertainty` 中说明原因，不得静默省略。

## 2. 证据溯源（科研场景硬要求）

- 每个关键结论/数值/图元都要 `locator` + 逐字 `quote`；缺任一 validate 报错。
- `status` 五态：`confirmed`（quote 支持）/ `inferred`（notes 写推理）/
  `pending_human`（需人工）/ `conflict`（多来源冲突都记录）/
  `not_reported`（显式负向核验）。
- 冲突不隐藏；不虚构引用、DOI、数值。OCR 来源在 sources 标“需人工复核”。

## 3. 健壮性清单（本版侧重点，逐条必须满足）

| 场景 | 要求 | 验证方式 |
|---|---|---|
| 空输入目录 | 退出码 0，写合法 partial/insufficient 结果，不抛异常 | selftest #1 |
| 坏 JSON | 捕获并记 errors/degradations，继续处理其余材料 | selftest #2 |
| 坏编码 | utf-8-sig → utf-8 → gb18030 → latin-1 降级 | selftest #4 |
| 超大文件 | 单文件 >2MB 跳过并记 degradation | selftest #3 |
| 缺参数 | --input/--out/--work 默认 /input、/app/output、/app/work | selftest |
| 缺渲染器 | 保留 SVG，export_files 记 failed+reason，不伪造 PNG/PDF | 手工验证 |
| 缺字体 | 使用系统字族，无法嵌入则 font_check=none 并写 uncertainty | 手工验证 |
| 重复运行 | 同一输入两次运行结果一致（无随机性） | selftest #7 |
| 顶层异常 | main.py 捕获所有未预期异常，返回诚实失败退出码 2 | 手工验证 |

## 4. 交付前自检

```bash
python -B scripts/selftest.py          # 退出码 0 为通过
python -B scripts/main.py --help        # 退出码 0
```

再跑三种异常场景各一次：空目录、坏 JSON、缺输入文件，确认均优雅降级。

## 5. 评分维度映射

- **实际效果（40）**：材料→图稿→导出真实走通；每个实体/关系/方向/单位与来源一致；
  图中不出现材料中不存在的 2θ/强度/物相/单位；provenance/evidence_map 可独立复核。
- **使用增益（25）**：改 figure_spec 重跑 render 可重绘；SVG 分层可编辑；
  change_log 如实记录人工改动与返工轮次。
- **创新增益（15）**：文字/数据→实体清单的抽取方法可说明；数据表驱动图例重绘；
  validate 真实运行。
- **可靠体验（10）**：按 SKILL.md 可独立完成一次出图；重复运行稳定；异常可识别。
- **生态贡献（10）**：说明/依赖/路径/边界齐全；模板/配色/图例规范可复用；
  沉淀案例经验（不预写正式答案）。
