# result.json 契约与提交自检

## 1. 契约字段（统一层）

| 键 | 说明 |
|-|-|
| case_id | 案例标识；缺失填 `unknown` |
| status | `complete / partial / failed / insufficient_evidence / input_error` |
| primary_outputs | 主产物路径 + kind（如 `figure.svg`、`figure.png`） |
| editable_source_files | 可编辑源文件（`figure.svg`，layers=true, editable_text=true） |
| export_files | 导出件（PNG/PDF），含 format/尺寸/工具/status；失败写 reason |
| provenance | 图元 → 证据映射（panel/channel/scale → evidence_id/source_ref） |
| evidence_map | 证据条目（id/claim_kind/claim/source_ref/locator/quote/status/maps_to） |
| sources | 材料清单（ref/path/locator/used_for） |
| uncertainty / pending_human | 不确定项与需人工裁决项 |
| errors / degradations | 错误与降级记录 |
| change_log | 时间戳 + action + detail，如实记录人工修改与返工 |
| runtime | started_at / finished_at / case_keys / output_contract |

除上述键外，**原样回填 case.json 的 `output_contract` 全部字段**：缺值给 `null`/`[]`，
不改名、不删除未知键。`resolve_contract_fields()` 递归读取
`output_contract`（dict，或其 `required`/`required_fields`/`fields`/`result_fields` 列表）。

## 2. evidence_map 硬约束

- 每条必须有 `locator`（结构化定位：文件 + 字段路径/页/行）与 `quote`（逐字原文）。
  图像头测量证据的 quote 可用机器读取值（如 `IHDR width=800 height=800`），basis=metadata。
- 缺 locator 或 quote 任一，`validate` 报错（退出码 1）。
- `status` 五态：`confirmed / inferred / pending_human / conflict / not_reported`。
- 渲染器把 `evidence_id`/`source_ref` 写入 SVG 的 `data-evidence-id`/`data-source-ref`。

## 3. 提交前逐条勾选

**输入**
- [ ] 扫描发现 case.json / task.md / 全部图像材料，不假设固定文件名
- [ ] 文本按 utf-8-sig 读取并容错（BOM/坏编码/坏 JSON 不崩溃）
- [ ] 单文件超限截断并记录；坏 PNG/TIFF 头记录到 degradation，不崩溃

**中间表示**
- [ ] `image_manifest.json` 只记图像头测量事实（宽/高/位深/模式）
- [ ] `figure_spec.json` 只按 id 引用通道，不内嵌像素
- [ ] `check` 通过（像素尺寸>0、scale 长度>0、颜色合法、merge 图例同源、scale_factor 正确）
- [ ] `panels_map.json` + `scale_map.json` 与实际产物一致

**图稿**
- [ ] `figure.svg` 可被 XML 解析，含全部面板、面板字母、比例尺、图例
- [ ] 比例尺像素长度 = `length_um / pixel_size × scale_factor`（量级正确，不因缩放失效）
- [ ] 不出现材料中不存在的通道名/颜色/µm 值/单位

**导出与收尾**
- [ ] PNG/PDF 成功导出，或 export_files 记 failed + reason（不伪造）
- [ ] `check` 与 `validate` 均真实运行，errors 为 0 或已如实记录
- [ ] `python -B scripts/selftest.py` 退出码 0

**诚实**
- [ ] 不虚构引用/DOI/数值/评测分数
- [ ] 所有 limitations 写入 uncertainty 与 change_log

## 4. 最小落盘顺序（防中断）

1. `scaffold` → `result.json`（partial，前 3 分钟内必须完成）。
2. `inspect` → `image_manifest.json`，增量回写 sources/evidence。
3. `compose` → `panels/*.png` + `panels_map.json` + `scale_map.json`。
4. `check` → 比例尺/通道/图例校验（失败即报错，不产出错误图面）。
5. `render` → `figure.svg`。
6. `export` → PNG/PDF，回写 export_files / primary_outputs。
7. `finalize` → 终版 result.json（含 status）。

任何一步异常都保留已写产物并在 `errors`/`degradations` 记录，不静默清空。
