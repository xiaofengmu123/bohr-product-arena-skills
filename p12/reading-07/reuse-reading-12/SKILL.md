---
name: literature-data-cleaning
description: 文献数值抽取记录的确定性清洗与标准化：字段规范化、单位/格式换算、同义词归一、重复与冲突检测、异常报告与行级可追溯变更记录。用于把真实文献抽取数据端到端清洗成可统计、可复核的数据表并输出 result.json；当需要处理/标准化科研文献抽取结果、生成可追溯清洗报告时使用。
version: 1.0.0
---

# 文献数据清洗与标准化 Skill

## 1. 角色与何时使用

本 Skill 解决四类问题：**规得齐**（同一指标统一字段名/类型/允许值）、**换得准**
（保留原值、写出公式与精度，处理复合单位、数量级前缀与区间值）、**合得对**
（按可解释判定键合并重复与同义名称，区分重复记录与重复实验）、**追得回**
（每个改动沿规则编号回到输入行与原始文献，不确定值单独列出）。

何时使用：输入是文献抽取记录（CSV/TSV/JSON 表格，或含 PDF 原文与抽取表），任务要求
清洗成可统计数据表并附变更记录与待确认清单。**不适用**：一次性问答、无数据的纯文本任务。

## 2. 输入契约

运行时原始输入在 `/input/`：必含 `case.json`（任务与 output_contract）与 `task.md`；
材料与 PDF 按题目提供。**先发现、后假设**：

1. 扫描 `/input` 全部文件（含子目录），识别 `case.json`、`task.md`、数据表、PDF。
2. 从 `case.json` / `task.md` 提取 `output_contract`（字段清单）；**缺失时回退到六方面默认契约**：
   `cleaned_table` / `field_mapping` / `unit_conversions` / `synonym_normalization` /
   `duplicates` / `anomalies` / `change_log` / `sources` / `uncertainty`（脚本自动回填确定性清洗结果）。
3. 文本用 utf-8-sig 容错读取；坏 JSON/坏编码降级并记入 `errors`/`degradations`，不崩溃。
4. 单文本文件上限 2MB，超限跳过并记录；PDF 用平台 pdf 工具读取原文，不得凭标签臆测。

## 3. 输出契约

全部产物写 `/app/output/`，工作中间件写 `/app/work/`。**必须**产出
`/app/output/result.json`，内容为：

- `case_id`；题目 `output_contract` 的**全部字段**（原样回填，缺值给 `null`，不改名/不删未知键）；
- 固定附加键：`status`、`sources`、`uncertainty`、`change_log`；
- 附加可审计键：`summary`、`cleaning`、`pending_human`、`errors`、`degradations`、`runtime`、`artifacts`、`output_contract`（原样 echo）。

`status` 取 `ok | partial | insufficient_evidence | input_error`，必须诚实：材料不足就
`insufficient_evidence`，不编造。脚本同时产出可编辑、可复核的
`cleaned.csv`（去重后的统计表）、`rows_annotated.csv`（逐行注释）、`change_log.csv`、
`pending_human.md`。若产出 Office/图件，需另附真实 PDF/PNG 预览。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘一版 result.json 骨架，之后只做增量改进。**

| 步骤 | 时间 | 动作（输入 → 输出） |
|---|---|---|
| 0 骨架（必做，前 3 min） | 0–3 min | 运行 `python3 -B scripts/discover.py --input /input --work /app/work --output /app/output`，再运行 `python3 -B scripts/clean.py --input /input --work /app/work --output /app/output`；此时 `/app/output/result.json` 已存在（status=partial，含 output_contract 字段的 null 回填与确定性清洗结果） |
| 1 理解任务 | 3–8 min | 读 `case.json`+`task.md`：确认 output_contract 每个字段的语义与评分范围 → 更新 result.json 的字段映射 |
| 2 读材料与证据 | 8–12 min | 读数据表/PDF 原文；为关键结论记录 locator（页码/段落/表/图/字段）+ 逐字 quote；冲突处双列并存标 `source_conflict` |
| 3 裁决与补全 | 12–14 min | 逐项处理 `pending_human`：重复记录 vs 重复实验、同义合并、未知单位、缺失/越界；把裁决写回 result.json 与 `sources`/`uncertainty` |
| 4 收尾自检 | 14–15 min | 按第 6 节清单核对，更新 status；确认 `result.json` 为合法 JSON、主产物齐全 |

每一步结束后都要把已确认结果**增量写回** `result.json`；中途异常不得覆盖已落盘的骨架。

## 5. 脚本与规则（相对路径，仅标准库）

- `scripts/discover.py`：输入发现 + `inventory.json` + output_contract 提取。
- `scripts/clean.py`：确定性清洗流水线（字段映射→数值/单位解析→换算→同义词→去重→冲突/等价→异常），写全部产物。
- `scripts/lib.py`：共享库（IO 容错、单位表、同义词表、字段别名、判定键）。
- 规则库 R-001~R-012 与冲突消解顺序见 `references/rules.md`；字段字典、单位表与
  `cleaning_config.json` 扩展方式见 `references/field-and-unit-tables.md`。

脚本无随机性，同一输入重复运行结果一致；如需扩展，改 `cleaning_config.json`，不要改脚本。

## 6. 自检清单（提交前逐条勾选）

- [ ] 触发正确：Agent 按本文件调用脚本，换一批表/列名后仍能跑完
- [ ] 字段规范：同一指标统一到同一字段名、类型、允许值集合
- [ ] 换算准确：原值/原单位/公式/精度保留；复合单位、前缀、区间值不误算
- [ ] 归一与去重：同义名称按判定键合并；重复记录与重复实验分开，不跨物质/条件/来源错并
- [ ] 可追溯：任一输出值能沿规则编号回到输入行与原始定位；不敢确认的值单独列出
- [ ] 六方面齐备：字段规范、单位转换、同义词归一、缺失与异常、重复记录、来源与变更记录
- [ ] 输出完整：result.json（含 output_contract 全字段 + case_id + status/sources/uncertainty/change_log）与四张表齐备且合法
- [ ] 诚实降级：缺数据/缺软件/未知单位/坏编码如实标注 limitations，不编造分数、数据或结论
- [ ] 稳定复现：同一输入两次运行结果一致

## 7. 降级策略与边界

- 缺数据：输出 `insufficient_evidence` 并列出缺口，不填充示例。
- 未知/歧义单位（含 `%`、ppm、U、IU）：保留原值，进 `pending_human`，**不编造换算**。
- 冲突信息：两处都记录并标 `source_conflict`，不隐藏。
- 缺软件/编码错乱/空表：记入 `errors`/`degradations`，退出码 0，最小合法产物照常写出。
- 无法确认的结论写成 `uncertainty` 或 `pending_human`，不写成事实。

## 8. 最小调用示例（示意，非正式案例结果）

```bash
python3 -B scripts/discover.py --input /input --work /app/work --output /app/output
python3 -B scripts/clean.py    --input /input --work /app/work --output /app/output
```

示意输出结构（`result.json`）：

```json
{ "case_id": "<来自 case.json>", "<output_contract字段>": null,
  "status": "partial", "sources": [], "uncertainty": [], "change_log": [],
  "cleaning": {"summary": {}, "duplicates": [], "conflicts": [], "equivalences": []},
  "pending_human": [], "errors": [], "degradations": [], "runtime": {}, "artifacts": [] }
```

示意输入（`cleaning_config.json`，非正式案例）见 `references/field-and-unit-tables.md` 第 3 节。
