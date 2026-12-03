# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。`[脚本]` 项由 `scripts/main.py evidence/check`
或 `scripts/selftest.py` 自动校验。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 清单对应节 | 关键抓手 |
|-|-|-|-|
| 任务与结果 R01–R04 | 40 | A/B/C/D | 术语表逐条可回查、定义/边界/中英对应正确、产物齐全、证据链可核验 |
| 质量与效率增益 R05–R07 | 25 | B/C/E | 相同材料下返工条目下降、误收录下降；对照须同输入/同模型/同预算 |
| 能力与方法 R08–R10 | 15 | B/C | 四层证据链、合并留痕、缺项检测、术语结论级 claim 映射（本包核心创新） |
| 使用与运行 R11–R13 | 10 | F/G/H | 常见材料可喂入、换领域/篇幅稳定、缺图注/冲突/无全文/超长可识别 |
| 交付与复用 R14–R16 | 10 | 全部 + conventions.md | SKILL.md、脚本、schema、降级、示例齐全，脚本纯标准库可复用 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract **全部字段**（terms/pending/sources/evidence/changes/run_log/summary），未知键不改名不删
- [ ] 含 `status`/`uncertainty`/`pending_human`/`change_log`/`errors`/`degradations`/`runtime`
- [ ] `status` 诚实：有悬空/缺 quote/缺产物时为 `partial`，不得虚标 `complete`
- [ ] `change_log` 从骨架到成稿的每次改动留痕（ts/step/note）

## B. 证据溯源（每条结论都带 locator + 逐字 quote）——本包强化重点

- [ ] 每条术语结论（zh/en/definition/usage_boundary/alias）都能走到 `evidence` 的 `locator + quote` `[脚本 evidence]`
- [ ] `quote` 是材料逐字原文，无占位符、无改写 `[脚本 evidence]`
- [ ] `locator` 具体到文件+段落/行；空 locator 判缺 trace `[脚本 evidence]`
- [ ] `term.evidence_ids` 与 `evidence.term_ids` 双向不悬空 `[脚本 evidence]`
- [ ] `evidence.source_id` 在 sources.json 有定义 `[脚本 evidence]`
- [ ] 关键词出现 ≠ 定义成立：纯命中片段不收录为 definition 证据
- [ ] 别名/使用示例降级为 `inferred` 时显式声明 reason

## C. 术语正确与合并留痕（归得对）

- [ ] 中英对应经原文用法核对，不凭词典或常识补写；补写处标 `[待确认]`
- [ ] 定义/边界与材料一致；同指标两来源不一致时并列各方并标 `[冲突待确认]`
- [ ] 重复词形合并必须记录 `before/after` 与去向，不静默删除 `[脚本 check]`
- [ ] 同一论文的不同入口归并到同一 `source_id`，不重复计数
- [ ] 无法确认的条目进 `pending.json` 并写 `reason`，不为了凑数量编造

## D. 产物完整（全得起来）

- [ ] terms.json 每条含稳定 ID/中英文/子方向/定义/边界/别名/证据 ID/收录状态
- [ ] pending.json 可空，但每条有 reason
- [ ] sources.json 含文献标识/阅读范围/availability；evidence.json 含短引文/位置/条目关联
- [ ] changes.json 含修改前后值与依据；run-log.json 含执行条件与实际工具
- [ ] summary.md 覆盖任务范围、术语表概览、待补证、证据来源、运行维护、未完成部分
- [ ] `collected` 与 `review_status` 分开记录，结构检查通过不冒充学术核验通过

## E. 增益可验证性（主张增益时）

- [ ] 对照实验：相同输入、相同模型、工具与预算，唯一变量是 Skill 及其资源
- [ ] 记录对照的返工条目、误收录数、缺证据条目数，而不是空口声称
- [ ] 无对照时只陈述成果与能力，不据此声称增益

## F. 降级策略（缺数据/缺软件）

规则：**缺什么标什么，绝不编造。** 无法产出部分写 `partial`，在 `uncertainty`/
`change_log`/`degradations` 说明 limitations。

| 情况 | 处置 |
|-|-|
| PDF 无法解析 | 用 pdftotext/渲染/OCR；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 材料超 2MB | 跳过并记 `degradations`，不强行截断 |
| 坏 JSON/坏编码 | 容错读取（utf-8-sig→gb18030→latin-1），失败记 `errors` 继续处理其余材料 |
| 来源无全文 | 仅用给定元数据引用，缺失字段写 `unknown`，禁止补 DOI |
| 来源缺失/未读/访问失败 | `availability` 分别记 `missing`/`unread`/`access_failed` |
| 概念确实不对应 | `concept_match=mismatch`，区别于 missing/unread/access_failed |
| 材料间冲突 | 并列各方+来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 `errors` |

## G. 收口前最后三查 `[脚本 check]`

1. result.json 能被 `json.load` 正常读取；
2. `sources` 每条 `claim_id`/`ref_id` 都能在 material_index 或文献条目中找到；
3. `uncertainty` 覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/`[待核]` 标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
