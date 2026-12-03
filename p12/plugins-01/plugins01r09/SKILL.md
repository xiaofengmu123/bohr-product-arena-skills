---
name: research-evidence-workspace
description: 把科研材料（论文、笔记、数据表、史料、访谈）沉淀为可复核的证据工作台：确定性抽取带 locator 与逐字 quote 的数值/论断，生成材料索引、证据映射与跨来源对照表，并诚实回填输出契约。用于写综述、整理史料、实验分析等"每个数值都要回原文核对"的环节。
version: 1.0.0
---

# research-evidence-workspace

## 1. 角色与何时使用

本 Skill 把一个易出错、高人工的科研环节——"从材料中取数值/论断并回原文核对"——做成可在 DSH 中反复调用的工作台。适用场景：

- 写综述或做 meta 比较时，把多篇来源的指标连同单位、出处一起存入对照表；
- 整理史料/访谈/实验记录，要求每条结论都能指回逐字原文；
- 需要一份 `locator + quote` 的证据映射作为写作与评审的溯源底稿。

不适用：一次性脚本；没有真实材料却要求产出结论（此时必须返回"材料不足"，不得编造）。

## 2. 输入契约

运行时原始输入位于 `/input/`（文件名不固定，需自动发现）：

- `/input/case.json`：案例描述，可能含 `id`/`case_id`、`title`、`output_contract`；
- `/input/task.md`：任务说明；
- `/input/materials/**` 或任意子目录：材料文件（`.md/.txt/.json/.csv/.tsv/.xml/.html/.yaml/.bib/.tex/.log`）。

运行参数默认值：`--input /input`、`--output /app/output`、`--work /app/work`。
脚本用相对路径从包根调用：`python3 -B scripts/main.py`。

## 3. 输出契约

所有产物写入 `/app/output/`，必须产出 `/app/output/result.json`：

- `case_id`（string，必填）；
- 题目 `output_contract` 声明的全部字段：case.json 里有则原样回填全部键
  （缺值给 `null`/`[]`，不改名、不删未知键）；没有则回填默认契约字段
  `products`、`evidence_map`、`sources`；
- 固定附加字段：`status`（`ok | partial | insufficient_evidence | input_error`）、
  `sources`、`uncertainty`、`change_log`；
- `artifacts`：产物名 → 相对 `/app/output` 的路径（corpus/evidence_map/
  comparison/research_note），供复核打开；
- `evidence_map`：逐条证据列表（每条含 `id`/`locator`/`quote`），并落盘为
  `evidence_map.json`；
- 建议字段：`pending_human`、`errors`、`degradations`、`runtime`。

主产物（可打开、可编辑、可复现）：

- `corpus.md`：材料清单 + 逐字摘录（每段带文件 locator）；
- `evidence_map.json`：证据条目 `{id, locator, quote, numbers, units, claim, status, confidence, conflict}`，附冲突分组；
- `comparison.md`：≥2 个材料来源时的跨来源指标对照表（指标/数值/单位/出处/冲突标记）；
- `research_note.md`：带证据编号的写作底稿，正文论断必须引用证据 ID。

## 4. 执行流程（总预算 900 秒、≤64 次模型请求）

| 阶段 | 时间 | 动作 | 输入 | 输出 |
|---|---|---|---|---|
| 0. 骨架 | 0–3 min | 先跑 `main.py`，立即落盘 result.json 骨架（`status=in_progress`） | /input | result.json v1 |
| 1. 清点 | 0–3 min | 读 case.json/task.md，批量读材料（一次读多个，不重复读） | /input | corpus.md |
| 2. 抽取 | 3–10 min | 跑 `main.py --phase extract` 生成证据候选；模型逐条补 `claim/status/confidence`，去重并复核冲突 | 候选 | evidence_map.json |
| 3. 综合 | 10–14 min | 写对照表与写作底稿，结论只引用证据 ID；不确定项写 `uncertainty`/`pending_human` | evidence_map.json | comparison.md / research_note.md |
| 4. 定稿 | 14–15 min | 跑 `validate.py`，诚实定 `status`，追加 `change_log` | 全部产物 | result.json 终版 |

硬规则：

- **前 3 分钟内必须落盘 result.json 骨架**；之后只增量更新并追加 `change_log`。
- 模型请求 ≤64：批量读文件、批量标注，不重复读同一文件。
- 每次改写 result.json 前先读回当前内容，保留脚本不拥有的字段。

## 5. 自检清单

- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] 空输入目录：退出码 0，result.json `status=insufficient_evidence`，不抛异常
- [ ] 坏 JSON / 坏编码：记入 `errors`/`degradations`，其余材料继续处理
- [ ] result.json 含 `case_id` + output_contract 全部字段 + `status`/`sources`/`uncertainty`/`change_log`
- [ ] `evidence_map` 每条含 locator + 逐字 quote；无编造数值/DOI/引用
- [ ] 冲突指标双侧记录并标 `source_conflict`
- [ ] 重复运行同一输入结果一致（固定顺序、无随机，除时间戳外）
- [ ] `python3 -B scripts/validate.py --output /app/output` 输出 `ok`
- [ ] 对照评分维度：新增能力=evidence_map+对照表可核对；结果可靠=逐字溯源；真实使用=同一材料可复跑

## 6. 降级策略

- 缺材料：`status=insufficient_evidence`，`pending_human` 列出缺口，不填充示例结论。
- 缺软件：脚本只用标准库；仍不可运行时写最小合法 result.json 并标注 `limitations`。
- 单文件超限/不可解析：跳过并记入 `degradations`，其余继续。
- 冲突数据：两侧原文都保留并标 `source_conflict`，交人工裁决。
- 一律不编造评测分数、运行结果、引用、DOI 或数值；缺失写 `not_reported` 或 `pending_human`。
