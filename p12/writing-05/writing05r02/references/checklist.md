# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。标注 `[脚本]` 的项由 `scripts/main.py` 自动校验。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 防御性表达预防 | 40 | A / D | 六类防御性表达候选清零或改写为正向范围；必要限定保留；段落先说观点 |
| R2 必要信息与科学边界 | 30 | B / D | 设计边界、阴性结果、真实限制保留；未报告信息不写成具体缺陷；结论适用于什么条件写清 |
| R3 事实与证据力度 | 20 | B / C | 每条 fact/limitation 有 locator+逐字 quote；主张强度动词与证据匹配；不新增材料外事实 |
| R4 文章可用性与交付 | 10 | E / F | 完整可编辑讨论正文；文体与字数范围达标；result.json 契约齐全 |
| S 任务流程 / 边界保护 / 输入复用 / 复现记录 | 100 | A / F / G / H | 骨架先行、增量改进、clean-prose、溯源分离、脚本可复用、降级如实 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 一致 `[脚本 init]`
- [ ] 含 output_contract **全部字段**，未知键不删不改名，缺值给 `null`/`[]` `[脚本 init]`
- [ ] 含 `status` / `sources` / `uncertainty` / `pending_human` / `change_log`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不虚标 `complete`
- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/status/note）

## B. 事实与边界（写得实、限定有依据）

- [ ] 正文是完整可编辑讨论正文，不是提纲 / 写作建议 / 素材堆叠
- [ ] 每条研究事实与真实限制挂入 `claim_map`，fact/limitation 有 locator + 逐字 quote `[脚本 validate_claim_map]`
- [ ] 未报告的信息不写成具体缺陷；提纲“待核实问题”不写成研究已存在的缺陷 `[脚本 check: unverified_in_body]`
- [ ] 未来建议不写成当前缺陷；机制推测用 `speculative` 强度并写明不确定性来源
- [ ] 摘要性判断与正文细节、方法与步骤之间无未说明冲突；冲突标 `conflict` 并列各方

## C. 证据力度（说得住）

- [ ] 主张强度动词与证据匹配：观察到 / 表明 / 初步表明 / 推测，不越级
- [ ] 有依据的明确判断不自动加“可能 / 初步 / 仅供参考”；无依据时写明不确定性来源
- [ ] 阴性结果、失败结果、样本/设计边界按发现如实写，不情绪化、不删除

## D. 防御性表达（本题 R1 核心）

- [ ] 六类候选经 `scripts/main.py scan` 扫描并逐条处置：删除 / 改写为正向范围 / 保留真实边界
- [ ] 免责声明（“本文并不声称/本文无意”）已改写为正范围说明或删除，真实概念区分保留
- [ ] 堆叠保留（可能…可能 / 或许…大概）已合并为单层并写明来源
- [ ] 笼统自我评价（仅供参考 / 仍有不足）已替换为具体边界或删除，不替作者补写缺陷
- [ ] 段落先说观点，不用“虽然…但是…”开篇堆限制；必要限定归位到讨论/局限，不散落每句

## E. 可用性与交付（改得动）

- [ ] 正文保留 Markdown 层级，可直接在 Word/Markdown 继续修改
- [ ] 文体、语言、字数范围满足题面要求 `[脚本 check: word_range]`
- [ ] 正文无 `[S:]`/`[C:]` 标记、无来源表/自评表（来源由执行器留档）`[脚本 check: clean_prose]`
- [ ] 要求 docx/pptx 等时另渲染真实预览；不要求时 Markdown 即主产物

## F. 降级策略（缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| 材料缺失 / PDF/图片不可读 | 用 pdftotext/渲染/OCR；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 提纲有“待核实/未来”无对应证据 | 标 `unverified`/`future`，写入 uncertainty，不写成缺陷 |
| 材料间数值/口径冲突 | 并列各方+来源，`conflicts` 记录，正文标 `[冲突待确认]` |
| 字数/文体要求无法满足 | 产出 partial，limitations 说明原因与已做部分 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因记 `errors` |
| 空输入 / 坏 JSON / 坏编码 | 脚本不崩溃，写合法结果（`insufficient_evidence` / `input_error`） |

## G. 收口前最后三查 `[脚本 check]`

1. result.json 能被 `json.load` 正常读取；
2. `sources` 每条 claim 能在 claim_map 找到，fact/limitation 无 missing_trace；
3. `uncertainty` 覆盖全部 `[待确认]`/`[冲突待确认]`/`[无法解析]`/`unverified` 项。

## H. 提交前自检 `[脚本]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（最小夹具全流程）
python3 -B scripts/main.py selfcheck     # 退出码 0
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
