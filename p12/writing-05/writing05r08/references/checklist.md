# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。`[脚本]` 项由 `scripts/main.py` 自动校验。

## 0. 评分维度 → 清单映射

本题 T = 0.4×R + 0.2×V + 0.4×S；R 分 R1—R4，S 分任务流程/边界保护/输入复用/复现记录。

| 评分项 | 满分 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 防御性表达预防 | 40 | B | 待核实问题不写缺陷、有据发现不被冲淡、无依据退让不出现 |
| R2 必要信息与科学边界 | 30 | B/C | 设计边界、阴性结果、真实限制保留；不把未报告信息写成具体缺陷 |
| R3 事实与证据力度 | 20 | A/C | 数值/单位/样本量逐字可溯；推断强度与证据一致；无编造 |
| R4 文章可用性与交付 | 10 | D/E | 完整讨论正文、可编辑、文体与字数范围达标、交付字段齐全 |
| S 任务流程 | 30 | 流程/第 1 节 | 六步流程、前 3 分钟骨架、增量改进、收口三查 |
| S 边界保护 | 30 | B/降级 | 状态分级硬规则、必要限定五条件、缺什么标什么 |
| S 输入复用 | 20 | A/降级 | 材料发现不假设文件名、output_contract 原样回填、跨三案通用 |
| S 复现记录 | 20 | A/F/G | material_index/evidence/check/result.json 全留痕、脚本确定性、自检通过 |

## A. 输入与输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 init]`
- [ ] 含 `case_id`，与 case.json 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract **全部字段**，未知键不删不改名，缺值 `null`/`[]`
- [ ] 含 `status`/`sources`/`uncertainty`/`pending_human`/`change_log`/`errors`/`degradations`
- [ ] `status` 诚实：有缺项 `partial`，材料不足 `insufficient_evidence`，坏输入 `input_error`
- [ ] 主产物 `/app/output/discussion.md`（或契约指定名）存在且为干净正文，无来源表/自评表

## B. 防御性表达预防（R1/R2，写得实、限得准）

- [ ] 提纲中的"待核实问题/会不会还有别的因素"**没有**被写成研究缺陷，而写成待核实项或未来工作
- [ ] 每处限定命中了必要五条件之一（论断/解释/范围/设计/读者使用），无笼统自我评价
- [ ] 无道歉式开场、叠层对冲、未声称之否认、反射式对比、自我评级等无信息防御句 `[脚本 check]`
- [ ] 阴性结果如实报告（含比较条件与指标），未病理化也未夸大；设计边界用正向范围表达
- [ ] 未报告的信息没有补写成具体缺陷；缺失处标 `[待确认]`/`[缺失]`，不在正文编造

## C. 事实与证据力度（R3，引得对）

- [ ] 每个数值/单位/样本量/显著性/图注都挂 `[S:claim_id]`，无裸数字
- [ ] 每条 claim 在 material_index 有 `locator` + **逐字 quote**，quote 来自材料原文 `[脚本 evidence]`
- [ ] 无悬空 `[S:]`/`[C:]`；无缺 locator/quote；`[C:key]` 在 citations 有定义 `[脚本 evidence]`
- [ ] 推断（inference）与事实（finding）措辞强度区分，不把推断写成唯一机制
- [ ] 文献字段（作者/年份/期刊/DOI）缺则 `unknown`，不杜撰 DOI/卷期/页码

## D. 章节与范围完整（全得起来）

- [ ] 是完整讨论正文（按逐案文体与结构要求），不是提纲、写作建议或素材堆叠
- [ ] 字数在逐案范围内（word_unit 正确时 `[脚本 check]` 报 in_range=true）
- [ ] 文体（formal/中文/英文/篇幅配比）与逐案要求一致
- [ ] 关键段落（发现回顾、边界与限制、与既往研究关系、意义、未来工作）按需齐备

## E. 可编辑性与交付（改得动）

- [ ] 正文保留 Markdown 段落结构，可直接继续编辑
- [ ] 正文不含内部标记 `[S:]`/`[C:]` 与自评表 `[脚本 finalize 去除]`
- [ ] 要求 docx 等格式时另渲染真实预览，文件齐全、路径有效

## F. 降级策略（缺数据/缺软件，如实标注）

| 情况 | 处置 |
|-|-|
| PDF/图片表格解析失败 | 用可用工具（pdftotext/OCR/渲染）；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 材料间数值/口径冲突 | 并列各方＋来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 文献取不到全文 | 仅用给定元数据引用，缺字段 `unknown`，禁止补 DOI |
| 提纲未指明文体/字数 | 在 contract_meta 留空并在 pending_human 说明；按最保守风格起草并标注 |
| 材料超长/格式不认识 | 按可用部分产出 `partial`，说明未处理部分；单文件 >2MB 跳过并记录 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记 `errors`；不虚标 `complete` |
| 输入为空/坏 JSON/坏编码 | 脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`） |

## G. 收口前最后三查 `[脚本 check + finalize]`

1. result.json 可 `json.load`；`sources` 每条 claim 都能在 material_index 找到；
2. `uncertainty` 覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/`[待核]`；
3. 最终正文已去除内部标记且不含来源表/自评表，字数/文体达标。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/main.py selfcheck     # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0
```

空目录、坏 JSON、缺输入三种情况均验证：写合法 result.json、不抛异常、状态诚实。
