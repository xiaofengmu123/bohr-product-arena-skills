# 输出契约与确定性规范

## 1. result.json 必含字段

`/app/output/result.json` 至少包含：

| 字段 | 语义 | 缺省 |
|---|---|---|
| `case_id` | 案例标识 | `unknown` |
| `status` | `complete \| partial \| failed` | `partial` |
| `primary_outputs` | 主产物路径列表 | `[]` |
| `editable_source_files` | 可编辑源文件（SVG 分层/可编辑文本） | `[]` |
| `export_files` | 导出件（PNG/PDF）及参数 | `[]` |
| `provenance` | 图元→证据互指 | `[]` |
| `evidence_map` | 逐条 locator + 逐字 quote | `[]` |
| `sources` | 使用到的材料 | `[]` |
| `uncertainty` | 不确定/缺失项 | `[]` |
| `pending_human` | 需人工确认项 | `[]` |
| `errors` / `degradations` | 异常与降级 | `[]` |
| `change_log` | 操作记录（`seq` 排序，无墙钟时间） | `[]` |
| `runtime` | 运行信息与确定性说明 | — |

`case.json` 中若存在 `output_contract`，其全部键必须**原样回填**（缺值用
类型化缺省 `[]`/`{}`/`false`/`0`/`null`），不改名、不删除未知键。

## 2. 证据溯源规范

- `evidence_map` 每条必含 `locator`（page/section/anchor）与 `quote`
  （逐字原文）；缺任一者 `validate` 直接报错。
- `status` 五态：`confirmed` / `inferred` / `pending_human` / `conflict` /
  `not_reported`；冲突不隐藏，缺失显式写 `not_reported`。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`，图元与证据可机器复核。

## 3. 确定性规范（本包侧重点）

**目标：同一输入快照，两次运行产出一致。**

- JSON 一律 `sort_keys=True` + 统一缩进 + 末尾换行。
- 列表稳定排序，无集合遍历顺序、无随机数；渲染不使用随机布局。
- `change_log` 用 `seq`（整数序号）排序，不写墙钟时间，保证字节级稳定。
- 唯一非确定性字段是 `runtime.started_at`（诚实记录运行墙钟时刻），在
  `runtime.determinism.excluded_fields` 中显式声明。
- `runtime.determinism.content_digest`：对确定性部分（evidence_map /
  provenance / 可编辑源文件字节）做 SHA-256，供两次运行比对。

`selftest.py` 会验证：SVG、figure_spec、evidence_map 字节级一致，
result.json 在规范化 `runtime.started_at` 后字节级一致。

## 4. 时间与请求预算

- 总预算 **900 秒、64 次模型请求**。
- **前 3 分钟必须已落盘一版 `result.json`（status=partial）**，之后只做
  增量改进，任何阶段不等收尾才写文件。

## 5. 降级策略（诚实标注，不编造）

| 场景 | 处置 |
|---|---|
| 缺 PDF 文本层 | OCR/pdftoppm，sources 标「OCR 识别，需人工复核」 |
| 缺字体 | 用系统替代字体并记录；无法嵌入则 `font_check="none"` |
| 缺 SVG 渲染器 | 保留 SVG 源文件，export_files 记 `failed`+reason，status=partial |
| 材料矛盾/缺失 | 写 `uncertainty`；不确定图元不画或标「推测」 |
| 无法核实的峰位/hkl | 写 `pending_human`，绝不编造数值 |
