# 输出契约与证据映射规范（Conventions）

本文件定义 result.json 的 schema、改动记录（evidence）结构与正文标记约定。脚本
`main.py evidence/check/merge` 按本规范做机器校验；模型按本规范写稿、记录改动。

## 1. 运行时路径与产物

| 项 | 路径 | 说明 |
|-|-|-|
| 输入 | `/input/case.json`、`/input/task.md`、`/input/materials/`（可能直接在 `/input/` 下） | 不假设固定文件名 |
| 工作区 | `/app/work/` | 材料索引、扫描/证据/检查报告、evidence.json |
| 交付 | `/app/output/result.json` | 主 JSON 契约产物（DW02） |
| 交付 | `/app/output/revision.md` | 完整修订稿（可编辑 Markdown，DW01 正文同源） |
| 交付 | `/app/output/changes.md` | 人类可读的主要改动说明 |

脚本以相对路径 `scripts/main.py` 调用，参数以命令行传入；默认缺省指向上述路径。

## 2. result.json schema

顶层键 = `case_id` + output_contract 全部字段（缺值 `null`/`[]`，未知键不改名、不删）
+ 固定附加字段：

```json
{
  "case_id": "C01",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "result": { "text": "完整修订后的讨论正文" },
  "evidence": [ { "id": "E1", "action": "delete", "category": "vague_concession",
                  "original": "原稿逐字引文", "revised": "改后文本或空串",
                  "rationale": "判断理由", "locator": "materials/study.md#L3",
                  "quote": "材料逐字引文" } ],
  "sources": [ { "claim_id": "E1", "locator": "materials/study.md", "quote": "..." } ],
  "uncertainties": [ { "type": "evidence|check|pending", "detail": "..." } ],
  "pending_human": [ "需作者确认的事项" ],
  "degradations": [ "降级原因" ],
  "errors": [ "解析/读取错误" ],
  "change_log": [ { "ts": "2026-12-03T00:00:00Z", "step": "init|scan|edit|evidence|check|merge", "note": "..." } ],
  "runtime": { "started_at": "...", "finished_at": "...", "draft_sha256": "..." }
}
```

- `status` 必须与实际完成度一致；`complete` 当且仅当 `result.text` 非空、evidence 逐字
  校验通过、无未决缺口、无 `pending_human`。
- `case_id` 取自 `/input/case.json` 的 `id` 或 `case_id`，缺省用文件名。
- output_contract 里点路径字段（如 `result.text`）也按嵌套结构原样回填，不扁平化改名。

## 3. 改动记录（evidence）字段约定

每一条改动都必须是“可复核的最小原子修改”，六字段缺一不可：

| 字段 | 含义 | 校验 |
|-|-|-|
| `id` | 唯一编号 `E1..En`，与正文/说明中的引用一致 | 非空 |
| `action` | `delete`（删冗余）/ `tighten`（收紧措辞）/ `keep`（判定为必要限定、保留）/ `no_change`（原稿已合适） | 枚举 |
| `original` | 原稿中被改动的**逐字原文**，必须能在原稿原文里字串命中 | 脚本 evidence |
| `revised` | 改后文本；`delete` 为空串；`keep`/`no_change` 可等于原文 | — |
| `rationale` | 为什么这样改（对应分类与材料依据，一句话） | 非空 |
| `locator` | 材料定位：`材料路径#行号` 或 `材料路径`；`unknown` 表示无材料支撑（此时不得用于删改科学边界） | 脚本 evidence |
| `quote` | 材料中的逐字引文，支撑 `rationale` | 非空（`keep` 除外） |

硬规则：

- **无 locator + 无 quote 的改动，不得删除任何可能承载事实/边界的文字**；只能改纯
  空泛退让（如“值得注意的是”“需要谨慎解读”）。
- 证据逐字命中是硬门槛：`original` 与原稿不符、`quote` 与材料不符，脚本会报 issue，
  status 不升 complete。

## 4. 正文标记约定（修订稿内嵌，便于复核）

修订稿可用三类行内标记，帮助作者逐条回溯：

- `[E:id]` 指向 evidence 中的一条改动（可选，正文里的轻量锚点）。
- `[P]` 表示该限定为材料明确报告的**必要保留**（如非随机设计、阴性结果）。
- `[待确认]` / `[缺失]` / `[冲突待确认]` 表示缺口，必须同步写入 `uncertainties` 或
  `pending_human`，不得悄悄填值。

`changes.md` 按 evidence 顺序输出人类可读清单：编号、动作、原文 → 改后、理由、材料依据。

## 5. 输出契约回填

- `main.py init` 读取 `case.json.output_contract`，把其全部字段以 `null`/`[]` 预置进
  result.json（点路径按嵌套写入），不删未知键。
- 若 case.json 缺失或坏 JSON，脚本仍写合法 result.json，`status` 降级为
  `input_error`（有错误）或 `insufficient_evidence`（空输入），并把原因写 `errors`。

## 6. 可复核性与确定性

- 所有产物 UTF-8；脚本 `utf-8-sig` 读入、BOM 与常见中文编码容错。
- 同一输入重复运行结果一致：证据校验是纯字符串比对，无随机性；`runtime` 记录时间戳与
  `draft_sha256`，便于回查是否同一版稿件。
- 单文件 2MB 上限，超限跳过并写 `degradations`；PDF 尽力用 `pdftotext -layout` 抽取，
  失败标 `[无法解析]`，绝不凭文件名补内容。
