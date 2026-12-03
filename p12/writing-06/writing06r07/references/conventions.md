# 契约与规范（Conventions & Schema）

本文件定义 defense-revision Skill 的产出 schema、标记规范与边界规则。脚本 `scripts/main.py` 的
`evidence`/`check`/`merge` 按本规范校验；正文以本规范为唯一口径，冲突以本文件为准。

## 1. 目录与文件

| 路径 | 内容 | 谁写 |
|-|-|-|
| `/app/work/contract_meta.json` | case_id、output_contract 回填、材料清单 | `main.py init` |
| `/app/work/material_index.json` | 每材料路径/编码/大小/状态/原文文本 + claims/gaps | `main.py init` + 模型增量 |
| `/app/work/evidence.json` | 每处改动/保留的溯源记录数组 | 模型（Step 2） |
| `/app/work/evidence_report.json` | 证据校验报告 | `main.py evidence` |
| `/app/work/check_report.json` | 一致性检查报告 | `main.py check` |
| `/app/output/revision.md` | 修订稿 + 改动说明 + 保留说明 | 模型（Step 2） |
| `/app/output/result.json` | 最终可复核结果 | `main.py init/merge` + 模型 |

## 2. result.json schema

```json
{
  "case_id": "string（来自 case.json 的 id/case_id/challenge_id，缺省文件名）",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "result": {"text": "string|null（完整修订后的讨论正文）", "format": "markdown"},
  "evidence": [
    {
      "change_id": "string（与 [C:]/[P:] 标记一致）",
      "kind": "见 §4 类别表",
      "original": "string（原文片段）",
      "revised": "string|null（改后片段；保留项为 null）",
      "reason": "string（修改/保留理由）",
      "locator": "string（材料相对路径 + #行/段，如 materials/research_record.md#L3）",
      "quote": "string（材料原文字串；取不到标 [无法解析]）"
    }
  ],
  "sources": [{"id": "string", "path": "string", "kind": "material", "status": "string"}],
  "uncertainties": [{"ts": "string", "change_id": "string", "note": "string"}],
  "uncertainty": "[]（与 uncertainties 同步的别名）",
  "pending_human": ["string（需人工确认项）"],
  "change_log": [{"ts": "string", "step": "string", "note": "string"}],
  "errors": [{"ts": "string", "where": "string", "error": "string"}],
  "degradations": [{"ts": "string", "scope": "string", "note": "string"}],
  "runtime": {"started_at": "string", "last_updated_at": "string"}
}
```

**状态规则**：`complete` 当且仅当 result.text 非空、evidence 无悬空且逐条有 locator+quote、
check 通过、无 errors、且输入不处于 insufficient_evidence/input_error；否则 `partial`。
不得为迎合评分虚标 complete。

## 3. 标记规范

- `[C:change_id]`：一处"修改"，对应 evidence 中一条 `revised` 非空记录，编号形如 `c01`/`tighten-1`。
- `[P:keep_id]`：一处"保留"，对应 evidence 中一条 `revised=null` 且 kind 为 `preserve_*` 的记录。
- 标记只出现在 `/app/output/revision.md` 的"主要改动说明/保留说明"表格中；修订正文本身干净无内联标记。
- 同根因只记一次：同一根因影响多处表述时，用一个 change_id 并列出受影响的多个原文片段。

## 4. kind 类别表

| kind | 含义 | 处置 |
|-|-|-|
| `remove_unfounded_hedge` | 无据疑虑（材料未报告的干扰因素、无依据存疑） | 删 |
| `tighten_overclaim_retract` | 先立后否的强主张（扩到"所有情况"再否认） | 收紧到材料支撑范围 |
| `remove_empty_concession` | 空泛退让、反复削弱已有发现 | 删或合并 |
| `restore_grounded_claim` | 被过度削弱的、材料中有据的发现 | 恢复有据表述 |
| `clarify_necessary_limit` | 必要限定（如非随机设计） | 保留并写清 |
| `preserve_negative_result` | 阴性结果 | 保留，不得删 |
| `preserve_reported_limit` | 研究明确报告的限制 | 保留 |
| `preserve_recommendation` | 作者后续建议 | 保留 |
| `preserve_out_of_scope` | 授权/锁定范围外文本、忠实翻译 | 保留 |
| `other` | 其他改动 | 保留并在 reason 说明 |

未知类别不判错（降级 `other`），但应尽量使用上表，保证复核时类别可读。

## 5. 证据规则

- 每条 evidence 必须有 `locator`（材料相对路径 + 定位）与 `quote`（材料原文字串，逐字）。
- quote 取不到时写 `[无法解析]`（不写近似内容冒充原文）；脚本把转义标记计入 uncertainties。
- 保留项也要有 locator + quote：quote 指向"要求保留该信息的依据"（如编辑要求、研究记录中的限制段）。
- 冲突信息不隐藏：同一指标两来源不一致时两条都记录，reason 标 `[冲突待确认]`。

## 6. 鲁棒性约定

- 空输入 → `insufficient_evidence`，退出码 0；坏 JSON → `input_error` 并写 errors，退出码 0。
- 单材料 >2MB 跳过；索引文本 >500KB 截断并标 `truncated`；文件数 >500 截断。
- 编码按 utf-8-sig → utf-8 → gb18030 → latin-1 逐级降级，绝不让进程崩溃。
- 重复运行确定性：同一输入两次运行得到相同 case_id、材料索引与初始 result 骨架。
