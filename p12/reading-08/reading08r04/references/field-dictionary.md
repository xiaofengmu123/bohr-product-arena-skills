# 字段字典与受控词表

本文件定义 `result.json` 的字段语义、断言语料 schema、受控词表与置信度判据。所有字段名、词表值都是机读字符串，不得用自由文本替代。

## 1. 顶层字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `case_id` | string | 是 | 从 `/input/case.json` 原样取得；取不到则写 `""` 并在 `errors` 注明 |
| `status` | string | 是 | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `<output_contract 字段>` | 按契约 | 是 | 题目契约的每个键**原样回填**，缺值给 `null`/`[]`/`{}`，不改名、不删未知键 |
| `assertions` | array | 契约缺失时 | 原子断言列表（契约未指定断言字段时作为主产物） |
| `evidence_map` | array | 契约缺失时 | 断言到证据的映射（证据未并入 assertions 时使用） |
| `answer_summary` | string | 契约缺失时 | 人类可读的结论摘要 |
| `sources` | array | 是 | 来源元数据列表，每条含 `source_id` |
| `uncertainty` | array | 是 | 不确定项与缺口，每条含类型标记（见 §6） |
| `limitations` | array | 是 | 本 Skill/本轮运行的已知局限，如实标注（见 §7） |
| `pending_human` | array | 是 | 需人工接管/确认的条目 |
| `change_log` | array | 是 | 操作留痕，每条含 `ts/step/action/note` |
| `errors` / `degradations` | array | 是 | 硬错误与降级记录 |
| `runtime` | object | 否 | 运行环境信息（python 版本等） |

## 2. 断言条目 schema（每条 assertion）

```json
{
  "assertion_id": "a001",
  "text": "单一、可独立判断真假的断言句",
  "subject": {"type": "entity|method|quantity|claim", "name": "主体名"},
  "relation": "受控词表值（§4）",
  "object": {"type": "entity|method|quantity|claim", "name": "客体名或值"},
  "scope": "条件、限定、量词、适用人群/时间/样本量，保留在原文语境中",
  "evidence": {
    "quote": "逐字引用的最小充分片段",
    "locator": "材料相对路径#p3.par2（或 #par1）",
    "evidence_type": "direct | indirect | contextual | none"
  },
  "support_level": "supported | partially_supported | unsupported | not_reported | conflicting",
  "confidence": {"level": "high|medium|low|none", "score": 0.0, "basis": "一句话说明依据"},
  "source": "sources 列表中的 source_id",
  "uncertainty_refs": ["uncertainty 列表中相关条目的 id，可空"]
}
```

规则：

- **原子性（拆得细）**：一条断言只含一个主体 + 一个关系 + 一个客体；并列、因果、让步、比较多臂等复合句必须拆分。条件/限定放 `scope`，不并入 `text`。
- **最小充分证据（对得上）**：`quote` 必须逐字复制原文，长度只取足以支撑该断言的片段；不得整段塞入。`evidence_type=direct` 表示 quote 原样支撑整条断言，`indirect` 表示需一步推理，`contextual` 表示仅提供背景/范围，`none` 表示未找到片段。
- **来源链路（追得回）**：`source` 必须指向 `sources` 中真实存在的 `source_id`；`locator` 必须能在 `evidence_corpus.jsonl` 或原文中定位（图表/页级定位允许，但要在 `uncertainty_refs` 或 evidence 备注说明）。

## 3. sources 条目 schema

```json
{
  "source_id": "src001",
  "title": "论文标题（仅当材料中实际出现）",
  "authors": ["...（仅当材料中实际出现）"],
  "year": "年份（仅当材料中实际出现）",
  "doi": "DOI（仅当材料中实际出现）",
  "version": "版本/预印本标识（仅当材料中实际出现）",
  "file": "材料相对路径"
}
```

**铁律：材料里没有的元数据一律不写，或写 `null` 并在 `uncertainty` 标注 `not_reported`。绝不编造 DOI、作者、年份。**

