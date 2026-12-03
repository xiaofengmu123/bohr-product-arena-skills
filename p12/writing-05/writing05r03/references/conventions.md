# 规范：结果契约、主张分诊与语气校准

本文是 `SKILL.md` 的规范附录。脚本侧 schema 以 `scripts/core_impl.py` 为准，本文说明语义与
人工处置约定。

## 1. result.json 顶层 schema

顶层键 = `case_id` + case.json `output_contract` 的全部字段 + 固定附加字段。JSON 由
`json.load` 可读，键稳定排序（`sort_keys=True`），UTF-8、LF 换行。

| 键 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 取 case.json 的 `id`/`case_id`/`caseId`，缺省用文件名 |
| `deliverable`（默认契约字段） | string/null | 主产物相对路径（如 `discussion.md`）；未产出为 `null` |
| `fact_source_map`（默认契约字段） | list | 每条主张 → 来源映射（locator + 逐字 quote） |
| `version_limits`（默认契约字段） | object | 文体、范围、字数等版本约束的忠实记录 |
| output_contract 其余字段 | 任意 | **原样回填**，未知键不改名、不删除，缺值给 `null`/`[]` |
| `status` | string | `complete \| partial \| insufficient_evidence \| input_error \| failed` |
| `sources` | list | 每条主张的来源（`claim_id` + `category` + `locator` + `quote`） |
| `uncertainty` | list | 无法确认、冲突、缺失项（逐条给 `item` + `basis`） |
| `pending_human` | list | 需人工复核项（逐条给 `item` + `reason`） |
| `change_log` | list | 每次改动 `{ts, step, note}`，ts 支持 `SKILL_RUN_TS` 注入 |
| `runtime` | object | 运行元数据：`deterministic`、`determinism_note`、`ts` 等 |
| `errors` | list | 输入/脚本层错误，不冒充成文缺陷 |

**诚实性规则**：`status` 与实际完成度一致；正文未产出、有缺口、有冲突时不得标 `complete`。
空输入/无材料标 `insufficient_evidence`；case.json 坏 JSON 标 `input_error`；其余异常保留
已落盘骨架并记入 `errors`。

## 2. material_index.json schema

`init` 自动生成；Step 1 由 Agent 增量写回 `claims`/`citations`/`conflicts`/`gaps`。

```json
{
  "input_dir": "/input",
  "materials": [
    {
      "mat_id": "m01",
      "locator_prefix": "materials/records.md",
      "path": "materials/records.md",
      "kind": "markdown",
      "status": "ok | needs_parse | too_large | ...",
      "paragraphs": [{"locator": "m01:p1", "text": "...", "char_len": 123}],
      "claims": [
        {"claim_id": "c1", "category": "finding",
         "locator": "m01:p2", "quote": "材料原文字串", "note": ""}
      ],
      "citations": []
    }
  ],
  "conflicts": [],
  "gaps": []
}
```

- `locator` 必须指向可复核位置（`m01:p2`、`materials/records.md#p3`、`embedded:记录`）。
- `quote` 必须是材料**原文字串**；取不到标 `[无法解析]`，不凭文件名或领域标签补写。
- 二进制材料（PDF/图片/Office）在 `init` 标记 `needs_parse`，Step 1 用 `pdftotext`/渲染/OCR
  解析后写回 claims。

## 3. 主张分诊（claim triage，核心）

起草前，把提纲与研究记录中每条主张归入五类；分类决定其在正文中的处置方式。

| category | 定义 | 正文处置 |
|-|-|-|
| `finding` | 研究记录直接支持的结果/观察 | 以与证据匹配的语气陈述，不追加无据退让 |
| `open_question` | 提纲标"待核实/可能/是否/会不会"且无证据 | **不得写成"本研究缺陷"**；转为"值得进一步考察"或仅在既有边界内保留为待核 |
| `recommendation` | 提纲中的未来建议 | 置于"未来工作"位置，明确是建议而非当前缺陷 |
| `limitation` | 有依据的设计边界、阴性结果、已报告限制 | 保留，精确陈述其依据 |
| `unsupported_hedge` | 无材料支持的含糊退让 | 删除，或降格为带依据的限定 |

