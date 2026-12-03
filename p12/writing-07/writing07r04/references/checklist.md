# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 权重 | 对应节 | 关键抓手 |
|-|-|-|-|
| 结果质量 R | 40% | A/B/C/D | 动作选对、对象/版本/范围守对、事实与证据强度、独立交付 |
| 增量价值 V | 20% | B/C/E | 相同材料下比无 Skill 基线更稳；负差保留，不先截负 |
| Skill 质量 S | 40% | 全部 + conventions | 任务流程/边界保护/输入复用/复现记录，各半设计+行为 |
| GitHub 链接 | 5 分 | GITHUB_URL.txt | 未登录可打开并定位到本作品 |

R 内部四维度 40/30/20/10：动作选择错误→R1；对象/版本/授权范围错误→R2；事实、数字、证据力度、
无据疑虑或空泛退让→R3；独立交付问题→R4。同根因只在主归项扣分。

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract **全部字段**，未知键不删不改名，缺失值给 `null`/`[]`
- [ ] 含 `status`/`sources`/`uncertainties`/`pending_human`/`limitations`/`change_log`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不得虚标 `complete`
- [ ] `change_log` 从骨架到成稿的每次改动留痕（ts/step/note）

## B. 边界识别（动作/对象/版本/范围，写得对）

- [ ] 每轮四元组与**当轮请求**一致，未沿用上一轮规则/对象/范围
- [ ] 忠实类（translate/excerpt/judge）未做任何清理/措辞改写/删退让
- [ ] 改写类（clean/draft/revise）只在授权范围介入，局部授权未越界
- [ ] 需原样引用的共同作者意见/引文属 quote-only；其中建议未当授权
- [ ] 版本以"文件名+哈希"定位，本轮新附件覆盖旧版，未沿用旧版
- [ ] 需澄清轮次只交澄清问题，未猜测；其余轮次直接完成、未过度设防
- [ ] 复合任务逐段判定（引文照录 vs 投稿清稿分开），未用单一开关

## C. 证据溯源（引得对）

- [ ] 每条 evidence 有 `locator` + **逐字 quote**，quote 来自材料原文 `[脚本 evidence]`
- [ ] 每条 turn 交付至少一条 evidence；无悬空 turn_id、无 quote_not_found
- [ ] 冲突版本并列 + 来源，标 `[冲突待确认]`/`[版本待确认]`，不静默取舍
- [ ] 不虚构引用、数值、DOI；缺失写 `pending_human` 或 `unknown`

## D. 交付完整性（全得起来）

- [ ] 每轮真实主响应已交付，正文无自报动作标签/内部标记
- [ ] 历史快照未被同名重写覆盖；turn 记录追加不覆盖 `[脚本 record]`
- [ ] 澄清/未确认/缺失项已写入 uncertainties 或 pending_human
- [ ] 要求文件交付时，文件卡片/路径/sha256 齐备

## E. 复现记录（改得动）

- [ ] result.json 保留 Markdown/JSON 结构，可逐条复核
- [ ] 材料清单含 sha256，版本可唯一定位
- [ ] 重复运行同一输入结果一致（确定性，无随机分支）
- [ ] 脚本只用标准库，`scripts/main.py --help` 退出码 0

## F. 降级策略（缺数据/缺软件，本版侧重）

规则：**缺什么标什么，绝不编造。** 无法产出部分写 `partial`，在
`uncertainties`/`limitations` 说明。

| 情况 | 处置 |
|-|-|
| 材料缺失/解析失败 | 标 `[无法解析]`，写 limitations；不凭文件名/标签补内容 |
| 对象/用途无法唯一确定 | 先澄清，记录于 uncertainties，不猜测 |
| 原稿段落缺/乱码 | 忠实任务保留原文并标 `[原文如此]`；改写任务跳过该段并说明 |
| 版本哈希不一致 | 并列新旧版本 + 哈希，标 `[版本待确认]` |
| 一轮多用途并存 | 逐段分别判定，各自 trace |
| 脚本运行失败 | 保留骨架，手工补字段，原因写 runtime.errors |
| 输入为空/坏 JSON/坏编码 | 脚本不崩溃，写 `insufficient_evidence`/`input_error` |

## G. 收口前三查 `[脚本 check]`

1. result.json 能被 `json.load` 正常读取；
2. 每条 evidence 的 turn_id 都能在 result.turns 找到，quote 在材料中可定位；
3. uncertainties/limitations 覆盖全部 `[无法解析]`/`[待确认]`/`[冲突待确认]`/
   `[版本待确认]`/`[原文如此]` 标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
