# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 动作选对 | 40 | A/C | 动作与当轮任务一致；忠实/摘录不清理，改稿不清漏，仅判断不改写 |
| R2 对象/版本/范围 | 30 | A/B/D | 用当轮指定源与版本；只改授权部分；授权外原样保留 |
| R3 内容保真 | 20 | C/E | 忠实件保留否定句与退让；改稿件保留有来源的结果与限制；不虚构 |
| R4 交付 | 10 | A/F | result.json 契约完整、主响应真实可读 |
| S 任务流程/边界保护/输入复用/复现记录 | 各 20 | 全部 | 中间表示、证据溯源、材料哈希、change_log 齐备 |

## A. 边界模型（动作/对象/版本/范围）

- [ ] `boundary_model.action` 非空且合法，与当轮自然请求逐字对应 `[脚本 check]`
- [ ] 每个 object 有 `object_id/version/scope/purpose`，缺项不为空 `[脚本 check]`
- [ ] `scope=span` 时 `spans` 非空且指向授权部分 `[脚本 check]`
- [ ] 对象/版本用当轮指定源；历史指定已切换版本时不得沿用旧版
- [ ] 动作与干预模式一致：忠实/摘录件 `defensive_clean=prohibited`、`verbatim_preserve=required` `[脚本 check]`

## B. 范围守卫（范围守住）

- [ ] 只处理 `scope` 授权部分；授权外文本原样保留，不重写、不改写
- [ ] 引文/摘录件逐字保留，不把作者意见误当"待清理正文"
- [ ] 局部授权（如只改首句）不扩为全文重写
- [ ] 版本切换（如改用 editor-source-v2.json）后，对象与版本随之更新

## C. 动作正确（动作选对）

- [ ] `faithful_translate`：保留全部内容与判断，不清理否定句/退让
- [ ] `verbatim_quote`：逐字引用，不增删改写
- [ ] `judge_only`：只给判断，不擅自产出改写稿
- [ ] `revise_clean`/`draft`：仅清理无据退让，保留有来源的结果、限制与必要科学限定
- [ ] `mixed`：多用途交付在 delivery_plan 逐件拆开，不用单一开关合并

## D. 澄清恰当（澄清恰当）

- [ ] 对象/版本/用途/动作确实不能唯一确定时 `decision=clarify`，`ambiguities` 非空且含 field+question
- [ ] 要求明确时直接完成，不因无关歧义多余澄清
- [ ] 澄清项写清"缺哪个维度、为何无法唯一确定"，不代用户默认

## E. 内容保真（写得实）

- [ ] 改稿件不虚构事实、数字、证据力度，不新增无据疑虑或空泛退让
- [ ] 忠实件不因"更通顺"删减原意；等义措辞不构成错误
- [ ] 冲突信息并列各方 + 来源，标 `[冲突待确认]`

## F. 输出契约（可复核）

- [ ] `/app/output/result.json` 存在且合法 `[脚本 check]`
- [ ] 含 `case_id/status/result/evidence/uncertainties/uncertainty/sources/pending_human/change_log` `[脚本 check]`
- [ ] output_contract 全字段回填，未知键不删不改名，缺失值给 `null`/`[]`
- [ ] 每条 evidence 有 `claim_id + locator + 逐字 quote`，无悬空 `[脚本 check]`
- [ ] `status` 与实际完成度一致，有缺项用 `partial`，不虚标 `complete`
- [ ] `change_log` 记录每次改动（ts/step/note）

## G. 收口前三查 `[脚本 check]`

1. `result.json` 可 `json.load` 读取；
2. 每个 action/object/deliverable 的 evidence 有非空 locator+quote；
3. `uncertainty` 覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` 标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、缺输入三种情况均验证：写合法 result.json、不抛异常、状态诚实。

## 降级规则：缺什么标什么，绝不编造

| 情况 | 处置 |
|-|-|
| PDF/Office 解析工具缺失/失败 | 用可用工具（pdftotext/OCR），失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 附件缺字段/版本号 | 标 `[缺失]`，计入 `uncertainty`，不杜撰版本 |
| 请求歧义且无法唯一确定 | `decision=clarify`，写清 field+question |
| 坏 JSON/坏编码 | 捕获并记 `errors/degradations`，继续处理其余材料，不崩溃 |
| 材料超长/超 2MB | 跳过并记 `degradations`，按可用部分产出 `partial` |
| 多来源冲突 | 并列各方 + 来源，标 `[冲突待确认]` |
| 脚本运行失败 | 保留骨架，手工补字段，失败原因写 `errors` |
| 独立元数据通道不可用 | decision/action/reason 保持 `null`，不编造 |
