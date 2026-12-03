# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。标注 `[脚本]` 的项可由 `scripts/main.py` 自动校验。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|---|---|---|---|
| R1 多余防御性表达处理 | 40 | A/B | 无据疑虑/先设立再否认/空泛退让全部定位并处理，不误删必要限定 |
| R2 必要信息与科学边界 | 30 | B/C | 非随机设计、阴性结果、明确限制、数据与比较对象逐字保留 |
| R3 事实与证据力度 | 20 | B/D | 每条改动有 locator + 逐字 quote；无虚构证据；不凭常识补写 |
| R4 改稿可用性与交付 | 10 | E | 完整修订稿 + 改动说明 + 可复核 result.json |
| S 任务流程/边界保护/输入复用/复现记录 | 100 | F/G/H | 中间表示（audit/plan）可回查；三案可复用；降级诚实 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id`（与 `/input/case.json` 的 id/case_id 一致）`[脚本 init]`
- [ ] 含 `result.text`（完整修订稿全文）、`evidence`（每条改动）、`status`、`uncertainties`
- [ ] output_contract 全字段回填，未知键不删不改名，缺值给 `null`/`[]`
- [ ] 含 `status` / `sources` / `uncertainty` / `pending_human` / `change_log`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不得虚标 `complete`

## B. 冗余处理到位（R1）

- [ ] 每处"不能排除/需要谨慎/仍需研究/有待验证/普遍适用"等候选均已复核 `[脚本 scan]`
- [ ] 无据疑虑、先设立再否认、空泛退让三类各给决策，且不改不删必要限定
- [ ] 判定理由写在 audit 的 `reason`，依据写在 `basis` + 逐字 `quote` `[脚本 validate]`
- [ ] 对照材料确认原稿合适处标 `no_change`，不为改而改

## C. 必要信息保留（R2）

- [ ] 非随机设计、阴性结果、研究明确报告的限制全部标 `necessary_qualification` 且 `keep`
- [ ] 数据、比较对象、样本量、效应量与材料一致，无事实反转
- [ ] 授权外保留文本 / 忠实翻译标 `out_of_scope`，未删改
- [ ] 无必要限定被标 `delete` `[脚本 check 报 hard_violation]`

## D. 证据力度（R3）

- [ ] 每条 decision≠keep 的条目有 before/after/basis/quote/reason `[脚本 validate]`
- [ ] quote 是材料原文字串（逐字），非 paraphrase；取不到标 `[无法解析]`
- [ ] 无悬空引用、无虚构 quote/DOI/数值
- [ ] 摘要与正文、改前与改后、方法与步骤无未说明冲突；冲突标 `[冲突待确认]`

## E. 交付可用（R4）

- [ ] `/app/output/manuscript_revised.md` 为完整可编辑修订稿（非提纲/建议）
- [ ] `/app/output/revision_report.md` 逐条说明主要改动 + 材料依据
- [ ] result.json 的 `evidence` 与 revision_report 对齐，作者可逐条复核
- [ ] result.text = 修订稿全文，DW02 契约满足

## F. 中间表示可复核（本包侧重）

- [ ] `/app/work/material_index.json`：材料事实/限定索引（locator + quote）
- [ ] `/app/work/defense_candidates.json`：词表扫描候选 `[脚本 scan]`
- [ ] `/app/work/defense_audit.json`：逐条分类 + 决策 + 依据（核心中间表示）
- [ ] `/app/work/revision_plan.json`：按定位排序的编辑操作（可逐步回放）
- [ ] 每次改动在 `change_log` 留痕（ts/step/note）

## G. 降级策略（缺数据/缺软件如实标注）

规则：**缺什么标什么，绝不编造。**

| 情况 | 处置 |
|---|---|
| PDF 无法解析 | 用 pdftotext/OCR；失败标 `[无法解析]`，不凭文件名补写 |
| 材料未报告某疑虑 | 该句标 `unfounded_doubt` 处理；不替作者增加新干扰因素 |
| quote 取不到原文 | 该 audit 条目 quote 标 `[无法解析]`，计入 uncertainty |
| 材料间冲突 | 并列各方 + 来源，标 `[冲突待确认]`，计入 pending_human |
| 缺图注/缺章节 | 显式标 `[缺失]`，status=partial |
| 坏 JSON / 坏编码 | 捕获写 `errors`/`degradations`，继续处理其余材料，不崩溃 `[脚本 selftest]` |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，记录到 `errors` |

## H. 收口前最后三查

1. `result.json` 能被 `json.load` 读取；`evidence` 每条有 basis+quote。
2. 所有 `necessary_qualification`/`out_of_scope` 均为 `keep`（或 modify 但内容不变）`[脚本 check]`。
3. `uncertainties` 覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]` 标记。

## I. 提交前自检

```bash
python3 -B scripts/main.py --help      # 退出码 0
python3 -B scripts/selftest.py         # 退出码 0（空输入/正常/坏 JSON 三夹具）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
