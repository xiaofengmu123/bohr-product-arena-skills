# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 清单节 | 关键抓手 |
|-|-|-|-|
| R1 事实与技术含义保真 | 30 | B | 数值/单位/样本量/比较基准/术语/方向不漂移 |
| R2 证据与论断保真 | 25 | B/C | 引文落点、否定范围、层级区分、强度与边界 |
| R3 去 AI 味与场景适配 | 35 | B/D | 指定问题真正解决、具体顺畅、只改圈定段 |
| R4 交付与可核对 | 10 | A/D | 八段替换稿可直接粘贴、核对表对位准确 |
| S1 诊断与保真改写 | 30 | B | 定位问题、区分重复/必要复现、重组压缩保功能 |
| S2 证据与边界保护 | 30 | B/C/F | 不增强因果或外推、缺证据显式标出 |
| S3 输入与复用 | 20 | F | Word 目标段/只读上下文/核对字段读取方式 |
| S4 复现与记录 | 20 | A/F/H | 加载方式、依赖、随机设置、状态定义 |
| V 增量 | 100 封顶 | 全部 | 与基线公平对照，不新增保真错误 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 init/check]`
- [ ] 含 `case_id`，与 case.json 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract 全部字段（result/evidence/status/uncertainties），未知键不删不改名
- [ ] 含 `status` / `status_reason` / `sources` / `uncertainties` / `pending_human` / `change_log`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不得虚标 `complete` `[脚本 check]`
- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/note）

## B. 事实与证据一致（写得实、引得对）

- [ ] 逐段交付的是可直接替换的成稿，不是写作建议或素材堆叠
- [ ] 每个数值/单位/样本量/比较基准/术语/方向在核对表有原↔改对位，无裸改动
- [ ] 每条核对项有 `dimension` + `original`（逐字 quote）+ `replacement`，quote 来自材料原文
      `[脚本 evidence]`
- [ ] 引文落点未移位；共同前提与否定范围不变；观测/解释/方案/示例层级不混淆
- [ ] 结论强度与适用边界不扩大；不把计划/构造示例/解释写成已完成研究
- [ ] 没有凭领域常识补写材料中不存在的事实；补写处标 needs_review
- [ ] 无效重复已压缩、必要复现已保留并说明理由

## C. 引用与证据（引得对）

- [ ] 每条 evidence 有 locator + quote，能在材料中回溯 `[脚本 evidence]`
- [ ] 冲突并列双方+来源，标 needs_review；缺失字段写 `unknown`，不杜撰 DOI/引文
- [ ] 无悬空核对锚点、无无法回溯的原文 quote `[脚本 evidence]`

## D. 边界与交付（全得起来、改得动）

- [ ] E01–E08（公开开发案例 E01–E09）全部交付，缺段不得留空 `[脚本 check]`
- [ ] replacement 无 `[S:]/[C:]` 等污染标记，可直接粘贴
- [ ] 未编号段落未改动；锁定文本逐字符保留；固定 C01E01 保留例外写清理由
- [ ] 核对表覆盖 fact/evidence/expression/boundary 四维度 `[脚本 check]`
- [ ] 待复核项（needs_review）已在 uncertainties/pending_human 说明 `[脚本 check]`

## E. 复现与记录（改得动、可复核）

- [ ] 说明加载方式、依赖（仅标准库）、模型与随机设置（写入 runtime）
- [ ] 关联冻结输入（材料 SHA/路径）、输出与保真核对
- [ ] 定义 complete/partial/insufficient_evidence/input_error/failed 状态

## F. 降级策略（缺数据/缺软件：缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| PDF/.doc 解析缺失或失败 | 用可用工具；失败标 `[无法解析]`，写入 uncertainties/degradations，不凭文件名补内容 |
| 材料间数值/口径冲突 | 并列各方+来源，标 needs_review；取舍须显式声明依据 |
| 缺图注/材料超长/格式不认识 | 按可用部分产出 partial，在 degradations/limitations 说明 |
| 引文取不到全文 | 仅用给定元数据，缺失写 `unknown`，禁止补 DOI |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 errors |
| 空输入/坏 JSON/坏编码 | 不崩溃，写合法结果（insufficient_evidence/input_error） `[脚本 selftest]` |

## G. 收口前最后三查 `[脚本 check/merge]`

1. result.json 能被 `json.load` 正常读取；
2. `targets_delivered >= targets_total` 且每段 replacement 非空（或 unchanged 有理由）；
3. 全部 needs_review 项都能在 uncertainties/pending_human 找到说明。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help   # 退出码 0
python3 -B scripts/selftest.py      # 退出码 0（空输入/坏 JSON/docx/合成结果全过）
```
