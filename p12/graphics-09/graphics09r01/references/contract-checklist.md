# result.json 契约与交付检查清单（contract-checklist）

## 1. 契约要点

- 先读 `/input/case.json` 的 `output_contract`，把其全部键**原样回填**进 result.json
  顶层（缺值给 `null` 或 `[]`），并另存 `contract_keys` 记录键名；不改名、不删未知键。
- 标准字段（至少）：`case_id`、`status`、`primary_outputs`、`editable_source_files`、
  `export_files`、`recovered_data`、`provenance`、`evidence_map`、`sources`、
  `uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`。
- `status` 取值：`complete`（SVG + 数据齐全）、`partial`（部分产物）、`failed`
  （无法完成）；诚实判定，不冒充完成。
- `change_log` 每条含 `time/action/detail`，记录骨架落盘、标定、追踪、渲染、合并、
  返工等关键动作；空数组的字段必须在对应字段或 `uncertainty` 说明原因。

## 2. 证据溯源硬校验（validate 自动执行）

- `evidence_map` 每条必须含非空 `locator` 与 `quote`，否则 validate 报错。
- `locator` 必须含 `image` 与 `region`（像素包围盒）；曲线类证据还应含 `color`。
- `provenance` 的 `evidence_id` 必须能在 `evidence_map` 中找到对应条目。
- 冲突信息不隐藏：同一轴/曲线两来源不一致时，两条都记录并标 `conflict`。

## 3. 产物可打开性校验

| 产物 | 校验方式 |
|---|---|
| `figure.svg` | `xml.etree.ElementTree` 可解析 |
| `figure.png` | 文件头等于 `\x89PNG\r\n\x1a\n` |
| `figure.pdf` | 文件头以 `%PDF-` 开头 |
| `data_*.csv` | 表头 `x,y` 且行数 = `n` |
| `recovered_data.json` | JSON 可解析且 `curves[].x/y` 等长 |

## 4. 交付前逐条勾选

- [ ] `result.json` 含 case_id 与 output_contract 全部键 + 标准字段
- [ ] `figure.svg` / `figure.png` / `figure.pdf` / `recovered_data.json` / `data_*.csv` 均存在且可打开
- [ ] evidence_map 每条含 locator + quote；provenance 与 evidence 互指
- [ ] 图例/坐标/单位与 recovered_data 一致，改数据后重跑 render 可重绘
- [ ] uncertainty/pending_human/errors/degradations 如实记录所有 limitations
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 提交目录根路径放置 `GITHUB_URL.txt`（第一行 GitHub 公开链接，可选第二行作品相对路径）
