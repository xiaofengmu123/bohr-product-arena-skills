# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。`[脚本]` 表示可自动校验。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 防御性表达预防 | 40 | A/B | 无依据的退让被改写/去除；有依据的限定保留并挂证据 |
| R2 必要信息与科学边界 | 30 | B/C | 设计边界、阴性结果、真实限制保留；不把未报告信息写成具体缺陷 |
| R3 事实与证据力度 | 20 | B/D | 数值/单位/样本量/显著性逐条可回溯（locator+quote），结论力度与证据一致 |
| R4 文章可用性与交付 | 10 | E | 完整可编辑正文、指定文体与字数、契约字段齐备 |
| S 任务流程 / 边界保护 / 输入复用 / 复现记录 | 各 20–30 | A/F/G/H | 先落盘骨架、容错读取、跨案例复用、自检与留痕 |

## A. 输出契约（可核验）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id`，与 `case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 `output_contract` 全字段，未知键不删不改名，缺失值给 `null`/`[]`
- [ ] 含 `status / sources / uncertainty / pending_human / change_log`
- [ ] `status` 与实际完成度一致，有缺项用 `partial`，不虚标 `complete`
- [ ] `change_log` 从骨架到成稿逐次留痕（ts/step/note）

## B. 三分类与防御性表达（R1/R2 核心）

- [ ] 每条主张已归入 finding / question / suggestion / limitation / boundary / negative_result
- [ ] 提纲中的「待核实」项**没有**被写成既成缺陷；要么有依据作答，要么转 question/suggestion
- [ ] 无依据的削弱词（可能/或许/也许/似乎/不确定/may/might/unclear/preliminary 等）已去除或改写
- [ ] 有依据的限定（真实限制/设计边界/阴性结果）保留，且 `hedge=supported` 挂证据
- [ ] 未报告的信息没有被写成具体缺陷；缺项标 `[待确认]`/`[缺失]`，计入 `uncertainty`
- [ ] `audit` 的 `unsupported_hedges` / `unmapped_hedges` 已逐条复核处置 `[脚本 audit]`

## C. 边界与阴性结果（R2）

- [ ] 设计边界（纳入/排除、样本、条件、时间窗）写入正文适用条件
- [ ] 阴性结果、无显著差异如实呈现，未被删改
- [ ] `lost_boundaries` 为空：每个 boundary/negative_result/limitation 的 claim_text 都在正文出现 `[脚本 audit]`

## D. 事实与证据力度（R3）

- [ ] 每个数值/单位/样本量/显著性都有 `claim_id`，无裸数字
- [ ] 每条 claim 在 evidence_map 有 `source_locator + 逐字 source_quote`，quote 来自材料原文 `[脚本 check]`
- [ ] `claim_type` 与 `evidence_strength` 与材料一致；推断标 `inferred`，假设标 `hypothesized`
- [ ] 没有凭领域常识补写材料不存在的事实；补写处标 `[待确认]`
- [ ] 无 orphan claim、无无源数字句 `[脚本 audit]`

## E. 文章可用性与交付（R4）

- [ ] 正文是完整可编辑章节稿，不是提纲、写作建议或素材堆叠
- [ ] 符合指定文体与字数范围（`spec.word_range`）`[脚本 check]`
- [ ] 正文不附来源表/自评表，保持干净可续编
- [ ] 摘要（若要求）与结果、正文与图注、方法与步骤无未说明冲突
- [ ] 要求 docx 时已另渲染真实预览

## F. 复现记录（S 复现记录）

- [ ] `contract_meta.json`、`material_index.json`、`evidence_map.json` 落在 `/app/work/`
- [ ] 相同输入两次运行结果一致（确定性：同骨架、同审计、同状态）
- [ ] `errors`/`degradations` 如实记录失败与降级，不隐瞒

## G. 降级策略（缺数据/缺软件，S 输入复用）

规则：**缺什么标什么，绝不编造。**

| 情况 | 处置 |
|-|-|
| case.json 缺失 | status=`insufficient_evidence`，合法 result.json，不抛异常 |
| 坏 JSON / 坏编码 | status=`input_error`，写 `errors`，继续处理其余材料 |
| PDF/图片解析失败 | 用 pdftotext/OCR；失败标 `[无法解析]`，不凭文件名补内容 |
| 图表缺图注 | 图注标 `[缺失]`，正文相应描述标 `[待确认]`，计入 `uncertainty` |
| 文献取不到全文 | 仅用给定元数据引用；缺失字段写 `unknown`，不杜撰 DOI |
| 材料数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`，取舍时显式声明依据 |
| 材料超长 / 格式不认识 | 按可用部分产出 `partial`，limitations 说明未处理部分 |
| 无字数/文体说明 | 用给定材料合理推断，`spec` 留空并记 `degradations` |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录失败原因到 `errors` |

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、正常流程、无源数字 → partial、补齐证据 → complete 五种情况均需验证：
写合法 result.json、不抛异常、状态诚实。
