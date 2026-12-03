# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应清单节 |
|-|-:|-|
| R01 任务完成度 15 / R02 结果正确性 15 / R03 结果完整性 5 / R04 结果可核验性 5 | 40 | A/B/C/D |
| R05 质量增益 15 / R06 效率增益 5 / R07 增益可验证性 5 | 25 | B/C/E |
| R08 新增能力 5 / R09 方法改进 5 / R10 创新证据 5 | 15 | C/F/G |
| R11 调用与易用性 3 / R12 运行稳定性 4 / R13 异常处理 3 | 10 | F/G |
| R14 文档完整性 3 / R15 资源可复用性 4 / R16 分享推广价值 3 | 10 | G/H |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract 全部字段，未知键不删不改名，缺失值给 `null`/`[]`
- [ ] 含 `status`/`sources`/`uncertainty`/`pending_human`/`change_log`/`errors`/`degradations`/`runtime`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不虚标 `complete`
- [ ] `change_log` 从骨架到成稿的每次改动留痕（ts/step/note）

## B. 术语正确（写得实）

- [ ] 每条术语 zh/en/definition_zh/usage_boundary 都有 `evidence_ids`，无裸定义
- [ ] 每条 evidence 有 `locator` + 逐字 `quote`，quote 为材料原文字串 `[脚本 evidence]`
- [ ] 中英对应以原文用法为准；仅凭关键词出现不立定义
- [ ] 正文不凭领域常识补写材料中不存在的内容；补写处标 `[待确认]`
- [ ] 同一术语两个来源不一致时并列双方 + 来源，标 `[冲突待确认]`

## C. 关联对应（引得对）

- [ ] 每个 `evidence_ids` 都能在 evidence.json 找到，无悬空 `[脚本 evidence]`
- [ ] 每条 evidence 的 `source_id` 能在 sources.json 找到 `[脚本 evidence]`
- [ ] 每条 evidence 的 `term_ids` 都能在 terms.json 找到 `[脚本 evidence]`
- [ ] 无悬空证据/来源/术语 ID；未使用证据已清理或注明 `[脚本 evidence]`
- [ ] DOI/卷期缺失写 `unknown`，不杜撰；取不到全文只依给定元数据引用

## D. 结构完整（全得起来）

- [ ] terms/pending/sources/evidence/changes/run-log/summary 七份产物齐备
- [ ] 待补证表每项有 `reason`，无空理由 `[脚本 check]`
- [ ] 来源 `reading_status` 取值合法（read/unread/missing/access_failed/concept_mismatch）`[脚本 check]`
- [ ] summary.md 写明范围、收录/待补证数量、修订与缺口
- [ ] 术语 ID 唯一稳定，无重复 `[脚本 check]`

## E. 可复跑（改得动）

- [ ] 产物保留 JSON 结构，可在工具中继续编辑并逐条复核
- [ ] run-log 记录公开输入、原始输出、执行条件与实际工具
- [ ] 允许人工修订但保留原始输出与修改记录
- [ ] 同一输入两次运行结果一致（稳定 ID 由内容哈希生成）

## F. 变化留痕（合并有依据）

- [ ] 重复词形合并：changes.json 记录 `merge_into` 与修改前后值，不静默删除
- [ ] 旧表保留原始版本和稳定 ID；changes.json 记录合并去向 `[脚本 check]`
- [ ] 每次修订有 `reason` 与 `request_ref`（维护模式）

## G. 降级策略（缺数据/缺软件）

规则：**缺什么标什么，绝不编造。** 无法产出部分写 `partial`，在 `uncertainty`/`degradations` 说明 limitations。

| 情况 | 处置 |
|-|-|
| PDF 解析工具缺失/失败 | 用可用工具（pdftotext/渲染/OCR）；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 来源卡缺图/缺引文 | quote 标 `[无法解析]`，相应术语转待补证或标 `[待确认]` |
| 文献取不到全文 | 仅用给定元数据引用；缺失字段写 `unknown`，禁止补 DOI |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 候选词证据不足 | 进 pending.json 写 reason，不靠出现次数补定义、不硬填数量目标 |
| 材料超长/格式不认识 | 按可用部分产出 `partial`，说明未处理部分及原因 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录失败原因到 `errors` |

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（空目录/坏 JSON/全流程三场景）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
