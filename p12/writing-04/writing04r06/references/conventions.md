# 约定与 Schema（Conventions）

本包把“判断”沉淀为结构化中间产物，评审可逐层复核。核心不变量：

> `candidate_model.json` 是**单一事实源**；`result.json` 的 `result` 与 `evidence`
> 由它投影生成（`scripts/main.py merge`），二者与中间表示逐字一致。

## 1. 目录与文件职责

| 路径 | 职责 | 谁写 |
|-|-|-|
| `/app/work/material_extract.json` | Word 解析结果：段落、黄色高亮区间、候选锚点 | `init` |
| `/app/work/case_plan.json` | 案例执行计划：体裁、候选数、契约字段、保护清单 | `init` |
| `/app/work/candidate_model.json` | **单一事实源**：每候选四层模型与判断 | `init` 建骨架，Agent 填写 |
| `/app/work/evidence_report.json` | 候选模型完整性校验报告 | `validate` |
| `/app/work/check_report.json` | 覆盖/越界/一致性报告 | `merge`（投影后自动生成） |
| `/app/output/result.json` | 唯一交付产物（符合题面统一字段） | `init` 建骨架，`merge` 收口 |

## 2. result.json Schema（输出契约）

顶层 = `case_id` + 题面 output_contract 全部字段 + 固定附加字段。题面统一字段为
`case_id / result / evidence / status / uncertainties`；若 case.json 有
`output_contract`，以其为准，未知键不删、不改名、缺失值给 `null`/`[]`。

```jsonc
{
  "case_id": "C01",
  "result": [
    {
      "candidate_id": "C01-1",
      "verdict": "应保留",              // 仅 "应修改" | "应保留"
      "observed_features": ["强调语", "程度副词"],
      "contextual_function": "结论边界",
      "evidence": {
        "anchor_locator": "第4段",        // 回到原稿段落号
        "anchor_quote": "原文逐字串",       // 必须来自材料原文
        "context_quote": "所在段全文",      // 供复核语境
        "evidence_chain": "判断依据与证据链"
      },
      "handling_direction": {
        "action": "保留该限定语，不删除",
        "preserve": ["适用人群边界"]        // 应修改项 = 不可丢失信息；应保留项 = 必须保护对象
      }
    }
  ],
  "evidence": [                          // 扁平证据清单（与 result 一一对应）
    {"candidate_id": "C01-1", "locator": "第4段", "quote": "原文逐字串"}
  ],
  "status": "complete",                  // complete|partial|insufficient_evidence|input_error|failed
  "uncertainties": [],                   // 未报告/冲突/权限/适用边界；uncertainty 为兼容别名
  "uncertainty": [],
  "sources": [{"kind": "docx", "path": "...", "sha256": "..."}],
  "pending_human": [],
  "change_log": [{"ts": "...", "step": "...", "note": "..."}],
  "errors": [],
  "degradations": [],
  "runtime": {"started_at": "...", "ended_at": "..."},
  "artifacts": {}
}
```

- `verdict` 只取 `应修改`/`应保留` 二选一，禁止“视情况而定”“建议考虑”等第三值。
- `observed_features` 只描述脚本命中的表面形式（比较句/编号结构/强调语/连接词/
  程度排序……），**形式命中 ≠ 编辑结论**。
- `evidence.anchor_quote` 必须是材料原文字串；取不到标 `[无法解析]`，不凭文件名补写。
- `status` 诚实：任一候选缺二选一、缺 quote、缺依据，或存在越界候选，即为 `partial`；
  无输入为 `insufficient_evidence`；坏 JSON 为 `input_error`。

## 3. candidate_model.json Schema（中间表示，单一事实源）

每个候选的**四层模型**把“表面形式—语境功能—判断—保护集”显式分离，是本包与
“直接写 result.json”式打法的核心差异：

```jsonc
{
  "case_id": "C01",
  "source_docx": {"path": "...", "sha256": "...", "paragraph_count": 20},
  "candidate_count": 8,
  "candidates": [
    {
      "candidate_id": "C01-1",
      "anchor": {                       // 层1：定位与逐字锚点
        "locator": "第4段",
        "paragraph_index": 3,
        "quote": "原文逐字串",
        "start": 12, "end": 40,
        "color": "yellow"
      },
      "context": {                      // 层1 补充：语境窗口（C03 需回看更远）
        "paragraph_text": "...",
        "anchor_sentence": "...",
        "sentence_before": "...",
        "sentence_after": "...",
        "paragraph_before": "...",
        "paragraph_after": "..."
      },
      "formal_triggers": ["强调语"],      // 层2：脚本命中的表面形式（只描述）
      "observed_features": ["强调语"],
      "contextual_function": "结论边界",  // 层3：该表达在此语境实际承担的功能
      "load_bearing": true,              // 层3：删去是否丢失定义/条件/顺序/限定/边界
      "protected_elements": ["适用人群边界"],
      "verdict": "应保留",               // 层4：二选一结论
      "rationale": "证据链……",            // 层4：可回查依据（引用原文依据）
      "handling_direction": {           // 层4：只清理什么 + 不可丢失什么
        "action": "保留该限定语",
        "preserve": ["适用人群边界"]
      },
      "status": "judged"                // pending → judged →（merge 后进入 result）
    }
  ]
}
```

