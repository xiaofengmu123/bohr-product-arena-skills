# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；脚本侧自动化项标注 `[脚本]`。本清单与评分维度逐一对应。

## 0. 评分维度 → 清单映射

| 维度 | 满分 | 关键抓手 | 清单节 |
|-|-|-|-|
| R1 防御性表达预防 | 40 | 不把待核实问题写成缺陷；不添无据退让 | A |
| R2 必要信息与科学边界 | 30 | 保留设计边界/阴性结果/真实限制 | B |
| R3 事实与证据力度 | 20 | 动词强度匹配证据（measured/inferred/speculative） | C |
| R4 文章可用性与交付 | 10 | 干净可编辑正文、字数/文体符合要求 | D |
| S（任务流程/边界保护/输入复用/复现记录） | 100 | 设计可信、脚本可复现、契约完整 | E/F/G |

## A. 防御性表达预防（R1）

- [ ] 每条 `unverified` claim 在正文中写为开放问题/待核，**未**写成“本研究存在……缺陷”
- [ ] 每条 `future` claim 写为建议，未伪装成现有限制
- [ ] 无据退让（如“可能只是/或许并不/可能不具普遍性”而无材料支持）已删除或改为事实
- [ ] 每个否定/退让句都对应台账 `limit` claim（有 locator+quote），无“凭空自贬”
- [ ] 审计候选逐条复核（有据限制保留 / 待核改写为开放问题 / 无据删除或改事实）；未处置项列入 `pending_human` 供作者确认 `[脚本 audit]`

## B. 必要信息与科学边界（R2）

- [ ] 设计边界（如随访窗口、纳入标准、样本范围）保留为边界，指出它限制哪条结论
- [ ] 阴性结果以中性语言如实呈现，不升级为整体失败、也不隐藏
- [ ] 真实限制只写一条边界，不逐句重复；必要 trade-off 用准确句式交代
- [ ] 未报告的信息没有写成具体缺陷（缺什么标什么，缺数据不编造）

## C. 事实与证据力度（R3）

- [ ] measured 用“观察到/发现/显示/高于”，无叠床架屋式弱化
- [ ] inferred 用“提示/支持/表明”，无“证明/证实”
- [ ] speculative 显式标为猜想，且只一句
- [ ] 摘要/正文/结论与材料数值、单位、样本量一致，无裸数字无出处 `[脚本 ledger]`

## D. 文章可用性与交付（R4）

- [ ] 正文是**完整讨论章节稿**，不是提纲/建议/素材堆叠
- [ ] 符合题面指定的文体与字数范围（中文字数按 CJK 字符计，`count_units` 提供）
- [ ] 正文为干净 Markdown，可继续编辑；**不附来源表、不附自评表**
- [ ] result.json 存在且为合法 JSON；含 case_id + status/sources/uncertainty/change_log `[脚本 merge]`

## E. 输入复用与复现记录（S）

- [ ] `python3 scripts/main.py --help` 退出码 0
- [ ] `python3 scripts/main.py selfcheck` 与 `python3 scripts/selftest.py` 均退出码 0 `[脚本]`
- [ ] 空目录、坏 JSON、缺输入三种情况均写合法 result.json、不抛异常
- [ ] change_log 从 init 到 merge 每次改动留痕（ts/step/note）
- [ ] 同一输入重复运行结果一致（确定性落盘，无随机种子依赖）

## F. 降级策略

规则：**缺什么标什么，绝不编造。** 无法产出部分写 `partial`，如实写入 `uncertainty`/`limitations`。

| 情况 | 处置 |
|-|-|
| 材料缺失/空输入 | status=insufficient_evidence，不写示例填充 |
| 材料坏编码/坏 JSON | 记录到 errors，继续处理其余材料 |
| 提纲来源状态不明 | 该条归 `unverified`，写为待核问题，不写成缺陷 |
| 文体/字数范围缺失 | 用通用学术讨论结构，`version_limits` 标 `null` |
| 材料间冲突 | 并列各方 + locator，标 `conflict`，取舍时显式声明依据 |
| 引文/DOI 缺失 | 写 `unknown`，不杜撰 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因写 errors |

## G. 收口前最后三查

1. result.json 能被 `json.load` 读取 `[脚本]`；
2. `sources` 每条 claim_id 都能在 material_index 找到；
3. `uncertainty`/`pending_human` 覆盖全部冲突、缺口与未处置审计候选。
