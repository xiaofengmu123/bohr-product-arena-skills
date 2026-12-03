# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 维度 | 分值 | 对应清单节 | 关键抓手 |
|---|---|---|---|
| 任务与结果 | 40 | A/B/C/D | 七项产物齐备、术语可回查、概念与证据对应、可逐条复核 |
| 质量与效率增益 | 25 | B/C/E | 相同材料下返工减少、规范表达与边界明确、对照公平 |
| 能力与方法 | 15 | B/C/F | 术语-证据-来源三向绑定、locator+逐字 quote、变更留痕 |
| 使用与运行 | 10 | F/G/H | 常见输入可喂入、换学科/篇幅稳定、异常不崩溃 |
| 交付与复用 | 10 | 全部 + conventions.md | SKILL.md、脚本、schema、清单齐全，脚本可复用 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 `output_contract` 全部字段，未知键不改名、不删除、缺失给 `null`/`[]`
- [ ] 含 `status`/`sources`/`uncertainty`/`pending_human`/`change_log`/`errors`/`degradations`
- [ ] 七项产物均落盘：terms.json、pending.json、sources.json、evidence.json、changes.json、run-log.json、summary.md
- [ ] `status` 诚实：有缺项用 `partial`，不虚标 `complete`

## B. 术语正确（建得实）

- [ ] 每条术语有稳定 `term_id`、`zh`、`en`、`subfield`、`definition_zh`、`definition_en`、`usage_boundary`
- [ ] 每条术语的中英对应来自材料原文用法，不是字面直译猜测；存疑进待补证
- [ ] 每个定义、使用边界、别名都能回溯到 `evidence_ids`；无证据的断言标 `[待确认]`
- [ ] 重复词形合并仅在证据支持等价时进行，合并去向写入 changes.json
- [ ] 关键词命中不等于定义成立：不凭术语出现就写定义

## C. 证据溯源（引得对）

- [ ] 每条 evidence 有 `source_id` + **逐字 quote** + `locator`，三者在 sources.json 可查 `[脚本 verify]`
- [ ] 每条 evidence 的 `term_ids` 指向真实存在的术语，无孤儿证据、无悬空引用 `[脚本 verify]`
- [ ] quote 来自材料原文字串，取不到标 `[无法解析]`；不依据文件名或领域标签补写
- [ ] DOI/卷期缺失写 `unknown`，不杜撰；取不到全文只依给定元数据引用
- [ ] 来源卡与 sources.json 是同一材料的两形态，不重复计数；未提供=missing、未读=unread、访问失败=access_failed

## D. 完整与维护（全得起、改得动）

- [ ] 建表案例（build）：实际完成搜集范围明确，未覆盖主题写入 unfinished 或待补证
- [ ] 核对案例（audit）：逐项问题与修订依据输出，不把模拟旧表当真实成果
- [ ] 维护案例（maintain）：保留原始版本与稳定 ID；changes.json 记录合并去向与 before/after
- [ ] 术语 status 与实际一致；评审状态单独存 review_status
- [ ] summary.md 可读、与 JSON 计数一致

## E. 确定性（同输入同输出）

- [ ] 全部 JSON 用确定性键序落盘；不引入 random、不依赖哈希/迭代顺序 `[脚本]`
- [ ] 稳定 ID 由确定性排序生成；增删条目后既有 ID 不变
- [ ] 同一 term_work.json 两次 assemble 产物内容一致 `[脚本 selftest]`
- [ ] run-log 时间戳是唯一允许的差异

## F. 降级策略（缺数据/缺软件）

规则：**缺什么标什么，绝不编造。**

| 情况 | 处置 |
|---|---|
| 材料缺失/坏编码/坏 JSON | 记录到 errors/degradations，继续处理其余材料，不崩溃 `[脚本]` |
| 文献取不到全文 | 仅用给定元数据引用；缺失字段 `unknown`，禁止补 DOI |
| 概念不对应/证据不足 | 进待补证表并写明 reason，不硬凑数量目标 |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`，取舍时显式声明依据 |
| 材料超长/格式不认识 | 按可用部分产出 partial，说明未处理部分及原因 |
| 网络条件受限 | 明确记录：离线建表不得声称完成联网检索 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因写入 errors |

## G. 收口前最后三查 `[脚本]`

1. result.json 可被 `json.load` 正常读取；
2. `sources` 每条 source_id 能在 sources.json 找到；每个证据 source_id/term_ids 能解析 `[脚本 verify]`；
3. `uncertainty` 覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/`[待核]` 标记。

## H. 提交前自检 `[脚本]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
