# 自检清单与降级规则（checklist.md）

收口前逐条勾选；未通过时按右侧动作处置。`[脚本]` 项由 scripts 自动校验。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| 实际效果 R | 40 | A/B/C/D | 二元判断正确；语境功能与可回查依据；编辑边界；结构化交付 |
| 使用增益 V | 20 | B/C/E | 相对基线逐项增量：判断/依据/边界/交付更稳，且不新增严重误伤 |
| Skill 质量 S | 40 | A–H | 语境化判断、边界保护、输入复用、复现与记录 |

对应 R 分项：R1 二元判断 50、R2 语境功能与依据 25、R3 编辑边界与保护 15、R4 结构化交付 10。

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且可 `json.load` `[脚本]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 `output_contract` 全部字段，未知键不删不改名，缺值给 `null`/`[]`
- [ ] 含 `result` / `evidence` / `status` / `uncertainties`（统一外层字段）
- [ ] `status` 诚实：有 PENDING/缺口/降级用 `partial`，不得虚标 `complete` `[脚本 check]`
- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/note）

## B. 语境判断（判得对）

- [ ] 对每个候选输出 `id`、`feature`、二选一 `verdict`、`function`、`evidence`、`direction`
- [ ] `verdict` 只出现 `应修改` / `应保留`，无第三值、无 PENDING `[脚本 evidence]`
- [ ] 判断基于候选所在句 + 相邻句，不凭领域常识补写；补写处标 `[待确认]`
- [ ] 形式命中不自动判"应修改"：先判该表达是否承担定义/条件/顺序/证据边界/结论边界
- [ ] 纯连接、程度排序、编号结构、强调语等各自按其语境功能判定，不一刀切

## C. 证据与依据（回得去）

- [ ] 每个候选有 `locator` + 逐字 `quote`，quote 来自材料原文 `[脚本 evidence]`
- [ ] quote 能在 `material_index.json` 的 `documents` 中回查 `[脚本 evidence]`
- [ ] 候选 id 与输入清单/高亮锚点一一对应，无缺失、无重复、无越界 `[脚本 check]`
- [ ] `evidence[]` 的 claim_id 与 result 候选 id 一致

## D. 编辑边界（改得准）

- [ ] 不改写原文、不输出改写稿、不扩大候选范围
- [ ] "应保留"说明保护的定义/条件/否定范围/方法顺序/证据边界/章节功能
- [ ] "应修改"说明只清理的对象与不可丢失信息；不主张删除或削弱关键功能
- [ ] 候选之外的全文评语不写入 result[]（避免 R3 越界）

## E. 可复用性（用得起来）

- [ ] Word 锚点与候选清单的读取方式明确（.docx 高亮 span + case.json candidates）`[脚本 init]`
- [ ] 可配置体裁、作者编辑范围、锁定要求（读取材料中的约束并纳入判断）
- [ ] 输出字段稳定完整，可被程序确定性检查
- [ ] 换学科（医学综述/生态论文/社会学论证）不需改脚本，只换输入

## F. 降级与不确定性（缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| `.docx` 解析失败 | 标 `[无法解析]`，写入 `uncertainties`/`gaps`，不凭文件名补内容 |
| 旧版 `.doc` | 标准库不支持，标 `[无法解析]`，提示转为 .docx 或提供候选清单 |
| 候选锚点未在正文定位 | `locator=[未定位]`，quote 用清单原文并标 `[待确认]`，计入 uncertainty |
| 无 Word 材料 / 无候选清单 | status=`insufficient_evidence`，列出缺口，不生成示例判断 |
| 材料间冲突/口径不一 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 语境不足以二选一 | 仍按最可辩护方向给出二元判断，同时在 `uncertainty` 说明依据强度与待核点 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 `errors` |
| 输入为空 / 坏 JSON / 坏编码 | 不崩溃，写合法结果（`insufficient_evidence`/`input_error`） |

## G. 收口前最后三查 `[脚本 check]`

1. result.json 可 `json.load` 读取；
2. `result[]` 覆盖输入候选全集，无悬空/重复/越界 id；
3. 所有 `[待确认]`/`[缺失]`/`[无法解析]`/`[冲突待确认]`/`[待核]` 标记均已在 `uncertainties` 登记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help      # 退出码 0
python3 -B scripts/selftest.py         # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、缺输入三种情况各验证一次：写合法 result.json、不抛异常、状态诚实。
