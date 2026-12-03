# 输出契约与文件检查清单

本文档定义 result.json 的输出契约字段，以及「规范导出与文件检查」逐项核对表。
验收以 `/app/output/` 下实际产物为准，不看 SKILL.md 写了多少承诺。

## 1. result.json 契约字段

| 字段 | 必填 | 说明 |
|-|-|-|
| `case_id` | 是 | 案例标识；case.json 缺失填 `unknown` |
| `status` | 是 | `complete`/`partial`/`failed`/`insufficient_evidence`，按实际产物定 |
| `primary_outputs` | 是 | 主产物路径与 kind（至少含可编辑 SVG） |
| `editable_source_files` | 是 | 可编辑源文件列表；SVG 记 `layers/editable_text` |
| `export_files` | 是 | 导出件列表；每条含 path/format/尺寸/dpi/color_space/font_check/tool/status |
| `provenance` | 是 | 图元 ↔ 证据映射，`element` 必须存在于模型 |
| `evidence_map` | 是 | 关键结论/数值/图元的逐字证据（locator + quote） |
| `sources` | 是 | 材料来源及用途 |
| `uncertainty` | 是 | 缺口/冲突/待定项（item/reason/impact/mitigation） |
| `pending_human` | 是 | 需人工决策项 |
| `errors` / `degradations` | 是 | 运行错误与降级记录，空则填 `[]` 并说明 |
| `change_log` | 是 | 每步动作 + ISO8601 时间 + 详情，如实记录返工轮次 |
| `runtime` | 是 | started_at、case_keys 等运行元信息 |

**回填规则**：case.json `output_contract` 的全部键必须**原样出现在 result.json**，
不改名、不删除、不静默；缺值给 `null` 或 `[]`，并在 `uncertainty` 说明缺因。

## 2. 规范导出检查（export 阶段）

导出参数以 `plan.json` 的 `export_spec` 为准；检查点：

- [ ] 格式齐全：`required_files` 列出的 svg/png/pdf 全部存在且非空
- [ ] PNG：签名 `\x89PNG`、尺寸与记录一致、dpi ≥ 要求值（默认 300）、色空间 RGB
- [ ] PDF：以 `%PDF-` 开头、可被 pdf 阅读器打开、物理尺寸与画布一致
- [ ] SVG：XML 可解析、按 `layers` 分 `<g>` 分层、含 `data-evidence-id`
- [ ] 字体：导出件 `font_check` 如实（embedded/rasterized/partial/none），缺字体写 uncertainty
- [ ] 命名：产物名来自 `required_files`，不臆造文件名

## 3. 文件检查（validate 阶段，退出码约定）

`python scripts/main.py validate ...` 退出码 0=通过、1=存在 error；覆盖：

1. result.json 可解析、case_id 非空、status 合法；
2. 契约字段键齐全（可空，但键必须在）；
3. 每个 export_files/editable_source_files 指向的文件存在且非空；
4. PNG 尺寸可读、PDF 签名正确、SVG 可解析；
5. evidence_map 每条有 locator 与逐字 quote；
6. provenance 引用的 element 在 figure_model.json 中存在；
7. change_log 非空（空则 warning）。

## 4. 降级与诚实标注矩阵

| 场景 | 处置 | 记录位置 |
|-|-|-|
| 缺 case.json/task.md | 骨架 status=partial，case_id=unknown | uncertainty + errors |
| 材料为空 | status=insufficient_evidence，不填充示例 | status + uncertainty |
| PDF 无文本层 | OCR 或标「需人工复核」 | sources + uncertainty |
| 缺 rsvg-convert/inkscape | 标准库兜底 PNG/PDF，font_check 降级 | export_files.note + degradations |
| 缺 CJK 字体 | font_check=partial/none，CJK 占位如实说明 | export_files + uncertainty |
| 导出失败 | 保留 SVG，export_files 记 failed+reason | export_files + status=partial |
| 材料矛盾 | 两来源都记录，标 conflict | evidence_map + uncertainty |
| 不确定的实体 | 不画或标「推测」 | evidence_map.status + uncertainty |

**红线**：不得编造基因名/浓度/时间点/单位/引用/DOI；不得伪造评测分数；不得把
partial 冒充 complete。所有 limitations 必须落在 uncertainty 与 change_log。
