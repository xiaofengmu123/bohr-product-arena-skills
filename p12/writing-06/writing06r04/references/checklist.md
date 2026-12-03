# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。标注 `[脚本]` 的条目由
`scripts/main.py evidence|check|merge` 自动校验。

## 0. 评分维度 → 清单映射

| 维度 | 分值 | 对应节 | 关键抓手 |
|---|---|---|---|
| R1 多余防御性表达处理 | 40 | B | 三分类覆盖 D1/D2/D3；只删问题句；改后无残留无据退让 |
| R2 必要信息与科学边界 | 30 | C | 受保护清单完整；key_tokens 未丢失；存疑保留 |
| R3 事实与证据力度 | 20 | B/C | 每条改动 locator + 逐字 quote；quote_before 可在原稿定位 |
| R4 改稿可用性与交付 | 10 | A/D | 完整修订稿 + 可读改动说明；干净正文可直接使用 |
| S 任务流程/边界保护/输入复用/复现记录 | 100 | 全部 + A/E/F | 骨架先行、边界保护、三案复用、留痕 |

## A. 输出契约（可核验）

- [ ] `/app/output/result.json` 合法 JSON 且含 `case_id` + `result.text` + `evidence` + `status` + `uncertainties` `[脚本]`
- [ ] `case_id` 与 case.json 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] output_contract 全部键原样回填，未知键不删不改名
- [ ] `status` 诚实；有缺项用 `partial`，不虚标 `complete`
- [ ] `change_log` 从骨架到成稿每次改动留痕

## B. 多余防御性表达处理（写得准）

- [ ] 逐句分类完成：D1 无据疑虑 / D2 强主张自否 / D3 空泛退让 全覆盖
- [ ] 只改问题句，不做全文重写；改后无新增无据表述
- [ ] 每个删除/改写条目在 changes.json 有 `reason` + 材料依据 `[脚本]`
- [ ] 原文已合适的句子标 `keep`，不强行改动
- [ ] 无残留的空泛退让（"可能只是偶然""尚需更多研究"且无具体下一步）

## C. 必要信息与科学边界（守得住）

- [ ] 受保护清单覆盖：数据/数值/单位/样本量/比较对象/阴性结果/真实限制/后续建议/授权范围
- [ ] 每个 protected item 有 `locator` + 逐字 `quote` + 唯一 `key_tokens` `[脚本]`
- [ ] 每个 key_token 仍在修订稿中 `[脚本 check]`；丢失即修复或改标 `keep`
- [ ] 未删除非随机设计、阴性结果、研究明确报告的限制、作者后续建议
- [ ] 授权范围外文本（方法/结果/摘要/参考文献）未改动
- [ ] 存疑条目走保守默认：保留 + `[待确认]`，未无据删除

## D. 改稿可用性（改得动）

- [ ] `manuscript.md` 是完整可编辑讨论正文，非提纲/建议/素材堆叠
- [ ] 面向作者的正文为去标记干净文本，可直接使用
- [ ] `changes.md` 说明主要改动 + 材料依据，作者可复核
- [ ] 若题面要求 docx/PDF，已另渲染真实预览

## E. 复现记录（查得清）

- [ ] 材料索引含 sha256、路径、parse_status，来源可回溯
- [ ] 每条改动 `quote_before`/`quote_after` 逐字可定位 `[脚本 evidence]`
- [ ] 无悬空 `[A:]/[S:]/[Q:]` 标记、无台账未使用条目 `[脚本 evidence]`
- [ ] 同输入两次运行结果一致（脚本确定性、无随机源）

## F. 降级策略（缺什么标什么，绝不编造）

| 情况 | 处置 |
|---|---|
| PDF 解析失败/无 pdftotext | 标 `[无法解析]`，写 `degradations`，不凭文件名/标签补内容 |
| 材料缺数值/缺报告 | 该处写 `[缺失]`，进入 `uncertainties`，不硬填 |
| 材料间冲突 | 并列各方 + 来源，标 `[冲突待确认]`，取舍时显式声明依据 |
| 存疑的退让/限定 | 保守默认保留 + `[待确认]`，绝不无据删除必要边界 |
| 材料超长/格式不认识 | 按可用部分产出 `partial`，`limitations` 说明未处理部分 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因写 `errors` |
| 空输入 | 退出码 0，写 `insufficient_evidence`，不崩溃 |
| 坏 JSON/坏编码 | 写 `input_error` + `errors`，继续处理其余可读材料 |

## G. 提交前最后三查 `[脚本]`

```bash
python3 -B scripts/main.py --help    # 退出码 0
python3 -B scripts/selftest.py       # 退出码 0（正常全流程 + 空输入 + 坏 JSON）
python3 -B scripts/main.py selfcheck # 同上，JSON 输出
```

空目录、坏 JSON、缺输入三种情况均已验证：写合法 result.json、不抛异常、状态诚实。
