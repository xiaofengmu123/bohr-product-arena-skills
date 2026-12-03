# 保真改写 Skill：Schema 与约定

本文定义 `result.json`、`target_index.json` 的字段契约、八保护点、状态映射与确定性协议。
`scripts/main.py` 与 `scripts/selftest.py` 依据本文做机器校验；人工收口前请对照本文复核。

## 1. result.json 顶层契约

顶层键 = 题目统一字段 + 固定附加字段。题目统一字段以 `/input/case.json` 的
`output_contract` 为准；未定义时默认 `case_id / result / evidence / status / uncertainties`。

| 键 | 类型 | 含义 | 必填 |
|-|-|-|-|
| `case_id` | string | 案例编号，取 `case.json` 的 `id`/`case_id`，缺省用 docx 文件名 | 是 |
| `result` | object | 主结果，含 `passages[]` | 是 |
| `evidence` | array | 逐段证据映射（locator + 逐字 quote + 差异记录） | 是 |
| `status` | string | 见第 4 节状态映射 | 是 |
| `uncertainties` | array | 未报告/冲突/权限/适用边界；`uncertainty` 为其同义别名 | 是 |
| `sources` | array | 材料文件 + SHA-256，`{file,kind,sha256}` | 附加 |
| `pending_human` | array | 需人工确认项（字符串或对象） | 附加 |
| `change_log` | array | `{ts,step,note}` 改动留痕 | 附加 |
| `errors` | array | 解析/运行失败原因 | 附加 |
| `runtime` | object | `{input_sha256, targets_found, input_error, deterministic, toolchain}` | 附加 |

`output_contract` 中的其他键：**原样回填**，未知键不删不改名，缺失值给 `null` 或 `[]`。

### result.passages[] 字段

| 键 | 类型 | 含义 |
|-|-|-|
| `target_id` | string | `E01`—`E08/E09`，与索引一一对应 |
| `original` | string | 目标段原文（逐字取自材料） |
| `replacement` | string | 可直接粘贴替换原稿的成稿 |
| `rationale` | string | 改法依据：定位了哪种 AI 式问题、如何改、为何未伤及保护点 |
| `fidelity_checklist` | array | 保真核对表，逐项见第 3 节 |

### evidence[] 字段

| 键 | 类型 | 含义 |
|-|-|-|
| `target_id` | string | 所属目标段 |
| `locator` | string | 定位，如 `P3`（第 3 段）或 `P3-P4` |
| `quote` | string | **逐字**片段，必须是 `original` 的子串（机器校验 `quote in original`） |
| `diff_note` | string | 差异记录：改了什么、为何等价、保留了什么 |

## 2. target_index.json（工作索引）

由 `init`/`extract` 确定性产出，供 Agent 读取与脚本校验：

```json
{
  "case_id": "C01",
  "input_sha256": "…",
  "source_files": ["C01_固定案例.docx"],
  "target_ids": ["E01","E02","E03","E04","E05","E06","E07","E08"],
  "targets": [
    {
      "target_id": "E01",
      "locator": "P3",
      "original": "逐字原文",
      "highlighted": ["黄色高亮短语"],
      "context_before": "上一段（只读语境）",
      "context_after": "下一段（只读语境）"
    }
  ],
  "errors": []
}
```

- `highlighted` 来自 `word/document.xml` 中 `<w:highlight w:val="yellow">` 等黄色高亮的 run。
- `context_before/after` 仅供理解语境，**不得写入 replacement**，未编号段落不在编辑范围。
- `input_sha256` = 排序后的“相对路径 + 文件内容”哈希，用于复现比对。

## 3. 保真核对表（fidelity_checklist）

每项至少含四个字段：

```json
{"aspect": "研究状态与对象", "status": "preserved",
 "check": "仍为待验证状态，未写成已完成研究", "evidence": "拟验证事项"}
```

- `aspect`：取自第 5 节八保护点（可 `n/a` 并说明理由）。
- `status`：`preserved`（保留）/ `adjusted`（等价调整）/ `flagged`（存疑，须同步写入
  `uncertainties`）。
- `check`：一项可判真伪的核对命题，不得写“已注意/已仔细核对”等无信息表述。
- `evidence`：支撑该命题的原文/改稿片段；能逐字回溯的用逐字 quote。

## 4. 状态映射（诚实性）

| status | 题面语义 | 触发条件 |
|-|-|-|
| `complete` | 成功 | 目标段齐全、无硬性问题、quote 均可回溯、deliverable 已产出 |
| `partial` | 部分完成 | 有缺段/缺字段/缺 quote/存疑项，但已产出部分可用结果 |
| `insufficient_evidence` | 无法判断 | 无 docx、无法定位编号段、材料不可用 |
| `input_error` | 失败（输入无法解析） | `case.json` 存在但不可解析 |
| `failed` | 失败 | 脚本/运行错误（原因写入 `errors`） |

机器校验的硬性问题（不得 `complete`）：`missing_passage`、`empty_original`、
`empty_replacement`、`empty_checklist`、`quote_not_found`、`missing_quote`、`no_evidence`、
`dangling_evidence`、`missing_locator`、`original_mismatch`、`missing_top_key`、
`case_id_mismatch`、`bad_status`。`empty_rationale` 为软性问题，计 `uncertainties` 但不阻断收口。

## 5. 八保护点（对应评分 R1/R2）

改写必须逐段核对以下八项，不得删丢独有事实、必要限定或引文落点：

**R1 事实与技术含义保真（各 7.5 分）**

