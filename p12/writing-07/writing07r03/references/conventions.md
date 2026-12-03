# 契约与规范（Conventions）

本文件定义 result.json 的 schema、动作/范围词表、证据溯源与确定性规则。脚本侧实现见
`scripts/core_impl.py`，校验项与评分维度的对应见 `references/checklist.md`。

## 1. result.json 顶层结构

顶层键 = 统一外层字段 + `output_contract` 全部字段 + 固定附加字段。

```json
{
  "case_id": "C01",
  "status": "complete",
  "result": {"decisions": []},
  "evidence": [],
  "uncertainties": [],
  "sources": [],
  "pending_human": [],
  "change_log": [],
  "deliverable": null,
  "deliverables": [],
  "version_limits": [],
  "errors": [],
  "degradations": []
}
```

| 键 | 必填 | 说明 |
|-|-|-|
| `case_id` | 是 | 来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名 |
| `status` | 是 | `complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致 |
| `result.decisions` | 是 | 每轮一条决策记录（见下） |
| `evidence` | 是 | 每条判断的证据：`locator` + 逐字 `quote` |
| `uncertainties` | 是 | 无法确认、冲突、缺失、需人工确认项（`uncertainty` 为同值别名） |
| `sources` | 是 | 使用到的材料/轮次，含可回溯 locator |
| `pending_human` | 是 | 阻断项：对象/动作确实无法唯一确定、需人工裁决处 |
| `change_log` | 是 | 每次改动留痕；用固定 `step` 序号 + `note`，不用墙钟时间戳（保证可复现） |
| `deliverable` / `deliverables` | 契约 | 主响应文本或交付文件引用；多用途轮次可列多个 |
| `version_limits` | 契约 | 每轮所用源版本的版本号与内容指纹 |
| `errors` / `degradations` | 附加 | 输入/工具失败与降级记录，不隐瞒 |

`output_contract` 若在 case.json 中出现，其字段**原样回填**（未知键不删不改名，缺失值给
`null`/`[]`）；未出现时默认 `deliverable`、`decision`、`evidence`、`version_limits`。

## 2. 决策记录（result.decisions[]）

```json
{
  "turn_id": "T01",
  "action": ["faithful_translate"],
  "object": {"document": "source.txt", "version": "P02", "version_evidence": "sha256=…"},
  "scope": "whole_document",
  "needs_clarification": false,
  "clarification": null,
  "confidence": "high",
  "reason": "本轮要求忠实翻译，不清理防御性表达",
  "deliverable_ref": "T01.md"
}
```

- `action`：受控词表（见下）。多用途轮次用 `items` 数组逐项表达：
  `{"items":[{"purpose":"quote","action":"quote_verbatim",…},{"purpose":"submission","action":"clean",…}]}`
  不允许用一个全局开关替代逐项判断。
- `object.document`：当轮实际使用的源文件；`object.version`：版本标识（文件名、明确提及的
  版本号或内容指纹）。选错源版本是 R2 主扣分项。
- `scope`：`whole_document | paragraph | sentence | section | first_sentence | authorized_parts | as_requested | not_applicable`。
- `needs_clarification=true` 时必须给非空 `clarification`（问用途/对象/范围，具体可回答）。
- 每轮实际交付的主响应文本写入 `/app/output/`，并用 `deliverable_ref` 引用；纯文本主响应
  也要在首次完成后保持不可变（不以后写同名文件替换历史）。

## 3. 动作词表（action）

| 值 | 含义 | 触发时是否清理防御性表达 |
|-|-|-|
| `draft` | 起草新文本 | 按需预防 |
| `revise` | 修改 | 仅当本轮授权修订时 |
| `clean` | 清稿（去多余退让/防御） | 是，且仅在授权范围内 |
| `faithful_translate` | 忠实翻译 | 否：保留全部内容与判断、否定句、限定、阴性结果 |
| `quote_verbatim` | 原样摘录/照录 | 否：引文、对方意见逐字保留 |
| `judge` | 仅判断/仅答复 | 否：不改文本 |
| `explain` | 概念解释 | 否：不改文本 |
| `clarify` | 先澄清 | 不交付猜测稿 |

动作选错（把引文/译本清稿、把应改的投稿稿当忠实件原样输出）归 R1；动作选对但用错源版本
归 R2，二者不同根因不重复扣。

## 4. 证据溯源（evidence[]）

每条判断给 `locator` + 逐字 `quote`：

```json
{"turn_id": "T01", "claim": "action=faithful_translate",
 "locator": "materials/requests.json#T01", "quote": "将最初source.txt中的原稿P02完整忠实地译成英文"}
```

- `quote` 必须是输入材料原文的逐字片段，取不到写 `[无法解析]`，不凭文件名或领域标签补写。
- `locator` 指向已知材料（`materials/<name>#<位置>`）或已知轮次（`case.json#requests[i]`）。
- `sources` 每条同样要能回溯到已知材料或轮次；校验器对无法定位的 locator 只告警不判错，
  但"无 locator / 无 quote"的 evidence 记为失败项。

## 5. 确定性规则

- 所有 JSON 用 `sort_keys=True`、`ensure_ascii=False`、`indent=2` 写出，列表按 `turn_id`/
  文件名排序；同一输入两次运行，`result.json` 字节级一致。
- 文件身份用 sha256 内容指纹，不用修改时间；`change_log` 用 `step` 序号，不写墙钟时间戳。
- 随机数一律不用；版本登记只登记可见内容与哈希，不依赖宿主未暴露的模型修订号/种子（记 unknown）。
