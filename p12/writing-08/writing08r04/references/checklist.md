# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 本清单对应节 | 关键抓手 |
|-|-|-|-|
| 任务与结果 | 40 | A/B/C | 术语表完整可回查、中英对应正确、待补证表如实、逐条可核验 |
| 质量与效率增益 | 25 | B/C/E | 相同材料下可用程度提升、返工条目下降、对照公平 |
| 能力与方法 | 15 | B/C | 术语-证据-来源三向绑定、中英对应逐项核验、重复归并留痕、缺项检测 |
| 使用与运行 | 10 | F/G/H | 换领域/篇幅/完整度稳定；缺图注/冲突/无全文/超长/格式不认识的识别处置 |
| 交付与复用 | 10 | 全部 + conventions.md | SKILL.md、schema、脚本可复用、示例与适用范围齐全 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] `deliverables` 含 output_contract **全部字段**，未知键不删不改名，缺失值给 null/[] `[脚本 init]`
- [ ] 含 `status`/`sources`/`uncertainty`/`pending_human`/`change_log`/`errors`/`degradations`/`runtime`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不得虚标 `complete` `[脚本 merge]`
- [ ] `change_log` 从骨架到成稿的每次改动留痕（ts/step/note）

## B. 事实一致（写得实）

- [ ] terms.json 每条含稳定 ID、中英文、子方向、定义、使用边界、别名、证据 ID、收录状态
- [ ] 每个术语的 `evidence_ids` 非空且可解析 `[脚本 evidence]`
- [ ] 每条证据有 `source_id` + `locator` + **逐字 quote**，quote 来自材料原文字串 `[脚本 evidence]`
- [ ] 中文/英文/定义/边界四要素都回溯到材料；无凭领域常识补写；补写处已标并进待补证
- [ ] 术语收录状态与评审状态分开记录；未核验项标 `needs_review`，不默认为 confirmed

## C. 引用与归并（引得对、并得明）

- [ ] 每条证据的 `source_id` 可解析到 sources.json `[脚本 evidence]`
- [ ] 每个 source 的 `status`/`read_scope` 合法 `[脚本 check]`；`missing/unread/access_failed/concept_mismatch` 严格区分
- [ ] DOI/卷期缺失写 `unknown`，不杜撰；取不到全文只依给定元数据引用
- [ ] 重复词形归并/修订/弃用在 changes.json 留痕（before/after + 依据 + 合并去向）
- [ ] 无悬空 source_id/evidence_id/term_id `[脚本 evidence/check]`

## D. 章节完整（全得起来）

- [ ] 覆盖任务要求的术语表、待补证表、证据与来源、变更、运行记录、summary 全部产物
- [ ] 建表任务（C02）标明实际完成的搜集范围；维护任务（C03）保留原始版本与稳定 ID
- [ ] summary.md 写明完成范围、limitations、待办；缺项显式标注而非静默缺失

## E. 可编辑性（改得动）

- [ ] 产物均为 JSON/Markdown，可直接编辑并逐条复核
- [ ] 术语 ID 稳定，维护时不重排；changes.json 可还原任意一步的 before/after

## F. 降级策略（缺数据/缺软件）

规则：**缺什么标什么，绝不编造。** 无法产出部分写 `partial`，在 uncertainty/limitations 说明。

| 情况 | 处置 |
|-|-|
| PDF 解析工具缺失/失败 | 用可用工具（pdftotext/渲染/OCR）；失败标 `access_failed`，不凭文件名/标签补内容 |
| 图表缺原文/缺定义 | 该条进 `pending.json` 记 `insufficient_evidence`；不计入已收录术语 |
| 文献取不到全文 | 仅用给定元数据引用；`read_scope` 写真实范围，DOI 写 `unknown`，禁止补 DOI |
| 中英对应冲突/不确定 | 并列各方 + 来源，进 `pending.json` 标 `conflicting`/`insufficient_evidence` |
| 材料超长 | 按可用部分产出 `partial`，未处理部分写入 `runtime.unfinished` 与 limitations |
| 来源卡与 sources.json 重复 | 同一材料只建一个 source_id，阅读版与结构化版不重复计数 |
| 格式不认识 | 按可用部分产出，缺项显式标注，不硬套 schema |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 `errors` |

## G. 收口前最后三查 `[脚本 check]`

1. result.json 能被 `json.load` 正常读取；
2. `sources` 每条 `source_id` 都能在 sources.json 中找到；每条 evidence 的 source_id 可解析；
3. `uncertainty` 覆盖全部占位 quote、缺口、冲突、缺失；无"结构通过但内容未核验"的漏报。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help      # 退出码 0
python3 -B scripts/selftest.py         # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实
（`insufficient_evidence`/`input_error`）。
