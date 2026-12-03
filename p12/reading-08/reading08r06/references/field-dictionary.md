# 字段字典与受控词表

本文档定义本 Skill 的标准断言结构与全部受控词表，是 `result.json` 与中间产物的字段口径。契约字段（来自 `/input/case.json` 的 `output_contract`）原样回填，不在此处重定义；当契约缺失时，回退到本文档的 `assertions` / `evidence_map` / `answer_summary` 三字段。

## 1. 顶层 result.json

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `case_id` | string | 是 | 输入案例标识，取自 case.json，缺失时为 `unknown` |
| `<契约字段>` | 依契约 | 是 | `output_contract` 的每个键原样回填，缺值 `null`/`[]`/`{}`，不改名不删键 |
| `status` | string | 是 | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `assertions` | array | 是 | 原子断言列表（主产物） |
| `evidence_map` | array | 是 | 断言到证据的扁平映射 |
| `answer_summary` | string | 是 | 人类可读结论摘要 |
| `sources` | array | 是 | 来源元数据 |
| `uncertainty` | array | 是 | 不确定项与缺口 |
| `pending_human` | array | 是 | 需人工接管的位置 |
| `change_log` | array | 是 | 每步操作留痕（seq/ts/step/action/note） |
| `errors` / `degradations` | array | 是 | 硬错误与降级记录 |
| `runtime` | object | 是 | 预算与确定性说明（不编造分数） |

`status` 语义：`ok` 断言齐备且无未决缺口；`partial` 有部分产出但存在缺口；`insufficient_evidence` 材料不足；`input_error` 输入无法解析。

## 2. 断言对象（assertions[] 元素）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `assertion_id` | string | 是 | 稳定唯一标识，格式 `A0001` |
| `text` | string | 是 | 单主体+单关系+单对象的原子句 |
| `subject` | object | 是 | `{name, type}` 主体 |
| `predicate` | object | 是 | `{relation_type, polarity}` 关系与极性 |
| `object` | object | 是 | `{name, type}` 客体 |
| `scope` | object | 是 | `{conditions[], quantifiers[], comparison}` 条件/量词/比较参照 |
| `evidence` | object | 是 | 见第 4 节 |
| `support_level` | string | 是 | 见受控词表 |
| `confidence` | string | 是 | `high` / `medium` / `low` |
| `confidence_basis` | string | 否 | 置信度依据（如直接数值、间接推断） |
| `source` | string | 是 | 指向 `sources[].source_id` |

原子性判据：一条断言只含一个主体、一个关系、一个客体；并列、因果、转折复合句必须拆分；条件与限定移入 `scope`，不得留在 `text` 里堆砌。

## 3. 受控词表

**relation_type**（关系方向决定断言真假方向，禁用自由文本）：

`asserts`（断言/陈述）、`reports`（报告）、`finds`（发现）、`observes`（观测）、`measures`（测得数值）、`defines`（定义）、`proposes`（提出）、`hypothesizes`（假设）、`compares`（比较）、`causes`（因果）、`increases`（上升）、`decreases`（下降）、`correlates`（相关）、`predicts`（预测）、`negates`（否定）、`describes`（描述）、`evaluates`（评估）、`other`。

**polarity**：`positive` / `negative` / `neutral`。

**support_level**：

- `direct`：证据片段直接陈述该断言；
- `indirect`：需一次以上推理才成立；
- `unsupported`：找不到支撑片段，保留断言并说明；
- `not_reported`：原文未报告，不得写成事实。

**confidence**：`high`（直接证据、数值一致）、`medium`（间接推断、局部冲突已标注）、`low`（单源、上下文不足）。

**evidence_type**：`direct` / `indirect` / `figure` / `table` / `formula` / `caption` / `metadata` / `none`。

## 4. evidence 对象

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `quote` | string | 是 | 原文逐字片段，禁止改写、禁止拼接成新句 |
| `locator` | string | 是 | 稳定定位 `文件#p页.par段`，必须存在于 `evidence_corpus.jsonl` |
| `evidence_type` | string | 是 | 见受控词表 |
| `minimality` | string | 否 | 最小充分性说明，如「单句即含主体与数值」 |

最小充分性判据：删除引文任意子句后仍能支撑该断言，则该引文非最小，应缩短；反之若子句不能独立支撑，则为过度截断。跨图表证据用 `figure_model.json` 中 `figure_id` 补充定位。

## 5. sources 对象

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `source_id` | string | 是 | `S1`、`S2`…… 稳定标识 |
| `title` | string | 是 | 论文/材料标题，与原文一致 |
| `authors` | array | 否 | 作者名，缺则 `[]`，不编造 |
| `year` | int/string | 否 | 出版年，未报告则 `null` |
| `doi` | string/null | 否 | 仅当原文可见才填，不凭记忆补 |
| `version` | string/null | 否 | 版本/预印本号，未报告则 `null` |

同一来源去重后只保留一条；来源缺失字段写 `null`，不写「可能/大概」。

## 6. 中间表示（工作区 work/ 下）

| 文件 | 用途 |
|---|---|
| `input_manifest.json` | 输入扫描清单 |
| `plan.json` | 抽取计划：材料、段落数、目标字段、执行顺序 |
| `evidence_corpus.jsonl` | 带 locator 的逐段证据语料 |
| `figure_model.json` | 图/表/公式的题注、页码、渲染图路径 |
| `assertions/*.jsonl` | 增量写入的断言批次（可回放、可 diff） |
| `sources.json` | 来源元数据 |
| `answer.json` | 摘要/不确定性/待人工项及契约字段覆盖值 |

中间产物是本次设计的复核入口：任何最终字段都能沿 `result.json → 中间产物 → locator → 原文` 反向追溯；重复运行可对中间产物逐字节 diff。

## 7. 一次可复核追溯（示例，非正式案例）

以一条断言为例展示「最终字段 → 中间产物 → 原文」的反向链路（下为示意，非任何正式案例结果）：

1. `result.json` 中 `assertions[0].assertion_id = "A0001"`，`source = "S1"`，`evidence.locator = "paper.pdf#p3.par2"`。
2. 回溯 `work/assertions/b01.jsonl` 找到 A0001 的完整对象（含 `text`/`scope`/`confidence_basis`）。
3. 回溯 `work/evidence_corpus.jsonl`，按 `locator` 找到该段全文，核对 `quote` 是否为逐字子串。
4. 回溯 `work/sources.json` 的 `S1`，核对标题/作者/年份/DOI 与原文一致。
5. 若为图表证据，回溯 `work/figure_model.json` 的 `figure_id` 与 `rendered_images`，按页码复核渲染图。

复核判据：`quote` 必须是 `evidence_corpus.jsonl` 对应段落的逐字子串；`text` 的主谓宾方向与 `relation_type` 一致；来源字段缺失处为 `null` 而非臆测。重复运行后，`work/` 下中间产物与 `result.json` 应逐字节一致（时间戳取输入文件最大 mtime，无随机源）。
