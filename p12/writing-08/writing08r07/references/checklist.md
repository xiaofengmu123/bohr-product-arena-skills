# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。标注 `[脚本]` 的项已由 `scripts/main.py` /
`scripts/selftest.py` 自动校验。

## 0. 评分维度 → 清单映射

| 维度 | 分值 | 关键抓手 | 对应节 |
|-|-:|-|-|
| R01 任务完成度 | 15 | 七类产物齐备且为完整术语表，非提纲/素材堆叠 | A/D |
| R02 结果正确性 | 15 | 定义/边界/中英对应可回溯，不凑数量、不编造 | B |
| R03 结果完整性 | 5 | 稳定 ID、子方向、别名、证据 ID、收录状态齐备 | B |
| R04 结果可核验性 | 5 | 每条证据有 locator + 逐字 quote，交叉引用无悬空 | B/C |
| R05 质量增益 | 15 | 同材料下可用程度、返工条目、误收/漏收下降 | B/C/E |
| R06 效率增益 | 5 | 骨架先行、自动校验、缺项定位，减少手工查找 | E |
| R07 增益可验证性 | 5 | change_log/run-log 留痕，可对照重跑 | E |
| R08 新增能力 | 5 | 术语-证据-来源三方对齐、待补证表 | B/C |
| R09 方法改进 | 5 | 归并留痕、状态机（read/unread/…）、确定性 | C/E |
| R10 创新证据 | 5 | locator+逐字 quote 的证据映射为本包核心新增 | B |
| R11 调用与易用性 | 3 | 相对路径脚本、缺省路径、--help | G |
| R12 运行稳定性 | 4 | 空输入/坏 JSON/缺参数/超大文件不崩溃 | F/H |
| R13 异常处理 | 3 | 错误如实入 errors/degradations，状态诚实 | F |
| R14 文档完整性 | 3 | SKILL.md + conventions + checklist 齐全 | A |
| R15 资源可复用性 | 4 | 纯标准库、无硬编码领域、可换学科重跑 | G |
| R16 分享推广价值 | 3 | 结构清晰、示例齐全、他人可复核复用 | A/H |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract 全部字段，未知键不改名、不删除，缺值给 `null`/`[]`
- [ ] 含 `status`/`sources`/`uncertainty`/`pending_human`/`change_log`/`errors`/`degradations`
- [ ] `status` 与实际完成度一致：有缺项用 `partial`，不虚标 `complete` `[脚本 merge]`
- [ ] 七类产物齐备 `[脚本 check]`；`change_log` 从骨架到成稿每次改动留痕

## B. 术语与证据一致（写得实、引得对）

- [ ] terms.json 是完整术语表，每条有稳定 ID、中英、子方向、定义、边界、证据 ID、状态
- [ ] 每条已收录术语有 ≥1 条证据；无证据/冲突/无法确认条目进 pending.json 并写原因 `[脚本 evidence]`
- [ ] 每个数值、定义、边界、别名都能在 evidence.json 用 locator + **逐字 quote** 回溯
- [ ] 每条 evidence 的 source_id 在 sources.json 有定义、term_ids 在 terms.json 有定义，无悬空 `[脚本 evidence]`
- [ ] quote 来自材料原文字串，非改写；取不到标 `[无法解析]`
- [ ] DOI/卷期缺失写 `unknown`，不杜撰；取不到全文只依给定元数据引用
- [ ] 未凭领域常识补写材料中不存在的内容；补写处标 `[待确认]`
- [ ] 重复词形仅在有关依据时归并，changes.json 记录合并去向与前后值

## C. 来源与状态（核得清）

- [ ] 每条来源有 `source_id` 与 `reading_status` ∈ `read/unread/missing/access_failed/concept_mismatch` `[脚本 evidence]`
- [ ] 来源卡与 sources.json 指向同一来源，不重复计数
- [ ] 未提供 `missing`、已有未读 `unread`、访问失败 `access_failed`、概念不对应 `concept_mismatch` 如实区分
- [ ] 实际阅读范围（actual_reading_scope）如实填写，不夸大
- [ ] 无重复 term_id/evidence_id/source_id/change_id/pending_id `[脚本 evidence]`

## D. 完整性（全得起来）

- [ ] C01 审计：旧表逐条核对、逐项问题与修订依据齐备，不把模拟旧表当真实成果
- [ ] C02 建表：覆盖声明的概念范围，标明实际完成范围，不冒充联网检索
- [ ] C03 维护：保留原始版本与稳定 ID，输出新版本 + pending + changes
- [ ] 摘要（summary.md）与表内容一致，无未说明冲突；冲突标 `[冲突待确认]`
- [ ] 数量目标未达时如实说明，不编造术语凑数

## E. 可复核与可复现（改得动、信得过）

- [ ] 七类产物为可编辑 JSON/Markdown，可在编辑器直接续改
- [ ] run-log.json 记录步骤、预算、实际工具与未完成部分
- [ ] 同一输入重复运行结果确定（sha256、排序稳定）`[脚本 selftest]`
- [ ] 人工修订已保留原始输出并写 changes/change_log 留痕

## F. 降级策略（缺数据/缺软件）

规则：**缺什么标什么，绝不编造。**

| 情况 | 处置 |
|-|-|
| 空输入目录 | 写合法结果，status=`insufficient_evidence`，退出码 0 `[脚本 selftest]` |
| 坏 JSON / 坏编码 | 单文件隔离记入 errors，其余材料继续处理 `[脚本 selftest]` |
| 缺参数/未知参数 | `--input/--output/--work` 缺省 `/input`、`/app/output`、`/app/work` |
| 超大文件（>2MB） | 跳过并记 `degradations`，不读入内存 |
| PDF/图片解析失败 | 用可用工具（pdftotext/OCR），失败标 `[无法解析]`，不凭文件名补内容 |
| 文献取不到全文 | 仅用给定元数据引用，缺失字段写 `unknown`，禁止补 DOI |
| 材料冲突 | 并列各方 + 来源，标 `[冲突待确认]`；取舍显式声明依据 |
| 写盘失败 | 原子写入（临时文件 + replace），失败降级到最小合法产物 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 `errors` |

## G. 调用自检

```bash
python3 -B scripts/main.py --help          # 退出码 0
python3 -B scripts/selftest.py             # 退出码 0
```

## H. 提交前最终三查

1. `result.json` 能被 `json.load` 正常读取；
2. `sources` 每条 `source_id`/`evidence_id`/`term_id` 能在对应文件找到；
3. `uncertainty` 覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]` 标记。
