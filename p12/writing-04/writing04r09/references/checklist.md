# 自检清单与降级规则

## 0. 评分维度 → 清单映射

| 维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 二元判断正确性 | 50 | B/C | 形式命中与结论分离；保护边界 |
| R2 语境功能与依据 | 25 | B | quote + 相邻句可回查 |
| R3 编辑边界与保护 | 15 | D | 只清理对象 + 不可丢失信息 |
| R4 结构化交付 | 10 | A/E | 字段齐全、编号可回原稿 |
| S1 语境化判断 | 30 | B/C | 理由回指原文 |
| S2 边界保护 | 30 | D | 强二元、不越界 |
| S3 输入与复用 | 20 | A/E | Word 锚点 + 候选清单读取 |
| S4 复现与记录 | 20 | A/F | 加载方式、运行记录、状态 |

## A. 输出契约（可核验）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id` + `result` + `evidence` + `status` + `uncertainties`
- [ ] `result` 覆盖候选清单全部编号，无多余、无重复 `[脚本 check]`
- [ ] 每项 `verdict` ∈ {应修改, 应保留}，`evidence` 有 locator + quote `[脚本 check]`
- [ ] 含 `sources` / `uncertainty` / `pending_human` / `change_log`

## B. 事实与依据

- [ ] `triggered_features` 只描述命中形式，不冒充结论
- [ ] `contextual_function` 分类正确，能从 quote + context_quote 回查
- [ ] quote 是 Word 高亮逐字原文；取不到标 `[无法解析]`
- [ ] 理由绑定候选所在句 / 相邻段，不引用评分指令冒充证据

## C. 语境判断

- [ ] 空泛强调、无依据比较、无信息包装 → 应修改
- [ ] 定义 / 条件 / 否定 / 顺序 / 证据 / 边界 → 应保留
- [ ] 结论与证据强度匹配，不外推、不绝对化

## D. 边界保护

- [ ] 应修改项：写明只清理对象 + 不可丢失信息
- [ ] 应保留项：写明保护对象（定义 / 条件 / 顺序 / 边界）
- [ ] 无改写稿、无候选外评语、无锁定段被主张删除 `[脚本 check]`

## E. 结构化交付

- [ ] `candidate_id` 与输入编号逐字一致
- [ ] 每项字段齐全，可直接回到原稿核对

## F. 记录与降级

- [ ] `change_log` 记录 init → 判定 → check → merge 每步
- [ ] 异常写入 `errors`/`degradations`；冲突 / 缺失写入 `uncertainties`/`pending_human`
- [ ] `status` 诚实：有缺项为 partial，不虚标 complete

## 降级规则

| 情况 | 处置 |
|-|-|
| Word 无法解析 / 高亮识别失败 | 用候选清单 + 文本抽取；quote 标 `[无法解析]` |
| 高亮与清单不一致 | 并列两源，写入 `uncertainties` |
| 锁定段不明 | 标 `pending_human`，保守倾向保留 |
| 坏 JSON / 坏编码 / 空输入 | 脚本写合法 `insufficient_evidence`/`input_error`，不崩溃 |
| 判断依据不足 | 标 `pending_human`，不硬判 |