**填写约定**：

- 判断前先读 `anchor.quote` 与 `context`；`rationale` 必须引用原文依据，不能只复述规则。
- `load_bearing` 是核心判据：删去/改写后，若定义、适用条件、否定范围、方法顺序、
  证据限定、结论边界或章节功能有任何一项丢失 → `应保留`；否则（仅包装/连接/强调、
  无信息量）→ `应修改`。
- `verdict="应保留"` 时 `preserve` 写必须保护的正式功能；`verdict="应修改"` 时
  `preserve` 写改后仍不可丢失的信息（若确无，写 `[]` 并在 rationale 说明“无信息量”）。
- **不改写原文、不输出改写稿、不扩大候选范围**；候选之外全文评语不计分。

## 4. 判定规范（判据与保护清单）

### 4.1 五步判定（每候选固定执行）

1. **定位**：读 `anchor.quote` + `context`，确认候选所在句、相邻句/段；C03 回看
   `paragraph_before/after` 或更远。
2. **识别形式**：如实记录脚本命中的表面形式，明确“命中 ≠ 应修改”。
3. **确定语境功能**：纯连接/程度排序，还是定义/条件/否定/方法顺序/证据限定/结论边界。
4. **负载测试**：删去/改写后是否有不可丢失信息？有 → 应保留；无 → 应修改。
5. **边界与方向**：按 4.3/4.4 写 `handling_direction`，落到 `candidate_model.json`。

### 4.2 形式触发 ≠ 编辑结论

脚本能稳定定位“比较句、编号结构、强调语、程度副词、连接词、总结句”等形式，但无法判断
其语境功能。命中以下形式**不自动**判为应修改：例如用于因果限定的“相对而言”、用于方法
顺序的编号、用于证据限定的“可能/提示”、用于结论边界的“不足以支持”。判断依据永远是
该表达在**当前语境**中是否承载不可丢失信息。

### 4.3 常见保护锚点（→ 应保留）

| 功能 | 示例表达 | 为何必须保护 |
|-|-|-|
| 正式/操作性定义 | “本文定义 X 为……” | 删除会失去术语边界 |
| 适用条件 | “仅当……时”“除非……”“若……则……” | 删除会扩大适用范围 |
| 否定范围 | “不……”“无法……”“未观察到……” | 删除会反转结论强度 |
| 方法顺序 | “先……再……”“第一步/第二步” | 删除会破坏步骤依赖 |
| 证据限定 | “提示/可能/观察性/样本有限” | 删除会把结论说过头 |
| 结论边界 | “不足以支持”“尚不能外推”“在本样本内” | 删除会造成过度推断 |
| 章节功能 | 总结/过渡承担篇章结构 | 删除会破坏逻辑衔接 |

### 4.4 常见修改锚点（→ 应修改）

无负载连接词堆叠（“然而”“此外”“值得注意的是”成串出现）、无量化支撑的空泛强调
（“显著地”“极大地”无数据）、无比较基准的程度排序（“非常重要”无参照）、无递进的冗余
编号、与正文重复的包装性总结句。判“应修改”时，`action` 只描述清理的表面对象，
`preserve` 写明改后仍不可丢失的信息。

## 5. 兼容与别名

- `uncertainty`（单数）与 `uncertainties`（题面统一字段）保持同内容，兼容不同阅卷口径。
- 候选清单键名弹性识别：`candidates / candidate_list / candidateList / items / flagged`，
  兼容列表 / 字符串 / 字典，并支持 `input / task / case / data / payload` 嵌套。
- 候选对齐：逐字 quote 匹配优先，文档顺序兜底；清单缺失时按黄色高亮区间补建候选，
  并在 `uncertainties` 记录，不凭文件名/体裁标签补造文本。
- 脚本纯标准库（zipfile + ElementTree 解析 docx），`python3` 在 Windows 下可替换为
  `python`，路径均以命令行传入，不依赖当前工作目录。
