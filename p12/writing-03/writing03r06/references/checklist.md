# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。`[脚本]` 项由 `scripts/main.py check` /
`scripts/selftest.py` 自动校验。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 清单节 | 关键抓手 |
|-|-|-|-|
| S1 诊断与保真改写 | 30 | B / D | 按圈定目标定位问题；拆句重排压缩；保留段落功能 |
| S2 证据与边界保护 | 30 | C / E / F | 原子单元 8 类保真；不升级因果/外推；缺证据如实标 |
| S3 输入与复用 | 20 | A / G | 读取 Word 目标段、高亮、只读上下文；体裁/语言/范围可配 |
| S4 复现与记录 | 20 | H / I | 加载、依赖、状态定义、冻结输入-输出-核对表关联 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `case_id`/`id` 一致 `[脚本 init]`
- [ ] 含题目 `output_contract` 全部字段：`case_id`/`result`/`evidence`/`status`/`uncertainties`，未知键不删不改名
- [ ] 含附加字段 `sources`/`uncertainty`/`pending_human`/`change_log`/`errors`/`degradations`/`runtime`
- [ ] `status` 诚实：有缺项用 `partial`，不得虚标 `complete`
- [ ] `change_log` 从骨架到成稿逐次留痕（ts/step/note）

## B. 范围与段落（只改圈定段）

- [ ] 仅处理编号段 E01—E08（或 case.json 声明的编号），未编号段落一字未动
- [ ] 黄色高亮表达已定位；改写只落在高亮句及其所在段内，衔接调整不越段
- [ ] C01 的 E01 按题目保留例外执行：原样保留并说明理由，或等义轻改
- [ ] 每段 `rewrite` 是可直接粘贴的完整正文，不含编号标签

## C. 事实保真（R1，写得实）

- [ ] 每段抽取 `atomic_units`：研究状态/数据基准/术语/方法方向至少覆盖 R1 四类
- [ ] 每个数值/单位/样本量/显著性/术语/方向挂 `[S:unit_id]` 或记入 atomic_units，无裸数字漂移
- [ ] 每条 atomic_unit 有 `locator` + **逐字 quote**，quote 来自材料原文 `[脚本 check]`
- [ ] 不凭领域常识补写材料中不存在的事实；补写处标 `[待确认]`

## D. 表达改善（R3，改得好）

- [ ] 按诊断清理套话、重复、机械结构、拔高，而非仅换近义词
- [ ] 抽象表态落到具体命题；成稿具体、顺畅、语气适配（zh/en 一致）
- [ ] 删套话未丢失独有事实、必要限定或引文落点

## E. 证据与论断保真（R2，引得对）

- [ ] `citation` 落点、作者归属不变；引文不搬家
- [ ] 共同前提、条件、否定范围保留；观测/解释/方案/示例区分清楚
- [ ] 结论强度与适用边界不升级：不把描述写成因果、不把有限发现扩大为普遍结论
- [ ] 每条 `[C:key]` 在文末定义且支撑所在句，无悬空、无装饰性引用 `[脚本 check]`

## F. 核对表（R4，对得上）

- [ ] 八段替换稿完整、可直接粘贴
- [ ] 保真核对表逐行对应原文与改稿：`original_quote`+`locator` → `new_quote` → `status`
- [ ] 待复核项 `needs_review` 状态准确，并同步写入 `uncertainties`/`pending_human`

## G. 输入与复用（S3）

- [ ] 正确读取 Word 目标段、黄色高亮与只读上下文；docx 用标准库 zipfile+xml 解析，不凭文件名补内容
- [ ] 支持体裁（论文/可行性报告/研讨课论文）、语言（zh/en）、锁定范围与作者要求配置
- [ ] `/input/case.json` + `/input/task.md` 实际读取；材料可能位于 `/input/`、`/input/materials/` 或内嵌 base64

## H. 复现与记录（S4）

- [ ] SKILL.md 写清加载方式、依赖（纯标准库）、模型与随机设置、运行预算
- [ ] 冻结输入（case.json/SHA）、输出（result.json/rewrites.md/fidelity_checklist.md）、核对表三方关联
- [ ] 定义 complete / partial / insufficient_evidence / input_error / failed 状态
- [ ] `change_log`、`errors`、`degradations` 完整，两次运行同输入结果一致（确定性）

## I. 收口前三查 `[脚本]`

1. `python3 scripts/main.py check --work /app/work --result /app/output/result.json` 无 issue；
2. `python3 scripts/main.py merge …` 后 `result.json` 能被 `json.load` 正常读取；
3. `uncertainties` 覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/`needs_review` 标记。

## J. 降级策略（缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| docx 解析失败 / 缺失 | 用 txt/md/内嵌文本替代；失败标 `[无法解析]`，不凭文件名补内容 |
| 编号段缺失 | `check` 报缺失目标段；按可用段出 `partial`，写入 `uncertainties` |
| 无黄色高亮可读 | 以编号段原文为准，`flagged_spans` 置空并在 `scope_note` 说明 |
| 材料冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 缺全文/缺 quote | 仅用给定原文；缺失字段写 `[待确认]`/`unknown`，禁止杜撰 |
| 材料超长（>4MB） | 跳过并记录 `degradations`，按可用部分出 `partial` |
| 脚本失败 | 保留已落盘骨架，手工补字段，如实记录失败原因到 `errors` |
| 输入为空/坏 JSON/坏编码 | 不崩溃，写 `insufficient_evidence`/`input_error` 合法结果 |

## K. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help      # 退出码 0
python3 -B scripts/selftest.py         # 退出码 0（空目录/坏 JSON/docx 夹具三场景）
```

三场景均验证：写合法 `result.json`、不抛异常、状态诚实。
