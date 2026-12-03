# 输入/输出契约与证据溯源规范（contract-guide）

## 1. 契约优先回显

`init` 第一步解析 `/input/case.json`，在 `output_contract`（或 `outputContract` /
`outputs` / `contract` / `deliverables` 任一键名）里发现的字段**原样回显**进
`/app/output/result.json`：

- 顶层键一律保留原名，不改名、不删除、不合并；
- 缺失值按类型给占位符：dict 递归回显子键，list 给 `[]`，字符串给 `""`，布尔给
  `false`，数值给 `null`；
- 发现的键名清单写入 `runtime.case_keys`，`validate` 逐键核对，缺键报错。

这样即使隐藏测试案例的契约字段与本包默认字段不同，result.json 也不会漏掉必填字段。

## 2. result.json 默认结构

```json
{
  "case_id": "unknown",
  "status": "partial",
  "primary_outputs": [],
  "editable_source_files": [],
  "export_files": [],
  "provenance": [],
  "evidence_map": [],
  "sources": [],
  "uncertainty": [],
  "pending_human": [],
  "errors": [],
  "degradations": [],
  "change_log": [],
  "runtime": {"started_at": "", "case_keys": []}
}
```

字段语义：

- `status`：`complete | partial | failed`。有 SVG 且 `validate` 无 error → complete；
  有 SVG 但有缺证据/缺导出 → partial；连 SVG 都没有 → failed。
- `primary_outputs`：主产物（`figure.svg`）。
- `editable_source_files`：可编辑源文件，标注 layers/editable_text。
- `export_files`：PNG/PDF 导出记录，逐项 `ok`/`reason`；导出失败必须写 reason。
- `provenance`：图元 → 证据映射（element/evidence_id/source_ref/mapping/confirmed）。
- `evidence_map`：每条证据含 `locator` + 逐字 `quote` + `status` + `maps_to`。
- `sources`：材料清单（ref/path/locator/used_for）。
- `uncertainty` / `pending_human` / `errors` / `degradations`：诚实标注缺口与失败。
- `change_log`：每次落盘/修复的真实记录。
- `runtime`：运行元信息（started_at/case_keys/materials/warnings）。

各数组为空时必须在 `uncertainty` 说明原因，不得静默省略。

## 3. 证据溯源（科研场景硬要求）

- 每个关键结论/数值/图元都能指回材料中的逐字片段：`locator` 用结构化定位
  （page/section/anchor 或 `path#page`），`quote` 为逐字原文。
- 五态：`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported`。
- 冲突不隐藏：同一指标两个来源不一致时两个都记并标 `source_conflict`。
- 不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。
- PDF 无文本层时用 `pdftotext` 失败 → `pdftoppm` + OCR，sources 标「OCR 识别，需人工复核」。

## 4. 时间预算与增量落盘

总预算 **900 秒、64 次模型请求**：

| 阶段 | 时间 | 请求 | 关键动作 |
|-|-|-|-|
| 0 契约骨架 | 0–3 min | ≤8 | `init` 落盘 result.json(partial) + workbook.json |
| 1 审计抽取 | 3–7 min | ≤20 | 读材料，逐条补 audit 证据（locator+quote） |
| 2 重绘导出 | 7–12 min | ≤20 | `render`→`export`→`validate` |
| 3 复核收尾 | 12–15 min | ≤16 | `finalize`，逐条过检查清单，置 status |

**前 3 分钟必须先落盘一版 `result.json`（status=partial），之后只做增量改进**：
任何中途异常都不会留下空产物；读到哪写到哪。

## 5. 健壮性要求

| 场景 | 要求 |
|-|-|
| 空输入目录 | 退出码 0，写合法 partial 结果，不抛异常 |
| 坏 JSON / 坏编码 | 记录到 errors/degradations，继续处理其余材料 |
| 缺参数 | `--input/--out/--work` 缺省指向 `/input`、`/app/output`、`/app/work` |
| 写盘失败 | 降级到最小合法产物，进程不崩溃 |
| 重复运行 | 同一输入两次运行结果一致（确定性坐标、固定调色板） |
| 单文件过大 | 文本 >2MB 跳过并记录（数据文件放宽到 5MB） |

## 6. 与线性 pipeline 的架构差异（本包取舍）

1. **契约优先**：先回显契约再分析；未知键不改名不删除。
2. **审计优先**：核心是声明式 XRD 规则表，图面修复动作由审计结论派生。
3. **单一工作簿**：`/app/work/workbook.json` 是唯一中间表示，含
   `contract` / `data_summary` / `audit` / `plan` 四个视图。
4. **三道校验闸门**：init 校验契约、render 前校验审计完备性、export 后校验产物可打开性。