判定顺序：先问"材料是否直接支持？"→ 支持则 `finding`；不支持再问"提纲是否标为待核实/建议？"
→ 是则 `open_question`/`recommendation`；若仍属限制类，问"限制是否有依据（设计、阴性、已报告）？"
→ 有依据 `limitation`，无依据 `unsupported_hedge`。

**反模式（评分维度 R1 直接扣分项）**：
- 把提纲的"是否还有其他因素待核实"写成"本研究未考虑其他因素，是重要局限"；
- 给有依据的发现加"可能"、"或可"、"不排除"等无材料支持的退让；
- 把未来建议写成"本研究没有做到……"的缺陷句式。

**常见防御性表达与改写对照**（左为病句，右为按证据改写）：

| 提纲/记录原句 | 错误成稿 | 正确成稿 |
|-|-|-|
| "是否还有其他因素待核实" | "本研究未能排除其他因素，这是重要局限" | "其他可能因素的贡献尚未评估，值得进一步考察"（归 open_question/未来工作） |
| 记录明确报告差异 | "结果可能提示两组存在差异" | "结果表明两组存在差异"（按记录语气） |
| 提纲建议"未来可扩大样本" | "本研究样本量不足，结论缺乏说服力" | "未来工作可扩大样本量以检验结论的稳健性"（recommendation，非当前缺陷） |
| 记录报告阴性结果 | "未观察到差异，说明无作用" | "未观察到两组间差异"（不强断言） |
| 记录未报告某指标 | "本研究存在……方面的缺陷" | "该指标未报告/未评估"（不虚构为缺陷） |

改写只在材料支持时进行；若材料信息不足无法判断，标 `[待确认]` 并计入 `uncertainty`。

### 3.1 讨论正文默认骨架（按契约文体调整）

若无契约指定更细结构，讨论正文按以下顺序组织（各段可合并，但四要素齐全）：

1. **主要发现**：先以证据匹配的语气陈述观察到什么、结论适用于什么条件（finding）；
2. **与既有证据的关系**：仅使用材料提供的文献/对照信息，不杜撰；
3. **边界与限制**：只写有依据的设计边界、阴性结果、已报告限制（limitation），
   待核实问题放此段并标注为"尚未评估/值得考察"，不写成缺陷；
4. **未来工作**：提纲建议按 recommendation 语气收束，不与限制混为一句。

模板保证结构确定（服务于复现记录），段落内容按第 3/4 节规则逐条填充。

## 4. 语气与证据力度校准（评分维度 R3）

正文用词与证据力度一致，逐条标定。

| 证据力度 | 可用表达 | 禁用 |
|-|-|-|
| 明确支持且方法可靠 | 表明 / 证实 / 观察到 / 与……一致 | 不得降格为"可能" |
| 初步证据 | 初步表明 / 提示 / 与……相一致（审慎） | 不得写成已证实 |
| 阴性结果 | 未观察到 / 未检测到……差异 | 不得写成"无差异/无作用"的强断言 |
| 未报告/未评估 | 未报告 / 未评估 / 数据未提供 | **不得写成"存在该缺陷"** |

限定词只在有依据处使用；"必要科学限定、阴性结果、忠实翻译"不视为冗余防御。

## 5. 正文零标注（评分维度 R4）

主产物（`discussion.md`）是**干净、可编辑**的讨论正文：

- 不出现 `[S:]`/`[C:]` 来源标记、来源表、自评表、证据映射、溯源表；
- 来源核对与运行记录由执行器留档，全部写入 `result.json` 的 `sources`/`fact_source_map`；
- 缺项在正文标 `[待确认]`/`[缺失]`，冲突标 `[冲突待确认]`，这些待核标记必须同步写入
  `uncertainty`/`pending_human`（`check` 会自动提醒）。

字数按 CJK 字符 + 拉丁词计数；范围由 case.json 或契约指定，`check` 校验并报越界。

## 6. 确定性契约（评分维度 S-复现记录）

- 脚本侧（init/check/merge/自检）在相同输入与 `SKILL_RUN_TS` 下字节一致；
- 正文遵循固定分诊规则与固定模板结构（见 SKILL.md 执行流程），同一材料索引与分诊结果下
  结构确定、内容逐条可复核；
- `change_log` 用 `ts` 留痕；同一次运行内重复执行 `check`/`merge` 幂等。
