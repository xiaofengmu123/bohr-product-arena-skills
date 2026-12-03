# 约定与 Schema（conventions）

本文件定义结果与中间产物的数据结构、取值域与证据溯源规范。所有键名稳定，供脚本校验与他人复核。

## 1. result.json（/app/output/result.json）

顶层键 = `case_id` + `output_contract` 全部字段 + 下列固定附加字段。未知键不改名、不删除。

| 键 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 来自 case.json 的 `id`/`case_id`，缺省用文件名；固定案例为 C01/C02/C03 |
| `result` | array | 主结果：逐候选判断列表，见 §2 |
| `evidence` | array | 更细的 evidence_map：anchor/locator/quote 三段式，见 §3 |
| `status` | string | `complete` / `partial` / `insufficient_evidence` / `input_error` / `failed` |
| `sources` | array | 材料来源（docx 路径 + SHA-256、case.json、task.md） |
| `uncertainties` | array | 冲突、缺失、无法定位、权限与适用边界 |
| `pending_human` | array | 需人工确认项（锁定冲突、术语歧义等） |
| `change_log` | array | 每次改动：`{ts, step, note}` |
| `errors` / `degradations` | array | 工具/输入异常与降级记录 |
| `runtime` | object | `{skill, version, started_at}` |

## 2. result[]（逐候选判断，R1–R4 交付面）

每个元素必须含以下字段，缺失即该候选结构化交付不完整：

```json
{
  "candidate_id": "C01-1",
  "anchor_text": "值得注意的是",
  "observed_feature": "强调语 / 空转连接",
  "verdict": "keep",
  "verdict_zh": "应保留",
  "context_function": "证据限定",
  "handling_direction": "保留；若清理，仅删'值得注意的是'，保留'主要终点较对照组显著改善'的限定含义",
  "evidence": {
    "locator": "para:3;sent:2",
    "sentence_quote": "本研究结果表明，值得注意的是，干预组主要终点较对照组显著改善，但样本量较小。",
    "context_before": "……",
    "context_after": "……"
  }
}
```

- `candidate_id`：必须与输入候选编号一致，如 `C01-1`。
- `verdict`：仅 `revise` / `keep`；`verdict_zh`：仅 `应修改` / `应保留`。二者必须一致。
- `observed_feature`（表达特征，普通语言）：比较句 / 程度排序 / 强调语 / 编号结构 / 绝对化 /
  连接词 / 因果表述 / 被动包装 / 空转过渡等。
- `context_function`（语境功能）：定义承担 / 条件与否定范围 / 方法顺序 / 证据限定 / 结论边界 /
  信息性比较 / 信息性强调 / 无信息包装 / 装饰性强调 / 越界推断 / 机械编号 等。
- `handling_direction`（处理方向，非改写）：
  - `revise`：说明“只清理对象”（具体到词/短语）+“不可丢失信息”（限定语、条件、证据等级）；
  - `keep`：说明“必须保护的功能”+“若脚本自动修复会损失什么”。
- **禁止**：`replacement` / `rewritten_text` / `suggested_text` 等改写字段；禁止把未命中句子列入处理对象。

## 3. evidence[]（evidence_map，更细三段式）

与 `result` 按 `candidate_id` 一一对应，由 `merge` 从材料索引自动回填：

```json
{
  "candidate_id": "C01-1",
  "anchor": {"text": "值得注意的是", "color": "yellow", "char_start": 10, "char_end": 16},
  "locator": {"paragraph": 3, "sentence": 2, "ref": "para:3;sent:2"},
  "quote": {
    "sentence": "……完整逐字句……",
    "context_before": "……前句……",
    "context_after": "……后句……"
  }
}
```

- `anchor.text`：高亮 span 的逐字内容；`char_start/char_end`：段内字符偏移（可复核锚点）。
- `locator.ref`：`para:{段落号};sent:{句号}`，段落/句号从 0 起，与 material_index 一致。
- `quote.sentence`：含候选的完整句逐字串，**必须来自原稿**，不得改写；取不到置 null 并记 gap。

## 4. material_index.json（/app/work/，脚本生成）

```json
{
  "case_id": "C01",
  "meta": {"genre": "…", "author_scope": "…", "locks": ["…"], "terminology": "…"},
  "sources": [{"type": "docx", "path": "…", "sha256": "…"}],
  "paragraphs": [{"idx": 0, "text": "…", "sentences": [{"idx": 0, "text": "…", "start": 0, "end": 20}]}],
  "candidates": [
    {
      "candidate_id": "C01-1",
      "anchor_text": "…",
      "highlight_color": "yellow",
      "locator": "para:3;sent:2",
      "sentence_quote": "…",
      "context_before": "…",
      "context_after": "…",
      "gap": null
    }
  ],
  "gaps": [], "errors": [], "degradations": []
}
```

- `candidates` 由两路合并：docx 黄色高亮锚点（文档顺序）+ JSON 脚本候选清单（按文本/顺序匹配）。
- 脚本命中但无法定位的候选保留原编号，`locator/quote` 置 null，`gap` 注明原因。
- `quote` 规则：逐字原文；解析失败标 `[无法解析]`；禁止用文件名或领域标签补写。

## 5. 取值与状态语义

| status | 条件 |
|-|-|
| `complete` | result 非空、候选全覆盖、无越界、无悬空、无缺口，evidence/check 全通过 |
| `partial` | 有可用产出但存在缺项、无法定位、冲突或超长未处理部分 |
| `insufficient_evidence` | 无候选锚点/候选清单，或无原稿文本 |
| `input_error` | 坏 JSON / 坏编码 / 缺输入，但脚本仍写合法结果 |
| `failed` | 工具失败且无法产出主结果 |

`uncertainties` 必须覆盖所有 `[待确认]` / `[缺失]` / `[冲突待确认]` / `[无法解析]` 标记。
