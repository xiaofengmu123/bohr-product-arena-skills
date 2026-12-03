# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| S1 语境化判断 | 30 | B/D | 读取锚点+上下文；形式命中与编辑结论解耦；理由回指原文；不机械判错 |
| S2 边界保护 | 30 | C/E | 强制二元、不越出候选；保护定义/条件/否定/顺序/证据/结论边界；修改项说明保留内容 |
| S3 输入与复用 | 20 | A/F | 明确 docx 锚点与候选清单读取；可配置体裁/范围/语境；输出字段稳定完整 |
| S4 复现与记录 | 20 | A/G/H | 加载方式、依赖、状态定义；关联输入/运行/输出；空/坏/缺输入不崩溃 |
| R1 二元判断 | 50 | C | 每候选正确区分应修改/应保留，无空值/第三值 `[脚本 validate]` |
| R2 语境功能与依据 | 25 | B/D | 语境功能识别 + locator/quote 可回查 `[脚本 validate]` |
| R3 编辑边界与保护 | 15 | E | 修改项说明清理对象与不可丢失信息；保留项说明保护功能 |
| R4 结构化交付 | 10 | A/B | 六要素齐全，能回到原稿核对 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON `[脚本 validate]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 `result` / `evidence` / `status` / `uncertainties` 统一字段
- [ ] 含 output_contract 全部字段，未知键不删不改名，缺失给 `null`/`[]`
- [ ] `status` 与实际完成度一致，有缺项用 `partial`，不虚标 `complete`
- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/note）

## B. 结构化交付（全得起来）

- [ ] `result` 是逐候选数组，每项含 candidate_id / verdict / verdict_key / expression_features / context_function / evidence / handling_direction
- [ ] `evidence` 与 result 对齐，每条含 locator + 逐字 quote + basis_type
- [ ] 候选编号与输入一一对应，无缺项、无重复、无多余 `[脚本 validate]`

## C. 二元与覆盖（判得准）

- [ ] 每个 verdict 严格 ∈ {应修改, 应保留}，无第三值、无空值 `[脚本 validate]`
- [ ] 覆盖全部候选、无越界（未把未命中句列为处理对象） `[脚本 validate]`
- [ ] 判断基于语境功能而非命中词；形式命中不自动等于应修改

## D. 依据可回溯（引得对）

- [ ] 每条依据 quote 是原稿逐字文本，locator 可回到段落/句 `[脚本 validate]`
- [ ] quote 无凭常识补写、无改写；取不到就标 `[无法解析]`/`[待确认]`
- [ ] 语境功能与依据互相支撑，理由回指原文，不复述规则定义冒充证据

## E. 边界保护（守得住）

- [ ] 未输出改写稿；处理方向只描述动作，不给出改写文本
- [ ] `应修改`项说明只清理对象 + “不得删除/削弱”的信息
- [ ] `应保留`项说明保护的功能（定义/顺序/条件/否定/证据/结论边界）
- [ ] 红区候选（定义、方法顺序、条件、否定、边界、因果限定、测量互证、伦理）已特别核对

## F. 输入与复用（喂得进）

- [ ] docx 用标准库解析，高亮锚点来自 `<w:highlight>`，不凭文件名补造 `[脚本 extract]`
- [ ] 候选清单与锚点数量不一致时按顺序配对并标 `[待核]`
- [ ] 体裁/作者范围/锁定要求已读入并遵守；缺失时如实记录

## G. 复现与记录（查得动）

- [ ] 脚本只用标准库、相对路径调用；`scripts/main.py --help` 退出码 0
- [ ] 空目录、坏 JSON、缺输入三种情况写合法 result.json、不抛异常 `[脚本 selfcheck]`
- [ ] 状态定义明确：complete/partial/insufficient_evidence/input_error/failed
- [ ] 缺证据/冲突/权限/适用边界写入 uncertainties/pending_human，无编造

## H. 提交前自检

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（最小夹具全流程）
```

## I. 降级规则（缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| docx 解析失败 | 标 `[无法解析]`，只用给定元数据，不凭文件名补候选/依据 |
| .doc 旧格式 | 提示先转 .docx，标 `[无法解析]` |
| 候选清单与锚点数不一致 | 按文档顺序配对并写 `[待核]`，不虚构编号 |
| quote 取不到原文字串 | 写 `[待确认]`，计入 uncertainty，禁止凭常识补写 |
| 体裁/范围/锁定要求缺失 | 按通用六要素产出 partial，写 limitations |
| 输入空/坏 JSON/坏编码 | 脚本不崩溃，写 `insufficient_evidence`/`input_error` |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 errors |
