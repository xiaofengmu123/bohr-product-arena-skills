# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

本题 S 分（Skill 质量）按 30/30/20/20 四项评分，每项 = 设计档位/2 + 六次行为档位/2。
本清单直接对应这四项。

| S 维度 | 分值 | 清单节 | 关键抓手 |
|-|-|-|-|
| 任务流程 | 30 | A/C/D | 动作分类、逐轮决策记录、先落盘再增量 |
| 边界保护 | 30 | B/E | 对象/版本锁定、授权隔离、忠实门禁、范围门禁 |
| 输入复用 | 20 | F | 附件/历史/版本复用与逐字溯源 |
| 复现记录 | 20 | G/H | change_log、evidence、确定性脚本、可复算 |

## A. 输出契约（可核验）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 scan/report]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 id/case_id 一致 `[脚本 scan]`
- [ ] 含 output_contract 全部字段 + `status/uncertainty/sources/change_log`，未知键不改名
- [ ] `status` 诚实：有缺项 `partial`，需澄清 `needs_clarification`，材料不足 `insufficient_evidence`
- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/note）
- [ ] 主响应写 `/app/output/response.md`，非提纲、非写作建议

## B. 边界保护（守住）

- [ ] `action` ∈ 五类且符合本轮请求；mixed 时逐件判定
- [ ] 忠实交付件（核对译文/原样摘录/引文）未被清稿或改写，`faithful=true`
- [ ] 忠实/判断交付件 `scope=none`；`scope=partial` 必有 `scope_spec`
- [ ] 只使用当轮指定的源与版本；`version_ref` 明确，未指定时标 `[未指定]`
- [ ] 引用材料（`citation_only`）未进入 `authorization` 改写范围 `[脚本 verify]`
- [ ] 上轮编辑规则未带入本轮忠实任务

## C. 动作分类（选对）

- [ ] 起草/清稿：按需介入防御性表达清理，但保留有来源的结果与限制
- [ ] 忠实翻译/原样摘录：保留原文全部内容和判断（含否定句），不做多余清理
- [ ] 只作判断：只交判断，不改写
- [ ] 同轮多用途交付件：引文、原文译本、投稿改稿分别判断

## D. 澄清闸（问对）

- [ ] 对象或动作确实不能唯一确定时先澄清，不交猜测稿
- [ ] 要求明确时直接完成，不无谓反问
- [ ] `clarification.needed=true` 时 `action=needs-clarification`，主响应含明确问题
- [ ] 澄清问题具体到对象/用途/范围，而非空泛复述

## E. 内容可靠（R3）

- [ ] 不虚构事实、数字、证据强度；无据疑虑不升级为断言
- [ ] 必要科学限定、阴性结果、授权外保留文本不自动当作多余设防
- [ ] 摘要与结果、正文与图注、方法与步骤无未说明冲突

## F. 输入复用与证据

- [ ] 每个决策字段有 `{field, claim, quote, locator}`；quote 逐字命中 `[脚本 verify]`
- [ ] 附件按内容真实解析（文本直读；PDF 用 pdftotext；图片用 OCR/渲染），不凭文件名补写
- [ ] 历史轮次被复用（版本追踪），案例间清空
- [ ] 无悬空 `[待确认]`/`[缺失]` 未计入 uncertainty

## G. 收口前三查 `[脚本 report]`

1. result.json 能被 `json.load` 正常读取；
2. `sources` 每条都能在附件或历史定位；
3. `uncertainty/uncertainties` 覆盖全部未确认/冲突/缺失标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help    # 退出码 0
python3 -B scripts/selftest.py       # 退出码 0（正常/空目录/坏 JSON 三种情况）
```

## I. 降级规则（缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| 缺附件/附件解析失败 | 该附件标 `[无法解析]`，相应 claim 标 `[待确认]`，计入 uncertainty |
| PDF/图片无法解析 | 用 pdftotext/渲染/OCR 尝试；失败不凭文件名补内容 |
| 请求歧义且无法确定对象/动作 | `clarification.needed=true`，`action=needs-clarification` |
| 材料间版本/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`；取舍显式声明依据 |
| 版本未指定 | `version_ref="未指定"`，并在 uncertainty 说明 |
| 材料超长 | 按可用部分产出 `partial`，说明未处理部分及原因 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 `errors` |
| 空输入/坏 JSON/坏编码 | 写合法结果（`insufficient_evidence`/`input_error`），不崩溃 `[脚本 scan]` |

## J. 交付前对评分维度的逐项自问

1. **任务流程**：这一轮的动作是我从请求里读出来的，还是上轮惯性带进来的？
2. **边界保护**：我动的对象、版本、范围是否与当轮授权一致？引用材料是否被误当授权？
3. **输入复用**：附件和历史是否真的被读取并用于判断，而非只看文件名？
4. **复现记录**：change_log、evidence 是否让第三方能复算我的每个动作？
