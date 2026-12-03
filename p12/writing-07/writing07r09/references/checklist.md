# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。脚本自动项标 `[脚本]`。

## 0. 评分维度 → 清单映射

| 维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| R 结果质量 | 40/30/20/10 | A/B/C/D | 动作、对象/版本/范围、选对范围后的内容、交付问题 |
| V 增量价值 | 100 量表 | B/C/E | 相对无 Skill 基线的 R 分项提升与稳定性 |
| S 流程/边界/复用/复现 | 30/30/20/20 | A/C/F/G | 逐轮台账、边界 watch、材料清单与哈希、change_log |

## A. 输出契约（可核验）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 一致 `[脚本 init]`
- [ ] 含统一外层字段 `result/evidence/uncertainties/pending_human/change_log` 及兼容别名
- [ ] 含 output_contract 全部键，缺值 `null`，未知键不删不改名
- [ ] `status` 诚实：有未解决 uncertainty 或待澄清轮不得标 `complete` `[脚本 check]`

## B. 动作与范围（选对）

- [ ] 每轮 action 属于七个取值之一；同轮多用途标 `mixed` 并逐件判定
- [ ] 忠实翻译/照录/摘录**未**被当成清稿；投稿稿**未**被当成忠实件原样输出
- [ ] scope 与授权一致：只授权首句/一段，未全文重写
- [ ] 使用了当轮指定的原稿/版本，未沿用上轮改稿 `[脚本 check: boundary_watch]`

## C. 证据溯源（可复核）

- [ ] 每条判定字段（action/object/version/scope/purpose）有 `locator + 逐字 quote`
- [ ] quote 为请求/附件/历史原文字串，无凭领域常识补写 `[脚本 record]`
- [ ] 冲突并列 + 来源，标 `source_conflict`/`[冲突待确认]`
- [ ] 无悬空 `evidence`：每条都有 `turn_id` 且对应轮存在 `[脚本 check]`

## D. 交付与澄清（恰当）

- [ ] 每轮交付真实主响应（引文/译本/改稿/判断分别交付），不在正文自报动作标签
- [ ] 明确请求直接完成；仅对象/动作/用途确实唯一歧义时澄清
- [ ] 澄清具体、给出依据；未用"是否需要我…"拖慢确定任务

## E. 可复现与增量

- [ ] `/app/work/state.json` 保留逐轮台账 + 文件清单（名称/大小/sha256）
- [ ] `change_log` 从骨架到成稿每次改动留痕 `[脚本 record/merge]`
- [ ] 同输入重复运行结果一致（分类确定性、merge 确定性）`[脚本 selftest]`

## F. 降级策略

| 情况 | 处置 |
|-|-|
| 附件缺失/无法解析 | 标 `[无法解析]`，相关字段进 `uncertainties`，不凭文件名补写 |
| 历史不完整 | 仅据可见历史判断，超出部分写 `pending_human` |
| 对象/用途确实歧义 | 先澄清，交付澄清问题而非猜测稿 |
| 材料冲突 | 并列各方 + 来源，标 `[冲突待确认]` |
| 脚本运行失败 | 保留骨架，手工补字段，失败原因进 `change_log` |
| 输入为空/坏 JSON/坏编码 | 写合法结果，`insufficient_evidence`/`input_error`，不崩溃 |

## G. 提交前自检 `[脚本]`

```bash
python3 -B scripts/main.py --help       # 退出码 0
python3 -B scripts/selftest.py          # 退出码 0（空目录/分类/记录/merge/check 全覆盖）
python3 -B scripts/main.py selfcheck    # 同上，打印报告
```
