# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 清单对应节 | 关键抓手 |
|-|-|-|-|
| R1 事实与技术含义保真 | 30 | A/B | 状态/对象、数据/比较基准、术语、方法方向逐条可回溯 |
| R2 证据与论断保真 | 25 | B/C | 引文归属、前提/否定范围、观测/解释/方案/示例区分、结论强度 |
| R3 去 AI 味儿与场景适配 | 35 | C | 清套话/重复/机械结构/拔高；具体顺畅、术语语气适配；严守锁定范围 |
| R4 交付与可核对性 | 10 | A/D | 八段替换稿可直接粘贴；核对表对应原稿/改稿且状态准确 |
| V 增量价值 | 100 | B/C/E | 同输入下对基线 A 组的分项提升；不改出新的保真错误；交付稳定 |
| S1 诊断与保真改写 | 30 | B/C | 按已圈定目标定位问题，区分重复与必要复现，保持段落功能 |
| S2 证据与边界保护 | 30 | B | 核对事实/状态/术语/引文；不增强因果或外推；缺证据标风险不编造 |
| S3 输入与复用 | 20 | A/E | 明确 Word 目标段/只读上下文/核对字段读取方式；支持体裁、语言、范围配置 |
| S4 复现与记录 | 20 | A/G | 说明加载、依赖、模型与随机设置；关联输入输出与核对表；定义完成/部分/异常状态 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且合法 JSON（`json.load` 可读）`[脚本 check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含题目 output_contract 全部字段；未知键不删不改名，缺失值给 `null`/`[]` `[脚本 init]`
- [ ] 含 `status`/`sources`/`uncertainties`/`uncertainty`/`pending_human`/`change_log`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不得虚标 `complete` `[脚本 check]`
- [ ] `change_log` 从骨架到成稿的每次改动留痕（ts/step/note）`[脚本 merge]`

## B. 事实与证据保真（写得实、引得对）

- [ ] 每段是可直接替换原稿的成稿，不是提纲/写作建议/素材堆叠（R4、S1）
- [ ] **每个数值/单位/样本量/术语/引文/结论边界都在 `evidence` 有 locator + 逐字 quote**，
      无裸数字 `[脚本 evidence]`
- [ ] `original` 与材料逐字一致；`quote` 是 `original` 子串 `[脚本 evidence]`
- [ ] 每条引文仍落在原主张上，不移动、不张冠李戴；缺失字段写 `unknown`，不杜撰 DOI
- [ ] 计划/构造示例/解释未写成已完成研究；描述性关系未写成因果；有限发现未扩大为普遍结论
- [ ] 摘要与结果、正文与证据、方法与步骤无未说明冲突；冲突标 `[冲突待确认]`
- [ ] 八保护点核对表覆盖完整，`flagged` 项已写入 `uncertainties` `[脚本 check 覆盖率]`

## C. 去 AI 味儿与场景适配（改得好）

- [ ] 针对每个目标段定位问题类型：套话、重复、机械结构、拔高、抽象表态，并写入 `rationale`
- [ ] 区分“重复”与“必要复现”：方法、验收条件等必要复现不删（S1）
- [ ] 通过拆句、重排、压缩改善表达，不靠换近义词冒充改写（S1、R3）
- [ ] 成稿具体、顺畅，术语与语气适配体裁（中文学术稿用中文，C03 英文授课类用英文）（R3）
- [ ] 严格只改圈定段；编号（E0X）与高亮定位保留，未编号段落与上下文保持不动（R3、S3）
- [ ] 删套话时未丢失独有事实、必要限定或引文落点（不计入 R3 改善）

## D. 交付与可核对性（拿得走、对得上）

- [ ] `E01—E08/E09` 全部有替换稿，无缺段、无空段 `[脚本 check]`
- [ ] 每段替换稿可直接粘贴替换原稿，不改动编号与上下文（R4）
- [ ] 保真核对表逐项对应原稿与改稿，含待复核项与 `status`（preserved/adjusted/flagged）（R4）
- [ ] `evidence.diff_note` 说明改了什么、为何等价、保留了什么（R4）

## E. 输入与复用（喂得进、复用得动）

- [ ] 明确 Word 目标段、只读上下文、核对字段的读取方式：`.docx` 用脚本索引，
      复杂版式用 `pdftotext`/渲染/OCR 补充（S3）
- [ ] 支持体裁、语言、锁定范围与作者要求的配置：以 `case.json` 的约束为准（S3）
- [ ] 脚本路径用相对路径 `scripts/main.py`，缺省 `--input /input --output /app/output
      --work /app/work`；仅 Python 标准库（S3、S4）

## F. 降级策略（缺数据/缺软件）

规则：**缺什么标什么，绝不编造。** 无法产出部分写 `partial`，在
`uncertainties`/`change_log`/`errors` 说明 limitations。

| 情况 | 处置 |
|-|-|
| `.docx` 解析失败 | 用 `pdftotext`/渲染/OCR；仍失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 黄色高亮缺失/丢失 | 目标段按编号定位；高亮缺失写入 `uncertainties`，正文描述标 `[待确认]` |
| 未编号段落被误圈 | 只读上下文仅供理解，不写入 replacement；超出范围即 `partial` |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 引文取不到全文 | 仅用给定元数据引用；缺失字段写 `unknown`，禁止补 DOI |
| 材料超长/格式不认识 | 按可用部分产出 `partial`，说明未处理部分及原因 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因写入 `errors` |
| 空输入/坏 JSON/坏编码 | 写合法 `insufficient_evidence`/`input_error`，不崩溃 `[脚本 selftest]` |

## G. 收口前最后三查

1. `python3 scripts/main.py evidence …` 报告 `ok: true`，无悬空/缺 quote；
2. `python3 scripts/main.py check …` 报告 `ok: true`，E01—E08/E09 齐全且 status 诚实；
3. `python3 scripts/main.py merge …` 后 `result.json` 可 `json.load`，`uncertainties` 覆盖
   全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/`flagged` 标记。

## H. 提交前自检

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/main.py selfcheck     # 退出码 0（最小夹具全流程）
python3 -B scripts/selftest.py           # 退出码 0（空目录/坏 JSON/缺输入/确定性）
```

