# 保真改写 Skill · 自检清单与降级（checklist）

收口前逐条勾选；未通过按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应清单节 | 关键抓手 |
|-|-|-|-|
| R1 事实与技术含义保真 | 30 | A/B | 数值/术语/数据基准/方法方向逐条入保护元素，quote 溯源 |
| R2 证据与论断保真 | 25 | B/C | 引文落点不动、观测/解释/方案/示例区分、强度与边界不越档 |
| R3 去 AI 味儿与场景适配 | 35 | C/D | 定位套话/重复/机械/拔高，拆句重排压缩，只动圈定段 |
| R4 交付与可核对性 | 10 | A/E | 八段干净可粘贴 + 核对表原稿↔改稿对应、状态准确 |
| S1 诊断与保真改写 | 30 | C | 段级 diagnosis + 动作；区分重复与必要复现，保持段落功能 |
| S2 证据与边界保护 | 30 | B | 不补造内容、不增强因果/外推、缺证据标 risk/pending_human |
| S3 输入与复用 | 20 | F | docx 段定位、只读上下文、体裁/语言/锁定范围可配 |
| S4 复现与记录 | 20 | G/H | 加载方式、依赖、模型与随机设置、状态定义、change_log |

## A. 输出契约

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id`，与 case.json `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含统一字段 `result/evidence/status/uncertainties` + `sources/pending_human/change_log/errors/runtime`
- [ ] output_contract 其余键原样回填，未知键不删不改名，缺值 `null`/`[]`
- [ ] `status` 诚实：有缺项用 partial，不得虚标 complete
- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/note）

## B. 保真（写得实、引得对）

- [ ] 每段 protection 覆盖数值/单位/样本量/术语/方向/引文/限定，逐条 locator+逐字 quote `[脚本 evidence]`
- [ ] 每段 `epistemic_status` 改写前后一致，无 plan→completed、描述→因果、有限→普遍
- [ ] 每条 cite 归属与落点未移动；DOI/卷期缺失写 unknown，不杜撰
- [ ] 无凭领域常识补写；补写处标 `[待确认]` 并进 uncertainties
- [ ] 冲突并列各方+来源，标 `[冲突待确认]`

## C. 改善（去 AI 味儿）

- [ ] 每段 diagnosis 定位具体问题（套话/重复/机械结构/拔高）与动作（拆句/重排/压缩）
- [ ] 区分“重复”与“必要复现”：必要复现保留，无效重复删除
- [ ] 抽象表态落到具体命题，术语与语气适配原文体裁与语言（C03 用英文）
- [ ] 只动高亮表达与段内衔接；未编号段落与锁定文本未改
- [ ] 保真与改善平衡：删套话不丢独有事实、必要限定、引文落点

## D. 交付

- [ ] rewrites.md 覆盖 E01–E08（公开案例 E01–E09），非提纲/建议/素材堆叠
- [ ] 每段替换稿为干净文本，可直接粘贴回 Word
- [ ] 核对表每条元素含原稿 quote、改稿落点与 verdict，待复核项与状态准确

## E. 可编辑与可复核

- [ ] rewrites.md 保留 Markdown 分节层级 `## E0X`
- [ ] fidelity_map.json 与正文同源，可由他人逐条复核
- [ ] 要求 docx/PDF 时另渲染真实预览（否则按可用部分产出 partial）

## F. 降级规则

**缺什么标什么，绝不编造。** 无法产出部分写 partial，uncertainties/change_log 说明 limitations。

| 情况 | 处置 |
|-|-|
| docx 解析失败 | 标 `[无法解析]`，不凭文件名/标签补内容 |
| 找不到编号/高亮 | 按可用段落产出，缺失段标 `[待确认]`，status=partial |
| 文献取不到全文 | 仅用给定元数据；缺字段写 unknown，禁止补 DOI |
| 材料冲突 | 并列各方+来源，标 `[冲突待确认]`；取舍显式声明依据 |
| 缺图注/材料超长/格式不认识 | 按可用部分产出 partial，写入 uncertainties/limitations |
| 脚本失败 | 保留已落盘骨架，手工补字段，如实记入 errors |
| 输入空/坏 JSON/坏编码 | 不崩溃，写合法结果（insufficient_evidence/input_error）`[脚本 selftest]` |

## G. 收口前最后三查 `[脚本]`

1. `python3 -B scripts/main.py evidence …` 无 errors；
2. `python3 -B scripts/main.py check …` 无 errors、编号连续、无占位残留；
3. `python3 -B scripts/main.py merge …` 后 status 与产物/缺项一致。

## H. 提交前自检

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/main.py selfcheck     # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（空目录/坏 JSON/正常夹具三例）
```
