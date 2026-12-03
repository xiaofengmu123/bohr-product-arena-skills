# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。标 `[脚本]` 的项由 `check`/`seal` 自动校验。

## 0. 评分维度 → 清单映射

| 维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 二元判断正确性 | 50 | B | 候选等权；仅 `应修改`/`应保留` 二值，逐项覆盖不遗漏 |
| R2 语境功能与依据 | 25 | B/C | 语境功能识别 + 可回查 quote/locator |
| R3 编辑边界与保护 | 15 | D | 不越出候选范围、不改写原文、保护定义/条件/方法顺序/证据/结论边界 |
| R4 结构化交付 | 10 | A/B | 六字段齐全、可回原稿核对 |
| S1 语境化判断 | 30 | B/C/E | 规则命中与编辑结论分离，理由回指原文 |
| S2 边界保护 | 30 | D | 强制二元、不扩候选、对修改项说明保留内容 |
| S3 输入与复用 | 20 | A/F | 明确 Word 锚点/候选清单读取，可配置体裁/范围/语境 |
| S4 复现与记录 | 20 | G/H | 加载方式、依赖、模型与随机设置、完成与异常状态 |

## A. 输出契约（结构化交付）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本]`
- [ ] 含 `case_id`，与 `/input/case.json` 一致（缺省 `unknown`）`[脚本 init]`
- [ ] 含题面统一字段：`case_id`/`result`/`evidence`/`status`/`uncertainties` `[脚本]`
- [ ] 含附加字段：`sources`/`pending_human`/`change_log`
- [ ] `status` 诚实：有缺项用 `partial`/`insufficient_evidence`，不虚标 `complete` `[脚本]`
- [ ] `change_log` 记录 init/seal 改动（确定性，无时间戳）

## B. 二元判断（R1，最高权重）

- [ ] 逐候选输出，覆盖输入清单全部候选，无缺项 `[脚本 coverage.missing]`
- [ ] 不扩大候选范围：无清单外候选 `[脚本 coverage.extra]`
- [ ] 无重复候选 `[脚本 coverage.duplicate]`
- [ ] `verdict` 仅取 `应修改`/`应保留` 二值 `[脚本 verdict_issues]`
- [ ] 每个判定都基于该句语境，而非"命中即错"或"命中即保留"的机械规则

## C. 语境功能与可回查依据（R2）

- [ ] 每个候选有 `contextual_function`：定义/条件/方法顺序/否定范围/证据限定/结论边界/
      程度排序/比较/纯连接/强调/章节功能之一，非空 `[脚本]`
- [ ] `evidence.locator` 非空且可定位 `[脚本]`
- [ ] `evidence.quote` 为材料逐字子串，可在 `quote_corpus` 中定位 `[脚本 evidence_issues]`
- [ ] `features` 用普通语言描述命中的形式特征，不照抄规则定义
- [ ] 候选所在句 + 前后相邻句已回读（C01 侧重本段与相邻句，C03 需回看更远上下文）

## D. 编辑边界与保护（R3，严重误伤红线）

- [ ] 不改写原文：产物只含判决与方向，不含改写稿
- [ ] 不扩大候选范围：不把未命中句子列为处理对象
- [ ] 对 `应修改`：说明只清理的对象 + 不可损失信息（`protected` 非空）
- [ ] 对 `应保留`：说明必须保护的定义/条件/方法顺序/证据边界/章节功能（`protected` 非空）
- [ ] 承担正式定义、方法步骤、适用条件、否定范围或证据边界的候选，非有具体可引依据不得判
      `应修改`；存疑时保护优先（判 `应保留`）

## E. 语境化判断（S1）

- [ ] 把"命中形式特征"与"是否应修改"分开：形式触发不自动等于应修改
- [ ] 理由回指原文，不把评分指令或规则定义冒充原文证据
- [ ] 区分：纯连接/程度排序（常保留）与因果限定/临床边界/证据限制（必须保护）

## F. 输入与复用（S3）

- [ ] 读取 `/input/case.json`（候选清单、编辑范围、锁定要求、术语/研究设计说明）与
      `/input/task.md`（题目与评分约定）
- [ ] 读取 Word 锚点：docx 正文 + 黄色高亮片段（`work/manuscript.txt`）`[脚本 init]`
- [ ] 可配置体裁（医学综述/生态学论文/社会学项目论证）、作者范围与指定语境

## G. 复现与记录（S4）

- [ ] 加载方式：`/skills/weekly-skill` 下相对路径 `scripts/main.py` 调用
- [ ] 依赖：仅 Python 标准库；模型温度 0（确定性解码）
- [ ] 候选按编号字典序处理，同输入两次运行产物逐字节一致 `[脚本 seal 幂等]`
- [ ] `check` 的 `content_digest` 两次运行一致；`seal` 记录 `sealed_digest`

## H. 降级策略

| 场景 | 处置 |
|-|-|
| 候选清单缺失 | `status=insufficient_evidence`，`uncertainties` 说明，不编造候选编号或判定 |
| 无黄色高亮/无法定位锚点 | 依 case.json 候选锚点文本定位；仍失败标 `[无法解析]` |
| docx 损坏/非标准 | `docx_errors` 记录，正文不可读时标 `insufficient_evidence` |
| 候选数与高亮数不等 | 不强制对齐，`suggested_alignment` 留空，由 Agent 依候选描述核对 |
| 材料冲突 | 并列各方 + 来源，写入 `uncertainties`，不隐藏 |
| 无法确认的判定 | 写入 `pending_human`，`status=partial`，不硬判 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因写 `errors`/`uncertainties` |

## I. 收口三查（提交前）

1. `python3 scripts/main.py check --result /app/output/result.json --index /app/work/material_index.json`
   无 `errors`、`verdict_issues`、`evidence_issues`，`coverage` 无 missing/extra/duplicate。
2. `python3 scripts/main.py seal ...` 后 `status=complete`、`sealed_digest` 生成；再跑一次
   `seal`，`result.json` 字节一致。
3. `python3 scripts/selftest.py` 退出码 0。