空目录、坏 JSON、缺输入三种情况均须验证：写合法 result.json、不抛异常、状态诚实、
索引层字节级确定性（同一输入两次运行 `target_index.json` 一致）。

## I. 逐段处理模板（Step 1→2 直接套用）

对每个目标段按固定顺序填写，保证八保护点与证据映射不遗漏：

1. **定位问题**：读 `original` + `highlighted`，写出该段属哪类 AI 式问题
   （套话/重复/机械结构/拔高/抽象表态），一句即可，写入 `rationale` 首句。
2. **抽取保护点**：从 `original` 中逐字摘出事实、数据/比较基准、术语、方法、引文、
   前提/否定范围、观测/解释/方案/示例、结论强度与边界，各取 `quote` 写入 `evidence`。
3. **写替换稿**：只改圈定段，编号与高亮保留；通过拆句、重排、压缩消除问题；不删独有
   事实、必要限定或引文落点；缺项标 `[缺失]` 或 `[待确认]`，不硬填。
4. **写核对表**：对八保护点逐项给 `aspect/status/check/evidence`；`status=flagged` 的
   项同步写入 `uncertainties`；不适用项标 `n/a` 并说明理由。
5. **查红线**：对照 `references/conventions.md` 第 9 节六条重大错误，命中即回退为
   保守等价版本并记 `change_log`。

完成后运行 `evidence` → `check` → `merge` 三连收口；`merge` 仅在无硬性问题且八段齐全时
把 `status` 提升为 `complete`。
