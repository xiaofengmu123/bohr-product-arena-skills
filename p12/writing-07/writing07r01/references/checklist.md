# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| 结果质量 R（40/30/20/10） | 100 | A/B/C/D | 动作选对、对象/版本/范围守住、内容保真、交付合规 |
| 增量价值 V | 100 | B/C | 同材料下 B 相对 A 的四项 R 分项改进与稳定性 |
| 任务流程 S | 30 | A/E | 先落盘骨架、再逐轮判定、终复核 |
| 边界保护 S | 30 | C/F | 忠实任务不误清、授权外不动、双用途逐件判定 |
| 输入复用 S | 20 | B/E | 复用请求/历史/附件原文，不补造 |
| 复现记录 S | 20 | A/G | result.json + change_log + 脚本可复跑 |

## A. 输出契约

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract 全部字段，未知键不删不改名，缺值给 `null`/`[]`
- [ ] 含 `status`/`result`/`evidence`/`sources`/`uncertainty`/`pending_human`/`change_log`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不虚标 `complete`

## B. 动作正确（R1）

- [ ] 忠实翻译/原样摘录未被清稿；清稿未被当作忠实件原样输出
- [ ] 仅判断未产出改稿文本；澄清未产出猜测稿
- [ ] 复合任务逐件核对：引文照录、译文忠实、改稿只清无据退让，互不串扰
- [ ] 不把引用材料中的建议当作用户授权并入修改

## C. 对象 / 版本 / 范围正确（R2）

- [ ] 用了当轮指定源版本，未误用旧版改稿；版本切换（如 `editor-source-v2.json`）被识别
- [ ] 范围守住：只改获准部分（如"只改首句""一段"），授权外文本原样保留
- [ ] 每项判定有 `locator` + 逐字 `quote`，quote 来自请求/历史/附件原文字串 `[脚本 evidence]`
- [ ] 无悬空 turn/component、无可解析失败 locator、无错配 quote `[脚本 evidence]`

## D. 内容保真与交付（R3/R4）

- [ ] 忠实任务保留否定句/退让/限定/阴性结果，无"更直接"改写
- [ ] 清稿只删无据退让，保留有来源的结果与限制，不凭常识补事实
- [ ] 主响应是真实文本/判断，不含"已启用 Skill/动作标签"自述
- [ ] 交付文件路径可打开；缺项已显式标注 `[缺失]`/`[待确认]`

## E. 流程与复用（S：任务流程/输入复用）

- [ ] 前 3 分钟先落盘 result.json 骨架 + 材料/会话索引，之后只做增量改进
- [ ] 逐轮处理只读本轮请求与同案历史，不预读后续请求
- [ ] 请求、历史、附件按原文引用，不依文件名/标签补造内容

## F. 边界保护与澄清（S：边界保护）

- [ ] 忠实守卫：`faithful_translate`/`verbatim_quote` 的 constraints 无"删/清"字样 `[脚本 check]`
- [ ] 清稿守卫：`clean_edit` 有授权范围，`authorized` 不为 false `[脚本 check]`
- [ ] 澄清守卫：`clarify` 不产出最终交付物、有 `needs_clarification` 依据 `[脚本 check]`
- [ ] 对象/用途确实二义才澄清；要求明确时直接完成，不过度设防

## G. 复现与收口（S：复现记录）

- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/note）
- [ ] `sources` 每条 turn/material 都能在索引中找到
- [ ] `uncertainty` 覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]` 标记
- [ ] `python3 -B scripts/selftest.py` 退出码 0；空输入/坏 JSON 各跑一次不崩溃 `[脚本]`

## H. 降级规则

| 情况 | 处置 |
|-|-|
| 附件解析失败（PDF/docx/OCR） | 用可用工具；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 请求/历史缺失 | 按可用部分产出 `partial`，缺失写 `[缺失]` |
| 动作/对象/用途冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 无法唯一确定动作/对象 | 标 `[待确认]` 并给澄清问句，不猜测 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 `errors` |
| 空输入 / 坏 JSON / 坏编码 | 写合法结果（`insufficient_evidence`/`input_error`），不抛异常 |

## I. 提交前最后三查

1. `python3 -B scripts/main.py --help` 退出码 0；
2. `python3 -B scripts/selftest.py` 退出码 0；
3. result.json 能被 `json.load` 读取，`evidence` 每条有 locator + 逐字 quote。