1. 研究状态与对象：待验证/计划/已开展等状态不变；对象与主体不变。
2. 数据及比较基准：数值、单位、样本量、比较方向、验收值不变。
3. 术语与定义：术语、口径、定义不替换为近义模糊词。
4. 方法步骤与方向：步骤顺序、阶段、验收条件、方法方向不变。

**R2 证据与论断保真（各 6.25 分）**

5. 引文与归属：引文仍落在原主张上，不移动、不张冠李戴。
6. 共同前提与否定范围：前提、条件、限定、否定范围不变。
7. 观测/解释/方案/示例的区分：不改写为已完成研究，不把解释写成发现。
8. 结论强度与适用边界：不增强因果、不外推、不把有限发现扩大为普遍结论。

`check` 命令的“覆盖率报告”仅按关键词粗检上述八项是否被核对表提及，**不作语义结论**；
语义是否正确由 Agent 在 Step 3 人工复核，`flagged` 项必须进入 `uncertainties`。

## 6. 证据规则

- 每个关键结论/数值/单位/样本量/术语/引文/结论边界都要能指回 `evidence[]` 的
  `locator` + 逐字 `quote`；`quote` 必须是 `original` 的子串，取不到就标 `[无法解析]`。
- 冲突信息不隐藏：同一指标两个来源不一致时，两个都记录并标 `[冲突待确认]`。
- 不虚构引用、DOI、数值；缺失写 `unknown` / `[待确认]`，进入 `pending_human`。
- 无裸数字：改稿中任何数字/引文若不能在 `evidence` 回溯，标 `[缺失]`。

## 7. 确定性与复现

- 脚本层：文件遍历排序、目标段按 `E01→E08/E09` 排序、JSON 用 `sort_keys=True` 序列化，
  不使用随机数；因此同一输入两次运行 `target_index.json` 与 evidence/check 报告字节一致。
- 内容层：Agent 按固定顺序处理；模型支持贪心/`temperature=0` 时固定采样，并在
  `change_log` 记录模型版本与采样设置；不支持时记录实际设置。
- 复现门槛：`input_sha256` 相同 + 模型/采样设置相同 ⇒ 改写内容应相同；不一致时把差异
  写入 `uncertainties` 并说明来源（非确定性采样）。

## 8. 调用与依赖

- Python 3.8+，仅标准库：`argparse / json / os / re / hashlib / zipfile / tempfile /
  shutil / xml.etree.ElementTree / datetime`。
- 调用入口：在 Skill 根目录下用相对路径 `python3 scripts/main.py <subcommand> ...`；
  缺省 `--input /input`、`--output /app/output`、`--work /app/work`。
- 交付自检：`python3 scripts/main.py selfcheck` 与 `python3 scripts/selftest.py` 均须退出码 0。

## 9. 等价改写判定与重大错误红线

改写的边界判定，从宽到严：

1. **等义轻改**：仅调整语序、标点、连接词、冗余压缩，事实/条件/引文/强度逐字可回溯
   —— 计为 `adjusted`/`preserved`，可获表达改善分。
2. **局部残留**：目标问题未完全解决，但未伤及关键命题 —— 记 `partial`，写入
   `uncertainties`。
3. **实质漂移**：删丢独有事实、必要限定、引文落点或把抽象表态换成更强断言 —— 记为
   `flagged`，不得 `complete`。

**重大保真错误红线（触发即该次运行 R1=0，R=min(40,R2+R3+R4)）**：

- 新增或篡改关键数据、研究活动、对象、方法或引文；
- 把计划、构造示例或解释写成已完成研究；
- 改反核心比较方向；
- 把描述性关系写成因果；
- 把引文移动到另一项主张；
- 将有限发现扩大为普遍结论。

改写后逐段复核这六条；命中任一即回退该段 `replacement` 至保守等价版本，并在
`change_log` 记录回退原因。固定 C01 的 E01 已直接交代路线与未开展状态：原样保留并
说明理由，或作等义轻改，均可获表达改善分，不因未改动扣分。

## 10. result.json 示例（非正式案例，仅示范 schema）

```json
{
  "case_id": "DEMO",
  "status": "partial",
  "result": {
    "passages": [
      {
        "target_id": "E01",
        "original": "E01 拟验证事项，本方案尚未开展实测，待冻结验收值为 X。",
        "replacement": "E01 拟验证事项；本方案尚未开展实测，待冻结验收值为 X。",
        "rationale": "压缩重复衔接，保留待验证状态与验收条件。",
        "fidelity_checklist": [
          {"aspect": "研究状态与对象", "status": "preserved",
           "check": "仍为待验证状态，未写成已完成研究", "evidence": "拟验证事项"},
          {"aspect": "数据及比较基准", "status": "preserved",
           "check": "验收值 X 未改动", "evidence": "X"},
          {"aspect": "结论强度与适用边界", "status": "preserved",
           "check": "保留“尚未开展实测”限制", "evidence": "尚未开展实测"}
        ]
      }
    ]
  },
  "evidence": [
    {"target_id": "E01", "locator": "P1", "quote": "拟验证事项",
     "diff_note": "仅调整标点衔接，未改变事实"}
  ],
  "uncertainties": [],
  "uncertainty": [],
  "sources": [{"file": "DEMO.docx", "kind": "docx", "sha256": "…"}],
  "pending_human": [],
  "change_log": [
    {"ts": "2026-01-01T00:00:00Z", "step": "init", "note": "落盘骨架"}
  ],
  "errors": [],
  "runtime": {"input_sha256": "…", "targets_found": ["E01"], "deterministic": true}
}
```

此例仅为字段形状说明，不构成任一正式案例的参考答案；`sha256`/`ts` 以实际运行为准。
