# 契约与格式规范（Conventions）

本文档是 SKILL.md 的补充：定义输入输出 schema、改写稿格式、证据溯源与论断力度码。
所有脚本按本规范解析；偏离规范会导致 `evidence`/`check` 报悬空或漂移。

## 1. 输入契约

运行时读取：

- `/input/case.json`：任务说明、材料（docx 路径 / docx base64 / 纯文本）、`output_contract`、`id`/`case_id`。
- `/input/task.md`：题目、评分与运行约定。

材料发现顺序（脚本 `init` 自动执行，模型无需手写）：

1. case.json 的 `documents` / `materials` / `files` / `attachments` 列表；
2. 单字段 `document` / `material` / `docx` / `docx_path` / `content` / `text` / `input`；
3. `/input/` 与 `/input/materials/` 下的 `.docx` 文件。

DOCX 用纯标准库 `zipfile + xml.etree` 解析，提取段落、黄色高亮（`w:highlight`）与 E 编号。
**不依据文件名或领域标签补造内容**；解析失败标 `[无法解析]`。

## 2. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全部字段 + 固定附加字段：

- `case_id`：来自 case.json 的 `id`/`case_id`/`challenge_id`，缺省用输入目录名；
- output_contract 字段：以 case.json 的 `output_contract` 为准（本题统一字段为 `result` / `evidence` / `uncertainties`）；未定义时默认这些字段；未知键原样保留、不改名、缺值给 `null`/`[]`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每段的来源（passage_id + locator + 原文 quote）；
- `uncertainty`：无法确认、冲突、缺失、待人工确认项（`uncertainties` 为原题字段，二者语义对齐）；
- `pending_human`：需人工确认项；
- `errors` / `degradations` / `runtime`：异常、降级、耗时；
- `change_log`：每次改动的 `ts`/`step`/`note`。

主产物 `/app/output/rewrites.md` 是可编辑 Markdown，逐段给出可直接替换的改写稿与保真核对表。

## 3. rewrites.md 格式（脚本解析约定）

```markdown
# 保真改写稿

## E01
- 原文: <该目标段逐字原文>
- 诊断: <套话|重复|机械结构|拔高|套式解释|抽象名词堆叠>
- 改写: <可直接替换的成稿，事实性断言挂 [S:claim_id]，引文挂 [C:key]>
- 理由: <为什么这样改，改变了什么、保留了什么>
- 力度: <code→code; code→code>   # 论断力度锁定，左右必须一致
- 范围: <仅改本段 | 本段+衔接调整（说明具体改动）>
- 待复核: <无 | 具体待核项>

## 证据映射
[S:e01_1] | E01 | <原文字串，必须是该段原文的子串>
[S:e01_2] | E01 | <原文字串>

## 参考文献
[C:1] <作者. 题目. 期刊 年份;卷(期):页. DOI>
```

约定：

- `## E01` 到下一个 `## EXX` 之间为该段；每行 `- 字段: 值` 为字段。
- `[S:claim_id]`：事实溯源标记，claim_id 唯一，必须在"证据映射"节有定义；quote 必须是对应目标段原文的**逐字子串**（脚本校验），取不到标 `[无法解析]`。
- `[C:key]`：引用标记，必须在"参考文献"节有定义，且真正支撑所在句，禁止装饰性引用。
- `力度` 行：每对 `左→右` 记录该论断在原文与改写中的力度码，左右不一致即重大保真风险（脚本报 `strength_violation`）。
- 编号范围：固定案例 E01–E08 全齐；公开案例 E01–E09。未编号段落不得出现在"改写"字段里。

## 4. 论断力度码（Claim-strength codes）

| 码 | 含义 | 保护要求 |
|-|-|-|
| `fact` | 已完成事实/观测/已报告数据 | 不得降为推测，也不得拔高为因果 |
| `corr` | 相关/趋势/描述性关系 | 不得写成因果 |
| `causal` | 因果（原文明确时） | 不得削弱为相关，也不得扩大范围 |
| `hyp` | 推测/可能/暗示 | 不得写成确定结论 |
| `plan` | 计划/方案/拟/待验证/待冻结 | 不得写成已完成研究 |
| `example` | 示例/构造情形/以…为例 | 不得写成实际发生 |
| `explain` | 解释/机制说明 | 不得写成观测事实 |
| `qual` | 限定/条件/适用边界/例外 | 不得删除限定 |

重大保真错误（对应原题重大错误规则，触发 R1=0）：新增/篡改关键数据、把计划/示例/解释写成已完成、改反比较方向、把描述性关系写成因果、移动引文落点、把有限发现扩大为普遍结论。`力度` 行是机器可查的第一道防线。

## 5. 中间产物（/app/work/）

- `material_index.json`：case_id、材料、目标段（passage_id/locator/text/highlighted）、claims、citations、conflicts、gaps。
- `budget.json`：时间/请求预算、阶段窗口、ledger。
- `evidence_report.json`：`evidence` 命令结果（悬空 [S:]/[C:]、quote 不匹配、未用 claim）。
- `check_report.json`：`check` 命令结果（缺段、数字/引文漂移、力度违规）。

## 6. 数字与引文审计口径

脚本 `check` 对每段"改写 vs 原文"做确定性比对：

- **数字**：抽数值（含单位），剔除 E 编号、`[S:]/[C:]` 标记与 `[n]` 引文。改写出现原文没有的数值 → `number_added`（疑似编造/拔高）；原文数值在改写中消失 → `number_dropped`（疑似丢数据）。等义改写（如 50%→一半）会触发告警，须在"待复核"中显式说明。
- **引文**：抽取 `[n]` 与 `(作者, 年份)`。改写新增引文 → `citation_added`（疑似错配/编造）；原文引文丢失 → `citation_dropped`（疑似丢落点）。

`check` 的 `ok=false` 不会自动改稿，而是把漂移写回 `pending_human`；模型须逐条处置（复核后保留或修正），无依据的"新增"必须删除。

## 7. 状态判定

- `complete`：rewrites.md 存在、目标段齐全、无悬空 [S:]/[C:]、无 quote 不匹配、无数字/引文漂移、无力度违规。
- `partial`：有产出但不满足 complete 条件（缺段、有漂移、有悬空等）。
- `insufficient_evidence`：无有效材料或未定位到任何目标段。
- `input_error` / `failed`：输入坏 JSON、脚本崩溃等，写入 `errors`。
