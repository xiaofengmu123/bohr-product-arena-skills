# 输出契约与核对清单（contract-checklist）

本文件是 `result.json` 的字段语义与交付前核对清单。逐条勾选后再运行
`python -B scripts/selftest.py` 与 `python scripts/main.py validate ...`。

## 1. 字段语义

| 字段 | 含义 | 空值处理 |
|-|-|-|
| `case_id` | 案例标识，取 case.json 的 case_id/id；缺失填 `unknown` | 不得为空字符串 |
| `status` | `complete`（全部通过）/`partial`（缺导出或部分曲线）/`failed` | 必填 |
| `primary_outputs` | 主交付物（figure.svg 等）路径列表 | 空时写 uncertainty |
| `editable_source_files` | 可编辑源文件；SVG 需 `layers=true`、`editable_text=true` | 空时写 uncertainty |
| `export_files` | PNG/PDF；含尺寸/dpi/色彩空间/font_check/tool/status | 失败项记 failed+reason |
| `data_files` | 恢复数据 CSV/JSON，含 points 数与列名 | 无数据时记 not_reported |
| `provenance` | 图元↔证据映射，`confirmed` 与 evidence.status 一致 | 空时写 uncertainty |
| `evidence_map` | 每条含 locator + quote + status + basis + maps_to | 缺 locator/quote 报错 |
| `sources` | 材料 ref/path/locator/used_for | 必填 |
| `uncertainty` | item/reason/impact/mitigation 四元组 | 空时说明「无已知不确定性」 |
| `pending_human` | 需人工确认项 | 空时写 `[]` |
| `errors` / `degradations` | 错误与降级记录 | 空时写 `[]` |
| `change_log` | time/action/detail，记录每步动作 | 至少含 scaffold 一条 |
| `runtime` | started_at/ended_at/case_keys/contract_keys | 必填 |

回填规则：case.json 的 `output_contract` 全部键原样写入（缺值给 `null`/`[]`），
不改名、不删未知键；本包字段与题目字段重名时以题目契约为准。

## 2. 核对清单

**契约完整性**
- [ ] case_id、status、primary_outputs、editable_source_files、export_files 均存在
- [ ] sources / uncertainty / pending_human / errors / degradations / change_log / runtime 均存在
- [ ] output_contract 的全部键已原样回填

**实际效果**
- [ ] 图片确有解码并检测到 frame（analysis.json 非空）
- [ ] calibration 有两轴系数；刻度值与像素可回代（误差 < 2px）
- [ ] points 文件非空且列名含 x,y；抽样回代误差在 uncertainty 中量化
- [ ] SVG 曲线颜色/数量/标签与 trace_input 一致，不出现材料外的数值
- [ ] SVG 含 axes/tick-marks/curves/labels/legend 分组，且可被 XML 解析

**证据溯源**
- [ ] 每条 evidence 有 locator 与 quote；曲线 basis=pixel，刻度 basis=ocr/read
- [ ] provenance 的 evidence_id 能在 evidence_map 找到；confirmed 一致
- [ ] 冲突/缺失项未隐藏，均写入 uncertainty 或 pending_human

**使用增益**
- [ ] 改 figure_spec.json 重跑 render 能重绘（数据坐标驱动，不硬编码像素）
- [ ] 改标签/颜色只改 SVG 文本与 stroke，不整张重画
- [ ] change_log 记录了每阶段动作与人工修改量

**可靠体验**
- [ ] selftest 退出码 0；validate 退出码 0
- [ ] 同一输入两次运行产物一致（确定性布局，无随机）
- [ ] 缺输入/坏 JSON/坏图片/缺渲染器均不崩溃，降级到合法结果

**生态贡献**
- [ ] SKILL.md 说明齐全（角色/输入/输出/流程/预算/降级/脚本）
- [ ] 协议与清单文件真实存在且可读
- [ ] 未预写正式答案、未编造评测分数

## 3. validate 规则

`validate` 检查：result.json 必备字段存在、status 合法、evidence 缺 locator/quote 报错、
主产物存在、SVG 可解析、PNG 头以 `\x89PNG` 开头、PDF 头以 `%PDF-` 开头。失败项计入
errors（退出码 1），缺失但已诚实降级的记 warnings（不阻断）。
