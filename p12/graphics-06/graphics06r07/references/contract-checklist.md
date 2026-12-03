# result.json 契约与提交自检清单

## 契约字段

| 键 | 说明 |
|-|-|
| case_id | 案例标识；缺失填 `unknown` |
| status | `complete / partial / failed / insufficient_evidence / input_error` |
| primary_outputs | 主产物路径 + kind（如 `figure.png`） |
| editable_source_files | 可编辑源文件（`figure.svg`，layers=true, editable_text=true） |
| export_files | 导出件（PNG/PDF），含 format、尺寸、工具、status；失败写 reason |
| provenance | 图元 → 证据映射（series_id/evidence_id/source_ref） |
| evidence_map | 证据条目（id/claim_kind/claim/source_ref/locator/quote/status/maps_to） |
| sources | 材料清单（ref/path/locator/used_for/detected） |
| uncertainty | 不确定项（item/reason/impact/mitigation） |
| pending_human | 需人工裁决项 |
| errors / degradations | 错误与降级记录 |
| change_log | 时间戳 + action + detail，如实记录人工修改与返工 |
| runtime | started_at / finished_at / case_keys |

除上述键外，必须**原样回填 case.json 中 `output_contract` 声明的全部字段**：缺值给
`null`/`[]`，不改名、不删除未知键。各数组为空时须在 `uncertainty`/`errors` 说明原因。

## evidence_map 硬约束

- 每条必须有 `locator`（结构化定位：文件 + 行列范围/段落）与 `quote`（逐字原文）。
- 缺任一者，`validate` 报错（退出码 1）。
- `status`：`confirmed`（quote 支持 claim）、`inferred`（notes 写推理）、`pending_human`、
  `conflict`（两来源不一致，都记录）、`not_reported`（显式负向核验）。
- 渲染器将 `evidence_id`/`source_ref` 写入 SVG 的 `data-evidence-id`/`data-source-ref`。

## 鲁棒性对照（本版变体）

| 场景 | 预期行为 |
|-|-|
| 空输入目录 | 退出码 0，result.json 写 partial，uncertainty 说明缺 case.json |
| 坏 JSON / 坏编码 | 捕获记录，继续处理其余材料，不崩溃 |
| 缺参数 / 未知参数 | 缺省指向 /input、/app/output、/app/work；必要参数缺失受控退出码 2 |
| 超大文件 | 单文件 >5MB 跳过并记录 warning；行数 >10 万截断 |
| 写盘失败 | 原子写盘，失败降级直接写；仍失败则记录 error |
| 重复运行 | 同输入两次渲染字节一致（确定性） |
| 外部渲染器缺失 | 保留 SVG，export_files 记 failed+reason，status=partial |

## 提交前逐条勾选

**输入**
- [ ] 扫描发现 case.json / task.md / 全部材料，不假设固定文件名
- [ ] 文本按 utf-8-sig 读取并容错（BOM/坏编码/坏 JSON 不崩溃）
- [ ] 单文件超 5MB 跳过并记录；行数超限截断

**中间表示**
- [ ] `plan.json` 含目标、plot_types、步骤、数据源、assumptions、decisions
- [ ] `figure_model.json` 通过 §约束 校验，series 与 legend 同源
- [ ] 每个 series 带 evidence_id + source_ref；充放电按拐点拆分 charge/discharge

**图稿**
- [ ] `figure.svg` 可被 XML 解析，含轴/刻度/标签/图例/序列
- [ ] 双轴不混用量纲（容量/电压/效率分轴）
- [ ] 不出现材料中不存在的循环号/数值/单位

**导出与收尾**
- [ ] PNG/PDF 成功导出，或 export_files 记 failed + reason（不伪造）
- [ ] `validate` 真实运行，errors 为 0 或已如实记录
- [ ] `python -B scripts/selftest.py` 退出码 0

**诚实**
- [ ] 不虚构引用/DOI/数值/评测分数
- [ ] 所有 limitations 写入 uncertainty 与 change_log

## 最小落盘顺序（防中断）

1. `scaffold` → `result.json`（partial）。
2. `extract` → `plan.json` + `figure_model.json` + `evidence_map.json`，增量回写 result.json。
3. `render` → `figure.svg`。
4. `export` → PNG/PDF，回写 export_files / primary_outputs。
5. `merge` → 终版 result.json（含 status）。

任何一步异常都尽量保留已写产物并在 `errors`/`degradations` 记录，不静默清空。
