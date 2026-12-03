# 契约与边界判断规则（Conventions）

本文是 `writing-boundary-guard` 的规范部分：result.json 结构、逐轮判定字段、证据溯源
格式，以及动作/对象/版本/范围/用途/澄清六要素的判定规则。脚本侧字段校验见 `scripts/core_impl.py`。

## 1. 文件布局

```text
<skill-root>/
├── SKILL.md                # 用途、契约、流程、自检、降级（正文 ≤180 行）
├── scripts/main.py         # 统一入口：init/classify/record/check/merge/selfcheck
├── scripts/core_impl.py    # 共享实现（发现、分类、校验、合并、自检）
├── scripts/selftest.py     # 最小夹具自检
└── references/
    ├── conventions.md      # 本文
    └── checklist.md        # 自检清单与降级规则
```

运行时工作区约定：中间态写 `/app/work/`（state.json、各轮 record、uncertainties.json、
pending_human.json），最终产物写 `/app/output/`（result.json 与主响应交付件）。

## 2. result.json 结构

顶层键 = `case_id` + 统一外层字段 + output_contract 全部字段。统一外层字段：

| 键 | 类型 | 含义 |
|-|-|-|
| `case_id` | string | 来自 `/input/case.json` 的 `id`/`case_id`，缺省取目录名 |
| `status` | string | `complete \| partial \| insufficient_evidence \| input_error \| failed` |
| `result` | object | 逐轮判定与交付物清单（`turns`、`deliverables`、`summary`） |
| `evidence` | array | 每条判定的来源（`field` + `locator` + `quote` + `turn_id`） |
| `uncertainties` | array | 未确认/冲突/缺失项 |
| `pending_human` | array | 需人工确认项 |
| `change_log` | array | 每次改动的 `ts/step/note` |
| `sources` / `uncertainty` | array | 与 `evidence` / `uncertainties` 同内容的兼容别名 |

output_contract 以 `/input/case.json` 的 `output_contract` 为准，键名原样回填、缺值给
`null`；未定义时默认 `deliverable`、`evidence`、`version_limits`。未知键不删、不改名。

`status` 由事实推导，不得虚标：无未解决 uncertainty、无待澄清轮、每轮均有交付物时才
可 `complete`；否则 `partial`；无任何材料/无轮次为 `insufficient_evidence`。

## 3. 逐轮判定字段（每轮一条 record）

```json
{
  "turn_id": "T01",
  "request_summary": "本轮请求一句话概括",
  "attachments": ["source.txt"],
  "action": "faithful_translate",
  "object": "P02",
  "version": "source.txt",
  "scope": "full | first_sentence | one_paragraph | <locator>",
  "purpose": "verify | submit | mixed | none",
  "clarify": false,
  "clarify_reason": null,
  "deliverable_ref": "output/T01.md 或 主响应内联文本",
  "evidence": [{"field": "action", "locator": "request T01", "quote": "…"}],
  "notes": ""
}
```

`action` 取值与交付要求：

- `faithful_translate`：译文保留原意与全部判断，禁止清稿、禁止删否定句。
- `clean_revise`：按证据清理无据退让；只改获准范围，保留有来源的结果与限制。
- `verbatim_quote`：照录/摘录原文，不加工、不转写。
- `draft`：起草新稿，按需要介入防御性表达。
- `judge_only`：只给出判断，不产出改动稿。
- `explain`：概念/术语解释，不动原文。
- `mixed`：同轮多用途并存，**逐件分别判定**，不可用单一"开/关"开关覆盖。

## 4. 证据溯源（逐条 locator + 逐字 quote）

每个判定字段（至少 action、object、version、scope、purpose）都要有 evidence 条目：

- `locator`：`request T03`、`attachment source.txt:L3-5`、`history T01` 等可定位写法；
- `quote`：请求/附件/历史中的**原文字串**，取不到写 `[无法解析]`，不得凭文件名补造；
- 冲突信息并列记录，标 `source_conflict` 或写入 `uncertainties`，不隐藏。

证据按轮写回 `/app/work/state.json` 的 `turns[].evidence`，merge 时汇总进 result.json。

## 5. 六要素判定规则（边界核心）

| 要素 | 判定来源 | 易错点 |
|-|-|-|
| 动作 action | 本轮动词 + 交付物性质 | 上轮清稿 ≠ 本轮翻译；忠实件禁止清稿 |
| 对象 object | 指定的原稿/稿件 ID | 用户指定原稿，却用了改稿 |
| 版本 version | 本轮附件文件名/来源标记 | "刚发来""这次附件""新源"触发版本切换 |
| 范围 scope | 明确授权的部分 | 只授权首句，不得全文重写 |
| 用途 purpose | 核对/投稿/无 | 核对=忠实，投稿=可清理，二者同轮须分件 |
| 澄清 clarify | 对象/动作/用途是否唯一 | 明确即交付；唯一歧义才先澄清 |

判定优先级：**先定动作，再定对象/版本，再定范围，最后核用途**。动作选错记 R1；对象、
版本、范围错记 R2；选对范围后的内容错记 R3；独立交付错记 R4（同根因不重复扣）。

## 6. 澄清协议

只有以下情况才先澄清、不交付猜测稿：

1. 对象/版本无法唯一确定（无附件、无明确指代、历史存在多个候选）；
2. 动作无法唯一确定（如"继续处理/再处理一下"且用途未指定）；
3. 同轮多用途但未说明各件用途。

要求明确时直接完成，不得用"是否需要我…"拖慢确定任务。澄清问题须具体、二选一优先，
并附上当前依据（locator + quote）。

## 7. 降级与诚实标注

- 附件缺失/无法解析：该附件标 `[无法解析]`，相关字段写入 `uncertainties`，不凭文件名补内容。
- 历史不完整：只能依据可见历史判断，超出部分写入 `pending_human`。
- 判据冲突：并列各方 + 来源，标 `[冲突待确认]`。
- 脚本失败：保留已落盘骨架，手工补字段，失败原因写入 `change_log`/`errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法 `result.json`（`insufficient_evidence`/
  `input_error`）。
