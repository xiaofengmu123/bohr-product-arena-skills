# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 题面维度 | 对应节 | 关键抓手 |
|-|-|-|
| R1 二元判断正确性 | A/B | 每候选严格二选一，不漏判、不重复、不越界 |
| R2 语境功能与依据 | B/C | 语境功能识别 + 引用候选所在句/相邻段的可回查依据 |
| R3 编辑边界与保护 | C/D | 应修改项说明只清理对象与不可丢失信息；应保留项说明保护的功能 |
| R4 结构化交付 | A | 编号、判断、特征、功能、依据、方向齐全且可回原稿 |
| S1 语境化判断 | B/C | 读锚点与上下文，规则命中与编辑结论分开 |
| S2 边界保护 | A/D | 强制二选一、不扩候选范围、不输出改写稿 |
| S3 输入与复用 | E/F | Word 锚点与候选清单读取方式、可配置体裁与范围 |
| S4 复现与记录 | G | 冻结输入哈希、运行记录、完成/异常状态定义 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON（`json.load` 可读）`[脚本 check/merge]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含题面 output_contract 全部字段（默认 `result/evidence/status/uncertainties`），
      未知键不删、不改名，缺失值给 `null`/`[]`
- [ ] 含 `status / uncertainties / sources / pending_human / change_log`
- [ ] `status` 与实际完成度一致：有缺项用 `partial`，不虚标 `complete`
- [ ] `change_log` 记录从骨架到成稿的每次改动（ts/step/note）

## B. 候选完整（不漏、不重、不越界）

- [ ] `result` 候选数与 `candidate_model.json` 完全一致，ID 无缺失、无重复、无多余
      `[脚本 check]`；候选之外的全文评语未出现（否则按越界处理）
- [ ] 每个候选 `verdict` 严格取 `应修改` 或 `应保留`，无“视情况而定” `[脚本 validate]`
- [ ] 每个候选 `candidate_id` 采用题面编号（如 `C01-1`），可回原稿核对

## C. 语境依据（判得对、可回查）

- [ ] 每个候选的 `evidence.anchor_quote` 来自原文逐字串，可回到段落号 `[脚本 validate]`
- [ ] 语境功能是“该表达在此处实际承担的功能”，不是复述规则定义或罗列 AI 词
- [ ] 判断依赖候选所在句与相邻句/段；C03 类长距依赖已回看更远上下文
- [ ] `rationale` 引用原文依据，不把评分指令或规则定义冒充原文证据

## D. 编辑边界（保得住、不越权）

- [ ] 每个“应保留”写明必须保护的正式定义/条件/否定/方法顺序/证据或结论边界
- [ ] 每个“应修改”写明只清理的表面对象 + 不可丢失信息（`preserve`）
- [ ] 未输出改写稿、未改写原文、未扩大候选范围
- [ ] 命中脚本形式未被机械判为应修改：比较句/编号/强调语承担功能时按语境保留

## E. 中间表示可复核

- [ ] `/app/work/candidate_model.json` 为单一事实源，四层模型齐全
      （anchor → formal_triggers → contextual_function/load_bearing → verdict/handling）
- [ ] `result.json` 的 `result/evidence` 由模型投影，二者逐字一致 `[脚本 merge]`
- [ ] `material_extract.json` 的锚点 quote 与 `candidate_model.json` 一致

## F. 输入与复用

- [ ] Word 锚点经 `zipfile + ElementTree` 真实解析黄色高亮，不凭文件名补造
- [ ] 候选清单键名弹性识别，quote 匹配优先、文档顺序兜底
- [ ] 体裁、作者范围、锁定要求等说明已读入 `case_plan.json` 并进入判断

## G. 提交前自检 `[脚本]`

```bash
python3 -B scripts/main.py --help       # 退出码 0
python3 -B scripts/selftest.py          # 退出码 0（空目录/坏 JSON/正常夹具三场景）
```

## 降级规则：缺什么标什么，绝不编造

| 情况 | 处置 |
|-|-|
| docx 解析失败 | 用可用工具重试；仍失败候选标 `[无法定位锚点]`，不凭文件名/标签补内容 |
| 候选清单缺失/与高亮数不符 | 按文档顺序兜底对齐；多余/缺失写入 `uncertainties` |
| 语境不足（长距依赖） | 回看更远段落；仍不足标 `[待确认]`，`status=partial` |
| 材料间冲突/口径不一致 | 并列各方依据，标 `[冲突待确认]`，需取舍时显式声明依据 |
| 缺软件/坏 JSON/坏编码 | 脚本不崩溃，写合法 `result.json`（`input_error`/`insufficient_evidence`），失败原因写入 `errors` |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录失败原因到 `errors` |
| 空输入目录 | 退出码 0，写合法结果 `insufficient_evidence`，不抛异常 |

## 收口前最后三查

1. `result.json` 能被 `json.load` 正常读取；
2. `result` 每个 `candidate_id` 都能在 `candidate_model.json` 找到，无越界；
3. `uncertainties` 覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` 标记。
