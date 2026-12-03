# 字段字典与受控词表

本文定义本 Skill 产出的 `result.json` 结构、断言对象字段、受控词表、粒度与最小证据判据、去重合并规则、冲突处理与确定性规则。运行时若 `case.json` 提供 `output_contract`，则契约字段优先于本文的标准结构；契约缺失时回退到本字典。

## 1. result.json 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 必填。来自 `case.json` 的 `case_id` / `caseId` / `id`，取不到则用输入指纹 |
| `status` | string | 受控：`ok` \| `partial` \| `insufficient_evidence` \| `input_error` |
| `answer_summary` | string | 人类可读的结果摘要（含方法、结论、边界） |
| `<契约字段>` | 任意 | `output_contract` 的全部键原样回填，不改名、不删未知键，缺值 `null`/`[]` |
| `assertions` | array | 原子断言列表（契约缺失时的标准主产物） |
| `evidence_map` | array | `assertion_id → 证据` 的映射，便于逐条复核 |
| `sources` | array | 来源元数据，去重后按 `source_id` 升序 |
| `uncertainty` | array | 不确定项、未报告项、缺口、冲突 |
| `errors` | array | 运行期硬错误（不致命） |
| `degradations` | array | 降级说明（编码、OCR、超限、缺字段等） |
| `pending_human` | array | 需人工接管或补录的位置 |
| `change_log` | array | 确定性步骤记录，元素含 `seq/step/action/note` |
| `runtime` | object | `run_id`、`tool_version`、`input_file_count`（全部确定性） |

## 2. 断言对象（assertions 元素）

| 字段 | 类型 | 说明 |
|---|---|---|
| `assertion_id` | string | 由 `sha256(来源+主体+关系+客体+scope+text)` 前 12 位生成，确定性 |
| `text` | string | 单一可判断真假的自然语言断言（原子句） |
| `subject` | string | 主体（单数、具体） |
| `relation` | string | 关系受控词（见 §3） |
| `object` | string | 客体/数值/结论 |
| `scope` | string | 条件、限定、量词、种群/实验条件，复合限定用 `; ` 分隔 |
| `source_id` | string | 指向 `sources` 中条目 |
| `evidence` | object | `{quote, locator, evidence_type, quote_verified}` |
| `support_level` | string | 受控（见 §4） |
| `confidence` | string | `high`/`medium`/`low`，由证据强度与来源可信度决定 |
| `notes` | string | 可选，说明拆分或推断理由 |
| `merged_from` | array | 可选，合并前的重复断言 id |

`evidence` 子对象：
- `quote`：逐字证据片段（不得改写、不得用省略号替代关键内容）
- `locator`：原文位置，格式见 §5
- `evidence_type`：`direct`（直接支撑）\| `indirect`（需一步推理）\| `context`（背景）\| `figure`（图表）\| `table`（表格）
- `quote_verified`：由 `finalize` 自动核验 `quote` 是否确为 `locator` 指向文本的子串（true/false）

## 3. 关系受控词表（relation）

| 词 | 含义 |
|---|---|
| `reports` | 作者报告/陈述某结论 |
| `shows` | 实验或数据表明 |
| `measures` | 测得数值/指标 |
| `increases` | 使…升高 |
| `decreases` | 使…降低 |
| `correlates` | 与…相关 |
| `causes` | 因果（谨慎使用，仅当原文明示因果） |
| `compares` | 比较（高于/低于/优于/等于） |
| `no_association` | 无关联/无显著差异 |
| `has_property` | 具有某属性/特征 |
| `consists_of` | 组成/包含 |
| `is_instance_of` | 类别归属 |
| `uses_method` | 使用的方法/材料/数据集 |
| `derives_from` | 来源于/推导自 |
| `located_at` | 定位于某节/图/表/字段 |
| `defines` | 给出定义 |
| `predicts` | 预测/推测（区别于事实） |

## 4. support_level 受控词

| 词 | 含义 |
|---|---|
| `supported` | `quote` 直接支撑且已核验 |
| `partial` | 证据只支撑部分内容，或仅间接支撑 |
| `unsupported` | 未能找到支撑片段 |
| `not_reported` | 原文未报告该项（≠不存在，≠相反） |
| `conflicting` | 多来源/多处片段互相矛盾 |

## 5. locator 格式

- 文本材料：`<相对路径>#L<行号>`（1 起，行内可加 `:col`）
- PDF：`<相对路径>#p<页>.par<段>`（页从 1 起，段从 1 起）
- 图表：`<相对路径>#p<页>.fig<序号>` 或 `#p<页>.tab<序号>`

所有 locator 必须指向 `work/evidence_corpus.jsonl` 中真实存在的条目；无法定位时写 `pending_human`，不得伪造页/段号。

## 6. 原子性（拆得细）判据

- 一条断言 = 单主体 + 单关系 + 单客体；并列、转折、因果、比较双臂等复合句必须拆分。
- 条件/限定/量词不丢失，移入 `scope`；比较类断言保留「被比较物 + 参照物 + 方向」。
- 不得把整段摘要塞进 `text`；拆分后每条仍可独立判断真假。
- 允许 `located_at` / `uses_method` / `defines` 等元信息断言，但同样遵守原子性。

## 7. 最小证据（对得上）判据

- `quote` 为最小充分片段：能独立支撑该断言的最短原文片段，不整段复制。
- 直接证据优先；只有原文需推理才能连接时才标 `indirect` 并在 `notes` 写明推理步骤。
- 数值断言必须把数值写进 `object` 或 `quote`，并保留单位与条件。
- `quote_verified=false` 或 `support_level=unsupported` 时，断言保留但进入 `uncertainty`，不得删除。

## 8. 去重与合并规则

- 归一化键 = `(source_id, 归一化subject, relation, 归一化object, 归一化scope)`；归一化 = 去标点、空白折叠、小写。
- 键相同 → 合并为一条：保留证据最充分者，其余 id 记入 `merged_from`，并写 `change_log` 一条 `merged_duplicates`。
- 键不同但同主体同关系、客体冲突 → 两条都保留，各标 `support_level=conflicting`，并在 `uncertainty` 记 `source_conflict`。

## 9. 来源元数据（sources 元素）

| 字段 | 说明 |
|---|---|
| `source_id` | 确定性 id（`s` + 归一化文件名哈希前 10 位） |
| `file` | 材料相对路径 |
| `kind` | `pdf` \| `text` |
| `title` | 论文/材料标题；仅当材料中确实提取到时填写 |
| `authors` | 数组；未提取到为 `[]`，不得编造 |
| `year` | 整数或 `null` |
| `doi` | 仅当材料中确有其值，否则 `null`；禁止凭记忆补 DOI |
| `version` | 版本或 `null` |
| `derivation` | `extracted` \| `filename` \| `agent`（说明来源依据） |

## 10. 确定性规则

- `run_id` = `sha256`（全部输入文件「相对路径 + 内容哈希」按字典序拼接）前 16 位。
- 所有列表按稳定键排序；`assertion_id`/`source_id` 均由内容哈希生成；`change_log` 用 `seq` 步进号而非墙钟时间。
- 同一输入、同一 Skill 版本运行两次，`result.json` 字节级一致（`selftest.py` 自动核验）。
- 任何随机、时间、进程号、临时路径都不得写入最终产物。
