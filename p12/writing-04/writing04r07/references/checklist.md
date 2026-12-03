# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。脚本自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 二元判断正确性 | 50 | B/C | 严格二选一、无第三值、覆盖率 100%、标签正确不自动等于理由正确 |
| R2 语境功能与依据 | 25 | B/D | 语境功能识别 + 可回查原文依据（locator + 逐字 quote） |
| R3 编辑边界与保护 | 15 | E | 应修改只清对象、不丢信息；应保留写清必须保护的功能 |
| R4 结构化交付 | 10 | A/F | 六字段齐全且能回原稿核对 |
| S1 语境化判断 | 30 | B/C/D | 读锚点与上下文；规则命中与编辑结论分开；不机械判形式 |
| S2 边界保护 | 30 | E | 强制二元、不越出候选范围；保护定义/条件/否定/顺序/证据边界 |
| S3 输入与复用 | 20 | A/F | 明确 Word 锚点与候选清单读取；可配置体裁/作者范围/语境 |
| S4 复现与记录 | 20 | G/H | 加载方式、依赖、模型/随机设置；冻结输入与输出关联；状态定义 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 check]`
- [ ] 含 `case_id`，与候选前缀 / `case.json` 一致 `[脚本 init]`
- [ ] 含 `output_contract` 全部字段，未知键不改名、缺值给 `null`/`[]` `[脚本 init]`
- [ ] 含 `status/sources/uncertainty/uncertainties/pending_human/change_log/errors/degradations/runtime`
- [ ] `status` 与实际完成度一致；有缺口用 `partial`，不虚标 `complete` `[脚本 merge]`
- [ ] `change_log` 从骨架到成稿逐次留痕（ts/step/note）

## B. 二元判断（判得对）

- [ ] 每个候选编号在 result[] 有且仅有一条，无重复、无越界、无缺项 `[脚本 evidence]`
- [ ] 每个 `verdict` 严格为 `应修改` / `应保留` 二选一 `[脚本 evidence]`
- [ ] 判断基于语境功能，不是命中脚本特征即判改
- [ ] 候选之外的全文评语不计入 result；未命中句子未列为处理对象

## C. 依据对应（引得准）

- [ ] 每条判断有 `evidence.locator + evidence.quote`，quote 来自原文字串 `[脚本 evidence]`
- [ ] 依据回指候选所在句 / 相邻段 / 指定锚点，无装饰性依据、无错配
- [ ] 取不到原文写 `[无法解析]`；缺失字段写 `unknown`，不杜撰 DOI/数值
- [ ] 无悬空候选、无悬空依据映射 `[脚本 evidence]`

## D. 语境功能（判得细）

- [ ] 形式触发与语境功能分离：比较句/程度词/编号/强调语只作候选，不作结论
- [ ] 语境功能覆盖：定义 / 条件 / 方法顺序 / 因果限定 / 否定范围 / 证据与结论边界 / 纯连接
- [ ] 摘要-结果、正文-图注、方法-步骤间无未说明冲突；冲突标 `[冲突待确认]`

## E. 边界保护（护得住）

- [ ] 保护清单逐项落实：正式定义、方法步骤顺序、纳入排除条件、否定范围、因果限定、
      证据与结论边界、临床适用范围未被误判为应修改
- [ ] 应修改项的处理方向写清“只清理对象 + 不可丢失信息”，未误伤关键功能
- [ ] 应保留项的处理方向写清“必须保护的功能”
- [ ] 作者锁定 / 编辑范围之外的表达一律保留并在 handling_direction 注明
- [ ] 未改写原文、未扩大候选范围、未把未命中句子列为处理对象

## F. 结构化交付（交得全）

- [ ] 每条判断六字段齐全：candidate_id / observed_features / verdict /
      contextual_function / evidence / handling_direction `[脚本 evidence]`
- [ ] 候选编号可回原稿核对；ID 不符、重复、缺项时记录 `errors`，不默认正确、不直接记零
- [ ] 输出字段稳定完整，不覆盖题目规定的对照/映射/意见处理/核对表

## G. 收口前最后三查 `[脚本 check]`

1. result.json 能被 `json.load` 正常读取；
2. `sources` 与 `evidence.candidate_map` 每条都能在 material_index 或候选清单中找到；
3. `uncertainties` 覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` 标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、缺输入、超大文件四种情况均需验证：写合法 result.json、不抛异常、
状态诚实（`insufficient_evidence` / `input_error` / partial）。

## I. 降级规则

规则：**缺什么标什么，绝不编造判断或依据。** 无法产出部分写 `partial`，在
`uncertainties`/`degradations`/`change_log` 说明 limitations。

| 情况 | 处置 |
|-|-|
| docx 解析工具缺失/失败 | 用 zipfile/渲染/OCR；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 候选清单缺失 | 以 docx 高亮锚点兜底，按文档顺序编号，记 `pending_human` 待人工确认映射 |
| 依据取不到原文 | quote 标 `[无法解析]`，结论仍给二选一并说明不确定性 |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 作者锁定 / 编辑范围约束 | 锁定项一律 `应保留`，注明“受锁定约束” |
| 材料超长 | 按可用部分产出 `partial`，说明未处理部分及原因 |
| 输入为空 / 坏 JSON / 坏编码 | 脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`） |
| 超大文件 | 超过 2MB（文本）/20MB（docx）跳过并记 `degradations`，不崩溃 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录失败原因到 `errors` |