## 4. relation 受控词表

| 值 | 含义 | 典型句式 |
|---|---|---|
| `affirms` | 主张/断言成立 | “本文提出/表明/认为…” |
| `quantifies` | 数值/量化结果 | “准确率为 90%”“平均差异为 1.2” |
| `compares` | 比较（保留两臂与参照物） | “A 优于 B”“显著高于” |
| `causally_relates` | 因果 | “X 导致 Y”“由 X 引起” |
| `identifies` | 识别/定义/命名 | “该方法被定义为…” |
| `associates` | 相关/关联（非因果） | “A 与 B 相关” |
| `predicts` | 预测/预期 | “模型预测…” |
| `reports` | 观测/报告事实 | “研究观察到了…” |
| `locates` | 定位/来源位置 | “数据来自…”“见第 3 页图 2” |

## 5. support_level 与 confidence 判据

| support_level | 触发条件 | confidence.level | score 区间 |
|---|---|---|---|
| `supported` | `direct` 证据原样支撑整条断言 | high | 0.80–1.00 |
| `partially_supported` | `indirect` 或证据只支撑部分要素 | medium | 0.50–0.79 |
| `unsupported` | 有断言但未找到支撑片段 | low | 0.30–0.49 |
| `not_reported` | 材料未报告该信息 | none | 0.00–0.29 |
| `conflicting` | 两个来源/片段不一致 | 视冲突证据而定 | 按证据计，并在 `uncertainty` 标 `source_conflict` |

`confidence.basis` 必须写清一句判断依据（如“quote 直接给出该数值”），不得空。

## 6. uncertainty 条目与类型

```json
{"uncertainty_id": "u001", "type": "not_reported", "claim_ref": "a003", "note": "材料未报告该样本量"}
```

受控类型：`not_reported`（未报告）、`insufficient_evidence`（证据不足）、`source_conflict`（来源冲突）、`extrapolation`（外推/间接推论）、`unverifiable`（无法核验，如图表 OCR 失败）。

## 7. limitations 条目

```json
{"limitation_id": "l001", "scope": "正文文字层", "note": "仅提取了 PDF 文字层，图表内数字未 OCR"}
```

用于如实标注：材料覆盖范围、工具/解析限制、方法论边界、未处理部分。**缺数据写限制，不编造数值。**

## 8. 拆解演示（示例，合成文本，非任何真实论文）

> 原句（合成）：“在 120 名 2 型糖尿病患者中，新药使糖化血红蛋白平均下降 1.8%（95%CI 1.2–2.4，p<0.001），且不良事件发生率与安慰剂组相当（12% vs 13%）。但该试验未报告长期死亡率。”

这条复合句应拆成至少 4 条原子断言，而非整段塞进一个字段：

| assertion_id | text（原子句） | relation | scope | evidence_type | support_level |
|---|---|---|---|---|---|
| a001 | 研究纳入 120 名 2 型糖尿病患者 | `reports` | 样本基线 | direct | supported |
| a002 | 新药使糖化血红蛋白平均下降 1.8% | `quantifies` | 与基线相比 | direct | supported |
| a003 | 下降幅度 95%CI 为 1.2–2.4，p<0.001 | `quantifies` | 统计推断 | direct | supported |
| a004 | 不良事件发生率新药组 12% 与安慰剂组 13% 相当 | `compares` | 双臂：新药 vs 安慰剂 | direct | supported |
| a005 | 试验未报告长期死亡率 | `reports` | — | none | not_reported |

对应地：a005 需在 `uncertainty` 记 `{"type":"not_reported","claim_ref":"a005","note":"材料未报告长期死亡率"}`，并可在 `limitations` 记 `{"scope":"结局指标","note":"长期死亡率未报告，无法据此判断生存获益"}`。**比较句（a004）必须保留两臂与参照物；统计量（a003）保留置信区间与 p 值；未报告项（a005）不写成“无差异”。**

