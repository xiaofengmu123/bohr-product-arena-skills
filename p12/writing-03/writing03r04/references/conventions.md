# 输出契约与证据 schema（conventions）

本文定义 `result.json`、`material_index.json`、`rewritten.md` 的字段语义。所有事实性
断言以 `locator + quote` 溯源；程序侧确定性核对只报可定位事实，不做语义保真结论。

## 1. result.json 顶层

```json
{
  "case_id": "C01",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "result": { "deliverable": "rewritten.md", "passages": {} },
  "evidence": [],
  "sources": [],
  "uncertainties": [],
  "uncertainty": {"unreported": [], "conflicts": [], "permissions": [], "scope_limits": []},
  "pending_human": [],
  "change_log": [],
  "degradations": [],
  "errors": [],
  "runtime": {"started_at": "", "seconds_budget": 900, "request_budget": 64}
}
```

- `status` 必须诚实：只要存在未解决的 error、缺段、缺保护点或缺 deliverable，就保持
  `partial`；输入无材料为 `insufficient_evidence`；case.json 无法解析为 `input_error`。
- `result` 是主结果；`passages` 每段结构：

```json
{
  "E01": {
    "target": "E01",
    "status": "rewritten | kept | flagged",
    "original": "原文（逐字，来自 docx）",
    "replacement": "可直接替换的改稿",
    "edit_goal": "圈定的编辑目标（一段一目标）",
    "rationale": "改写理由；kept 时说明保留理由",
    "fidelity_checklist": [
      {"dimension": "R1|R2", "item": "事实/数字/引文/论断强度/证据关系",
       "original": "原稿片段", "replacement": "改稿片段", "status": "preserved|flagged"}
    ]
  }
}
```

## 2. evidence（来源、定位、依据）

每条 evidence 至少含 `passage`、`locator`（`文件名::E0X`）、`quote`（材料原文字串）、
`type`（protection_point / edit / uncertainty）。quote 取不到标 `[无法解析]`，不杜撰。

## 3. uncertainties / uncertainty

- `uncertainties`：逐项列表，覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/
  `[无法定位]`/`[原样保留]` 标记；check 会核对覆盖性。
- `uncertainty`：结构化四项——`unreported`（未报告）、`conflicts`（冲突）、
  `permissions`（权限/工具边界）、`scope_limits`（适用边界与外推限制）。
- 缺证据时**显式标缺**，禁止用补写内容掩盖缺口。

## 4. material_index.json（由 init 生成）

```json
{
  "case_id": "C01",
  "materials": [{"file": "...", "status": "parsed|unparseable", "targets": ["E01"]}],
  "targets": {
    "E01": {
      "id": "E01", "text": "原文", "highlighted_text": "黄色高亮",
      "locator": "C01.docx::E01",
      "protection_points": {
        "numbers": [], "stats": [], "citations": [], "quoted_terms": [],
        "strength": {"weak": [], "strong": []}
      }
    }
  }
}
```

`protection_points` 即改写前冻结的锁定事实，改写后由 `evidence` 逐字核对存活。

## 5. rewritten.md

可编辑 Markdown，保留原章节层级与目标段编号；每段给"改前 / 改后 / 核对表"。未编号段落
原样保留并明确标注"不在编辑范围"。要求 docx/PDF 预览时另行渲染真实文件，脚本不代生成。

## 6. 确定性说明

除 `change_log`/`runtime` 中的时间戳外，同一输入两次运行产生的 material_index、
protection_points 与核对结果一致；脚本不引入随机数。
