# 输出契约逐字段核对清单（contract-checklist）

本清单用于 `scripts/main.py validate` 之外的人工复核：result.json 必须与
case.json 的 `output_contract` 一一对应，缺一不可、多改不可。核心原则：

> 契约字段原样回填全部键；缺值给 `null`/`[]`/`{}`/`""`；不改名、不删未知键；
> 已识别字段用真实计算值，未识别字段按类型缺省并写入 `degradations`。

## 1. 契约字段回填顺序

1. 读取 `output_contract`（支持 dict 契约、JSON-Schema 风格 `properties`/`required`、
   `list[dict]`、`list[str]`、逗号分隔字符串）。
2. 按语义别名表把字段名映射到计算值；未命中者按声明类型缺省。
3. 追加簿记字段（若契约未含）：`case_id`、`status`、`sources`、`uncertainty`、
   `change_log`、`pending_human`、`errors`、`degradations`、`runtime`、
   `provenance`、`evidence_map`。
4. `change_log` 每步一条 `{time, action, detail}`，时间 ISO8601。

## 2. 字段语义别名映射（大小写/分隔符不敏感）

| 契约字段常见写法 | 语义值 |
|---|---|
| case_id / caseId / id / challenge_id / task_id | 案例标识（缺填 `unknown`） |
| status / state / result_status | `complete/partial/insufficient_evidence/input_error/failed` |
| primary_outputs / main_outputs | 主产物（`figure.svg` 等） |
| outputs / deliverables / files / artifacts | 主产物 + 导出件合并列表 |
| editable_source_files / source_files / svg_files | 可编辑 SVG 清单 |
| export_files / exports / rendered_files / png_files | PNG/PDF 导出清单 |
| sources / source / materials / inputs | 输入材料来源 |
| uncertainty / limitations / caveats | 不确定性/局限 |
| provenance / evidence / traceability | 溯源条目 |
| evidence_map / evidence_list | 证据映射（locator+quote） |
| change_log / log / history / revisions | 变更日志 |
| runtime / metadata / run_info | 运行元信息 |
| scale_bars / scalebar_info | 比例尺换算结果 |

## 3. 每个字段的完整性判据

- [ ] `case_id`：非空字符串；缺失时显式填 `unknown` 并在 uncertainty 说明。
- [ ] `status`：五态之一；与产物实际情况一致（有 SVG+PNG 才 complete）。
- [ ] 数组字段（sources/uncertainty/change_log/provenance/evidence_map/
      editable_source_files/export_files）：是 list，且每项为对象并含关键子字段。
- [ ] `evidence_map` 每条含 `id`、`locator`、`quote`、`status`、`maps_to`。
- [ ] `change_log` 非空，`time` 为 ISO8601，`action` 覆盖每步实际动作。
- [ ] 未识别字段：已回填且 `degradations` 记录「unrecognized_contract_fields」。
- [ ] 无静默省略：任何空数组都在对应字段或 `uncertainty` 说明原因。

## 4. 产物可打开性

- [ ] `editable_source_files` 指向的 SVG 能被 `xml.etree` 解析，含分层 group。
- [ ] `export_files` 指向的 PNG 以 `\x89PNG\r\n\x1a\n` 开头；PDF 以 `%PDF-` 开头。
- [ ] 导出失败的文件在 export_files 记 `status=failed` + reason，不伪造。

## 5. 运行校验命令

```bash
python -B scripts/main.py validate --result /app/output/result.json \
  --output-dir /app/output --case /input/case.json
```

退出码 0 表示无缺失契约字段与无损坏产物。
