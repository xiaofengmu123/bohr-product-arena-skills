# 自检清单与降级规则

收口前逐条勾选；未通过按"处置动作"执行。`[脚本]` 表示 `scripts/main.py check` 或
`scripts/selftest.py` 已自动校验。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 防御性表达预防 | 40 | B | 待核实问题不写成缺陷；无据退让删除/降格 |
| R2 必要信息与科学边界 | 30 | B/C | 真实限制与阴性结果保留；边界精确、有依据 |
| R3 事实与证据力度 | 20 | C | 语气与证据一致；数值/样本量/边界有 locator+quote |
| R4 文章可用性与交付 | 10 | D/E | 完整可编辑正文；文体与字数达标；正文零标注 |
| S-任务流程 30 | 30 | F | 先落 partial 骨架、再增量、终复核 |
| S-边界保护 30 | 30 | B/G | 不虚构、不删设计边界、忠实锁定范围 |
| S-输入复用 20 | 20 | G | 跨三案可复用；发现式输入解析 |
| S-复现记录 20 | 20 | H | 确定性、change_log、哈希可回查 |

## A. 输出契约

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本]`
- [ ] 含 `case_id`，与 case.json 的 `id`/`case_id` 一致 `[脚本]`
- [ ] 含 output_contract **全部字段**，未知键不删不改名，缺值给 `null`/`[]`
- [ ] 含 `status`/`sources`/`uncertainty`/`pending_human`/`change_log`/`runtime`/`errors`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不虚标 `complete`
- [ ] `change_log` 从骨架到成稿逐次留痕（ts/step/note）

## B. 主张分诊与防御性表达预防（R1/R2）

- [ ] 提纲中每条"待核实/可能/是否/会不会"项已归为 `open_question`，**未**写成"本研究缺陷"
- [ ] 无材料支持的退让（`unsupported_hedge`）已删除或降格为带依据的限定
- [ ] 真实设计边界、阴性结果、已报告限制（`limitation`）被保留并精确陈述
- [ ] 未来建议（`recommendation`）置于未来工作位置，句式是建议而非缺陷
- [ ] 有依据的发现未因退让变得含糊；摘要/正文与结果、方法无未说明冲突

## C. 证据溯源与语气（R3）

- [ ] 每条 claim 有 `category` + `locator` + **逐字 quote**；quote 为材料原文字串 `[脚本]`
- [ ] 每个数值/单位/样本量/边界/阴性结果都有 locator 可回溯，无裸数字补写
- [ ] 语气与证据匹配：明确结果用"表明/观察到"，初步结果用"提示"，未报告不写"缺陷"
- [ ] 无凭领域常识补写材料中不存在的事实；补写处标 `[待确认]` 并计入 `uncertainty`
- [ ] `sources` 每条 `claim_id` 在索引中真实存在，`locator`/`quote` 齐全 `[脚本]`

## D. 正文可用性（R4）

- [ ] 主产物是完整讨论正文，不是提纲、写作建议或素材堆叠
- [ ] 文体与字数范围符合契约 `[脚本 check 字数]`
- [ ] **正文零标注**：无 `[S:]`/`[C:]`、来源表、自评表、证据映射 `[脚本]`
- [ ] 章节/段落层级可编辑，可直接在 Word/Markdown 继续修改
- [ ] 缺项显式标 `[待确认]`/`[缺失]`，冲突标 `[冲突待确认]`，并写入 uncertainty/pending_human

## E. 流程合规（S-任务流程）

- [ ] 前 3 分钟已 `init` 落盘 result.json 骨架 + material_index + contract_meta（status=partial）
- [ ] 之后只做增量改进；Step 3 `check`、Step 4 `merge` 均已执行
- [ ] 空输入/坏 JSON 已降级为合法 result.json，不崩溃 `[脚本 selftest]`

## F. 复现与确定性（S-复现记录）

- [ ] 同输入 + `SKILL_RUN_TS` 下两次 `init` 产物字节一致 `[脚本 selftest]`
- [ ] `change_log` 每次改动有 ts/step/note；重复 `check`/`merge` 幂等
- [ ] 运行记录（sources/uncertainty/change_log）齐全，可由执行器回查

## G. 降级策略（S-输入复用 / 边界保护）

规则：**缺什么标什么，绝不编造。**

| 情况 | 处置 |
|-|-|
| PDF/图片/Office 解析失败 | 用 `pdftotext`/渲染/OCR；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 提纲疑问无证据 | 归 `open_question`，写"值得进一步考察"，不写成缺陷 |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`；取舍时显式声明依据 |
| 文献取不到全文 | 仅用给定元数据；缺失字段写 `unknown`，禁止杜撰 DOI |
| 材料超长 | 按可用部分产出 `partial`，说明未处理部分及原因 |
| 文体/格式不认识 | 按可用部分产出 `partial`，写入 `uncertainty`/limitations |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录 `errors` |

## H. 提交前自检

```bash
python3 -B scripts/main.py --help   # 退出码 0
python3 -B scripts/selftest.py      # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
