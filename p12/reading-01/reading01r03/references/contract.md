# 输入输出契约与确定性规范

本文件是 `SKILL.md` 的补充规范，供 Agent 在运行期对照执行；不包含任何正式案例答案。

## 1. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`。
- 科研材料（PDF、图片、文本）在 `/input/` 下任意子目录，**不假设固定文件名或键名**，先用 `scripts/bootstrap.py` 递归发现并按魔数识别：
  - PDF：`%PDF-`
  - PNG：`\x89PNG`
  - JPEG：`\xff\xd8\xff`
  - 文本：可 UTF-8 解码
- 单文件 > 2MB 跳过并写入 `degradations`（诚实记录，不静默丢弃）。
- `case.json` 可能缺失 `output_contract`：缺省契约字段为 `answer`；所有未知键**不删除、不改名**，缺值按类型提示回填 `null` / `[]` / `{}`。
- 契约键与保留元字段（`case_id`/`status`/`sources`/`uncertainty`/`change_log`/`pending_human`/`errors`/`degradations`/`limitations`/`run_id`/`runtime`）同名时，契约字段改名 `contract_<key>` 并在 `degradations` 记录；`case_id` 始终写真实案例 id。
- 工作目录 `/app/work`（临时），最终产物写 `/app/output/`。
- 脚本一律用相对路径调用：`python3 -B scripts/xxx.py ...`。

## 2. 输出契约

`/app/output/result.json` 为硬性必需，顶层至少包含：

| 字段 | 类型 | 要求 |
|-|-|-|
| `case_id` | string | 与 `case.json` 一致；缺省 `"unknown"` |
| `status` | string | `ok \| partial \| insufficient_evidence \| input_error` 之一，诚实标注 |
| `<output_contract 全部字段>` | 任意 | 原样键名、原样位置，缺值 `null`/`[]`，未知字段保留 |
| `sources` | array | 每项含 `locator` + 逐字 `quote`，可加 `page` / `type` / `kind` |
| `uncertainty` | object | `not_reported` / `conflicts` / `low_confidence` 三个数组 |
| `pending_human` | array | 需人工接管的位置清单 |
| `change_log` | array | 按 `step` 记录每次落盘，含 `action`、`detail`、`sha256` |
| `errors` / `degradations` / `limitations` | array | 异常、降级、限制，如实记录 |
| `run_id` | string | 由输入内容哈希生成，同一输入两次运行一致 |
| `runtime` | object | `steps` 与 `budget`（900s / 64 请求），**不写墙钟时间** |

可选的辅助产物（均写 `/app/output/` 或 `/app/work/`，可编辑）：
`full_text.md`（阅读顺序正文）、`structure.json`（章节/表格/公式/图表结构）、
`blocks_norm.jsonl`（归一化文本块）、`report.md`（人类可读摘要）。

## 3. 证据溯源（locator + quote）

- locator 格式 `p<页>.col<列>.b<块号>`，如 `p3.col2.b12`；每张表、每个公式、每张图都可指回该定位。
- `quote` 必须是材料中的**逐字原文**（从提取文本复制，不做同义改写）；公式保留上下标与希腊字母原样。
- 冲突信息两条都记录并标 `source_conflict`（写入 `uncertainty.conflicts`），不静默择一。
- 未报告内容写入 `uncertainty.not_reported`，不编造；低置信写入 `uncertainty.low_confidence` 并说明原因。

## 4. 确定性规范（本包变体重点）

同一输入两次运行，`result.json` 必须**字节一致**。实现约定：

1. 所有列表用固定排序键（`relpath`、`page`、`top`、`x0`、`step` 等），禁用 `set` 顺序依赖。
2. JSON 用 canonical 序列化：`json.dumps(..., ensure_ascii=False, indent=2, sort_keys=True)`。
3. `result.json` 内**禁止写墙钟时间**；耗时与进程日志只写 `/app/work/run.log`（不进 result.json）。
4. 列聚类、阅读顺序、行合并等算法全部无随机成分（见 `scripts/layout.py` 内注释）。
5. `change_log` 用递增整数 `step` 而非时间戳；每次落盘记录上一版内容的 `sha256`，使改动链可复核。
6. `run_id` = 对 `{case_error, contract, 文件(relpath,sha256)}` 排序序列化后的 SHA-256 前 16 位。

## 5. 降级矩阵（如实标注，不编造）

| 场景 | status | limitations 标注 | 后续动作 |
|-|-|-|-|
| 缺 PDF / 材料不足 | `insufficient_evidence` | `missing_pdf` | `uncertainty.not_reported` 列缺口，不编造章节与数值 |
| 坏 JSON / 坏编码 | `input_error` | `bad_json` / `bad_encoding` | 记入 `errors`，仍写合法骨架 |
| 加密 PDF | `partial` | `encrypted` | 用可用部分，其余标人工接管 |
| 无文字层扫描件 | `partial` | `scanned` | 走 pdf-render-tool + ocr-tool，结果标 `source=ocr`，OCR 不可用标 `missing_software` |
| 图片型表格 | `partial` | `image_table` | 保留图片与页码定位，标人工接管 |
| 乱码字体 / 提取失败 | `partial` | `garbled_font` / `extraction_failed` | 记 `low_confidence`，不猜补齐 |
| 缺软件（如 OCR、render） | `partial` | `missing_software` | 用 pdf-text-tool 可用部分诚实降级 |
| 写盘失败 | `input_error` | `write_failure` | 尽力写最小合法产物，不让进程崩溃 |
| 契约字段无证据 | `partial` | `field_evidence_gap` | 该字段填 `null` 并写入 `not_reported` |

任何中途异常都不许留下空产物：`scripts/bootstrap.py` 在阶段 0 已落盘骨架，异常只做增量标注。

## 6. 状态语义

- `ok`：所有契约字段均有可溯源证据，阅读顺序与结构已校验。
- `partial`：产出了可用结果，但存在降级或部分字段缺证据（附 `limitations`）。
- `insufficient_evidence`：材料不足，无法产出有意义的解析结果。
- `input_error`：输入缺失或损坏，无法读取任务契约。
