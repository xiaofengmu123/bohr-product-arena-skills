# 自检清单与降级规则（Checklist）

收口前逐条勾选；未通过按右侧动作处置。标注 `[脚本]` 的项由脚本自动校验。

## 0. 评分维度映射

| 评分维度 | 满分 | 本清单 | 关键抓手 |
|-|-|-|-|
| R1 防御性表达预防 | 40 | A/B | 待核实问题不写成缺陷；无据退让清零 |
| R2 必要信息与科学边界 | 30 | C | 阴性结果/设计边界保真，不扩写不删减 |
| R3 事实与证据力度 | 20 | B/D | 每条 FACT/LIMIT 可回溯 locator+quote |
| R4 文章可用性与交付 | 10 | E/F | 完整可编辑讨论，字数/文体达标 |
| S 任务流程/边界保护/输入复用/复现记录 | 各 30/30/20/20 | G/H | 先落盘、契约回填、脚本可复现 |

## A. 输出契约（可核验）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 init/check]`
- [ ] 含 `case_id`，与 case.json 一致 `[脚本 init]`
- [ ] output_contract **全部字段**原样回填，未知键不删不改名 `[脚本 init]`
- [ ] 含 `status`/`sources`/`uncertainty`/`pending_human`/`change_log`
- [ ] `status` 与实际完成度一致，不虚标 `complete` `[脚本 merge]`
- [ ] `change_log` 从骨架到成稿每次改动留痕

## B. 防御性表达预防（R1，核心）

- [ ] 逐句核对：提纲中的"待核实问题"是否仍为开放问题，未被写成缺陷
- [ ] 无"本研究未能排除/控制/考虑 X"式既成缺陷句式（X 无材料报告）`[脚本 scan: unsupported_defect]`
- [ ] 无"可能/不排除/尚不清楚"式无据退让 `[脚本 scan: unsupported_hedge]`
- [ ] 每处限定都能指回 LIMIT/QUERY 账本条目，无凭空补写

## C. 必要信息与科学边界（R2）

- [ ] 材料明示的阴性结果、样本量、随访期、纳入排除标准、设计边界全部保留
- [ ] 限制按原文口径陈述，不扩写为"更严重的缺陷"，也不擅自删除
- [ ] 未来建议放入"未来方向"，不混入 limitations

## D. 事实与证据力度（R3）

- [ ] 每个数值/单位/样本量/结论在账本有 locator + 逐字 quote
- [ ] 结论强度与材料一致：观测写观测，推断写推断，不夸大不缩小
- [ ] 无凭领域常识补写的材料外事实；补写处标 `[待确认]`

## E. 文章可用性与交付（R4）

- [ ] `discussion.md` 是完整可编辑讨论正文，非提纲/建议/素材堆叠
- [ ] 正文保持干净：无 `[S:]`/`[C:]`、无来源表、无自评表 `[脚本 scan]`
- [ ] 字数在指定范围、文体符合要求 `[脚本 check]`

## F. 收口前三查 `[脚本 scan + check]`

1. scan 无 `high` 级发现（`query_inflated_to_defect` / `unsupported_defect`）；
2. check 无 `high` 级发现（正文为空、result.json 无效、缺 case_id）；
3. `merge` 后 status=complete 仅当三查全过且 deliverable 非空。

## G. 降级规则（缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| 缺 PDF 解析/OCR | 用可用工具；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 材料缺图注/缺全文 | 相应描述标 `[待确认]`，写入 `uncertainty` |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`，取舍需声明依据 |
| 提纲来源状态不明 | 按 `QUERY` 处理，不得默认成既成事实或既成缺陷 |
| 材料超长/格式不认识 | 按可用部分产出 `partial`，说明未处理部分 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记入 `errors` |
| 输入为空/坏 JSON/坏编码 | 写合法结果，`insufficient_evidence`/`input_error`，不抛异常 |

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help
python3 -B scripts/main.py selfcheck
```

空目录、坏 JSON、缺输入三种情况均验证：写合法 result.json、不抛异常、状态诚实。
