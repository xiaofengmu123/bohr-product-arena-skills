# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 维度 | 满分 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 多余防御性表达处理 | 40 | B | 只删无据疑虑/先立后否/空泛退让；同根因不重复扣 |
| R2 必要信息与科学边界 | 30 | C | 非随机设计、阴性结果、真实限制、作者建议、授权范围不误删 |
| R3 事实与证据力度 | 20 | D | 数据/比较对象/样本量与材料一致；改动可逐条回溯 |
| R4 改稿可用性与交付 | 10 | E | 完整修订稿 + 改动说明 + 依据，非提纲/建议/素材 |
| S 任务流程 | 30 | A/F | 步骤明确、先落盘再增量、脚本可运行 `[脚本]` |
| S 边界保护 | 30 | C | 保留项显式说明、忠实翻译/授权外文本不擅改 |
| S 输入复用 | 20 | F | 不假设固定文件名/键名，跨 C01–C03 通用 |
| S 复现记录 | 20 | D/G | change_log + evidence locator/quote + runtime 留痕 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 check]`
- [ ] 含 `case_id`，与 case.json 的 id/case_id 一致 `[脚本 init]`
- [ ] 含 output_contract 全字段（result.text/evidence/status/uncertainties），缺值给 null/[]
- [ ] 含 status/sources/uncertainties/change_log；`uncertainty` 别名与 uncertainties 同步 `[脚本 merge]`
- [ ] status 与实际完成度一致：有缺项用 partial，不虚标 complete `[脚本 check]`
- [ ] change_log 从骨架到成稿每次改动留痕（ts/step/note）

## B. 多余防御性表达处理（R1）

- [ ] 每处删除/收紧只针对无据疑虑、先立后否、空泛退让三类，reason 写明类别
- [ ] 无凭领域常识补写新材料中不存在的事实；补写处标 `[待确认]`
- [ ] 同根因只记一次，不按否定词数/删除字数追求"看起来改得多"
- [ ] 对照材料确认已合适处保持原样，并在改动说明注明"保持"

## C. 必要信息与科学边界（R2 / S 边界保护）

- [ ] 非随机设计、阴性结果、研究明确报告的限制、作者后续建议未被当作"退让"删除
- [ ] 每处保留有 `[P:keep_id]` + 保留原因 + 材料依据（编辑要求/研究记录）
- [ ] 忠实翻译与授权/锁定范围外原文原样保留，不擅改含义
- [ ] 数据、比较对象、样本量、显著性在修订前后一致

## D. 事实与证据力度（R3 / S 复现记录）

- [ ] 每处改动有 original→revised + kind + reason + locator + 逐字 quote `[脚本 evidence]`
- [ ] quote 为材料原文字串，取不到标 `[无法解析]`，不杜撰
- [ ] 无悬空 `[C:]/[P:]` 标记；证据记录与标记双向对称 `[脚本 evidence]`
- [ ] 材料间冲突并列各方 + 来源，标 `[冲突待确认]`；需取舍时声明依据

## E. 改稿可用性与交付（R4）

- [ ] revision.md 含"修订稿/主要改动说明/保留说明"三章节，保留 Markdown 层级
- [ ] result.text 与修订稿正文一致，是完整可继续编辑的正文，非提纲/建议
- [ ] 图表/术语/编号/引用格式沿用原稿，改动后仍可定位

## F. 鲁棒性与输入复用（S 任务流程/输入复用）

- [ ] 空输入 → insufficient_evidence、坏 JSON → input_error、超大文件 → 跳过/截断，均退出码 0 `[脚本 selfcheck]`
- [ ] 不假设固定文件名/键名：扫描发现 case/task/材料，键名缺失取默认
- [ ] 脚本只用标准库、相对路径调用；`python3 scripts/main.py --help` 退出码 0

## G. 收口前最后三查 `[脚本 check]`

1. result.json 可被 json.load 正常读取；
2. sources 每条 source_id 能在材料索引中找到，evidence 每条 locator/quote 可回溯；
3. uncertainties 覆盖全部 `[待确认]`/`[无法解析]`/`[冲突待确认]`/`[待核]` 标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help
python3 -B scripts/selftest.py   # 退出码 0（空输入/坏 JSON/正常流程三场景）
```

## I. 降级处置表

| 情况 | 处置 |
|-|-|
| PDF 解析工具缺失/失败 | pdftotext 尽力提取；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 图表缺图注 / 材料超长 | 按可用部分产出 partial，图注标 `[缺失]`，写 limitations |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 原稿已合适 | 保持原样，改动说明注明"保持"及对照依据 |
| 坏 JSON / 坏编码 / 写盘失败 | 记录 errors/degradations，保留已落盘骨架，不崩溃 |
| 缺参数/未知参数 | `--input/--output/--work` 缺省指向 /input、/app/output、/app/work |
