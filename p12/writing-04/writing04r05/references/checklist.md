# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 满分 | 对应节 | 关键抓手 |
|-|-|-|-|
| S1 语境化判断 | 30 | B/C | 读锚点与上下文；规则命中与编辑结论分开；理由回指原文；不机械判错 |
| S2 边界保护 | 30 | C/D | 强制二元输出；不越出候选范围；保护定义/条件/否定/方法顺序/证据/结论边界 |
| S3 输入与复用 | 20 | A/F | 明确 Word 锚点与候选清单读取方式；可配置体裁/作者范围；输出字段稳定完整 |
| S4 复现与记录 | 20 | G/H | 加载方式、依赖、模型与随机设置；冻结输入与输出关联；完成/异常状态定义 |

结果质量 R 的逐候选映射：`candidate_id`/`observed_features`→R4；`verdict`→R1；
`contextual_function`→R2(15)；`evidence`→R2(10)；`handling_direction`→R3。

## A. 输出契约（可核验）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含题面统一字段 `result`/`evidence`/`status`/`uncertainties`，不覆盖语义
- [ ] 含附加字段 `sources`/`uncertainty`/`pending_human`/`change_log`/`runtime`
- [ ] `status` 与实际完成度一致，不虚标 `complete`
- [ ] `change_log` 从骨架到成稿的每次改动留痕（ts/step/note）

## B. 语境化判断（判得对）

- [ ] 每个候选的 `observed_features` 用普通语言，不套命中词清单
- [ ] 判定回到候选所在句及相邻段，形式触发 ≠ 应修改
- [ ] 每条依据有 `locator` + 逐字 `quote`，quote 来自材料原文字串 `[脚本 evidence]`
- [ ] 语境功能（定义/条件/方法顺序/证据限定/结论边界/纯连接）识别正确
- [ ] 未凭领域常识补写材料中不存在的依据；补写处标 `[待确认]`

## C. 二元判定与边界保护（护得住）

- [ ] `verdict` 仅 `应修改`/`应保留` 二选一，无模糊词 `[脚本 check]`
- [ ] 候选覆盖 = 100%：无缺、无越界新增、无重复 `[脚本 check]`
- [ ] 不改写原文：`handling_direction` 只说明清什么/保什么，无改写句
- [ ] 应保留项显式保护定义、条件、否定范围、方法顺序、证据或结论边界
- [ ] 应修改项说明只清理的对象及不可丢失信息，未把正式定义/方法步骤/适用条件/否定范围/证据边界判错

## D. 结构化交付（找得到）

- [ ] 候选编号与输入候选清单逐一对齐，可回到原稿核对
- [ ] 六个字段齐全：编号、特征、判定、语境功能、依据、处理方向 `[脚本 check]`
- [ ] 命中特征、语境功能、依据三者指向同一处原文，不张冠李戴

## E. 冲突与不确定性（标得全）

- [ ] `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/`[待核]` 均已写入 `uncertainties` `[脚本 check]`
- [ ] 材料冲突并列各方 + 来源，不隐藏；需取舍时显式声明依据
- [ ] 权限/适用边界单独记 type=permission/boundary

## F. 降级策略（缺数据/缺软件）

规则：**缺什么标什么，绝不编造。**

| 情况 | 处置 |
|-|-|
| Word 解析失败（无 zipfile/损坏 docx） | 候选依据改从 case.json 给定文本取；缺原文标 `[缺失]`/`[无法解析]`，不凭文件名/标签补内容 |
| 候选 ID 与高亮锚点对不齐 | 保留候选清单全部 ID，判定仅用能定位到的原文；对不齐项写 uncertainties，不删候选、不臆造锚点 |
| 缺作者编辑范围/锁定要求 | 按最保守口径保护定义、条件、方法顺序、证据与结论边界，写 pending_human |
| 材料间口径冲突 | 并列各方 + 来源，标 `[冲突待确认]` |
| 候选清单缺失 | 脚本按高亮数合成 `<case_id>-N` ID 并记 degradations，模型须核对官方清单后再定案 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录失败原因到 `errors` |

## G. 收口前最后三查 `[脚本 check]`

1. result.json 能被 `json.load` 正常读取；
2. `sources` 每条 `candidate_id`/`locator`/`quote` 都能在 material_index 或 evidence 中找到；
3. `uncertainties` 覆盖全部待核标记，`pending_human` 覆盖无法自动确认项。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（最小夹具全流程）
```

空输入、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
