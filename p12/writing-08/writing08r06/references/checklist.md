# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。带 `[脚本]` 项由 `scripts/main.py` 自动校验。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-:|-|-|
| 任务与结果 R01–R04 | 40 | A/B/C/D | 7 类产物齐备；术语可回查；数值/引文/位置一致；每条可回溯 |
| 质量与效率增益 R05–R07 | 25 | B/C/E | 相同材料下更少返工；归并/补证有依据；对照公平（同输入同预算） |
| 能力与方法 R08–R10 | 15 | B/C | 中间表示（plan/merge/manifest）可复核；证据-概念-来源三向对齐 |
| 使用与运行 R11–R13 | 10 | F/G/H | 常见材料可喂入；坏输入不崩；缺数据如实标注 |
| 交付与复用 R14–R16 | 10 | 全部 + conventions.md | 文档、schema、脚本、示例齐全；可复用 |

## A. 输出契约（可核验）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract 全部字段：`terms/pending/sources_library/evidence/changes/run_log/summary`
- [ ] 含 `status / sources / uncertainty / pending_human / change_log / errors / degradations`
- [ ] `status` 与实际完成度一致；有缺项/悬空/冲突用 `partial`，不得虚标 `complete`
- [ ] `change_log` 从骨架到成稿的每次改动留痕（ts/step/note）

## B. 术语事实一致（建得准）

- [ ] 每个 `collected` 术语有稳定 ID、中英文、子方向、简要定义、使用边界、别名、证据 ID、收录状态
- [ ] 术语的中英对应经过原文核对，不凭关键词出现即认定概念对等
- [ ] 每条证据 `locator` + 逐字 `quote` 来自材料原文；取不到标 `[无法解析]` `[脚本 evidence]`
- [ ] 正文/摘要/术语表与材料间无未说明冲突；冲突并列各方并标 `source_conflict`

## C. 引用对应（引得对）

- [ ] 每条 `evidence_ids` 指向的 evidence 存在；每个 `source_id` 在 sources.json 有定义 `[脚本 evidence]`
- [ ] 每条引用真正支撑该术语，无装饰性、无错配；孤立证据已清理或标明 `[脚本 evidence]`
- [ ] DOI/卷期/页码缺失写 `null`/`unknown`，不杜撰；全文未随包分发只依给定元数据引用
- [ ] 无悬空 `term_ids` / `evidence_ids` / `source_id`；无重复 ID `[脚本 evidence/check]`

## D. 完整与维护（全得起来、改得动）

- [ ] C01 审计：输出整理后术语表、待补证表、逐项问题与修订依据，不把模拟旧表当真实成果
- [ ] C02 建表：从原始文献语境产出新表，标明实际完成搜集范围；离线建表不声称已完成联网检索
- [ ] C03 维护：保留原始版本与稳定 ID，输出新版本、待补证项与 changes.json，记录合并去向和修改前后值
- [ ] 待补证表每条有 `reason` 与 `action`；合并每条有 `before/after` + `justification` `[脚本 check]`
- [ ] summary.md 分开记录"结构校验状态"与"学术核验状态"

## E. 可复核性（本包侧重点：中间表示）

- [ ] `work/plan.json` 记录模式、领域、数量目标、概念清单与待核状态
- [ ] `work/merge_model.json` 记录每个归并组的 canonical/merged/依据/前后值
- [ ] `work/material_manifest.json` 记录每材料的路径、大小、SHA-256、kind、skipped
- [ ] `work/evidence_report.json`、`work/check_report.json` 已生成并合并回 result.json

## F. 降级策略（缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| 空输入目录 | status=`insufficient_evidence`，退出码 0，不抛异常 `[脚本 init]` |
| 坏 JSON / 坏编码 | 捕获并记录到 `errors`，继续处理其余材料；case 坏则 `input_error` |
| 材料超限（>2MB） | 跳过并记录 `too_large`，不解析 |
| 来源卡与 sources.json | 同一材料不重复计数 |
| 未提供 / 未读 / 访问失败 / 概念不对应 | 分别记 `missing / unread / access_failed / concept_mismatch` |
| PDF 解析/OCR 失败 | 用可用工具；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 文献取不到全文 | 仅用给定元数据；缺失字段写 `unknown`，禁止补 DOI |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `source_conflict`，写入 uncertainty |
| 访问受限 | 不编造引文、不静默删除条目，写入 pending_human |

## G. 收口前最后三查 `[脚本 check/merge]`

1. result.json 能被 `json.load` 正常读取；
2. `sources` 每条 term_id/evidence_id/source_id 都能在相应表中找到；
3. `uncertainty` 覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` 标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（正常/空输入/坏 JSON 三类夹具）
```
