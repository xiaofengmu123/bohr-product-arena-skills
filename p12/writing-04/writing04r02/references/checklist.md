# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。`[脚本]` 表示已有脚本自动校验项。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 清单对应节 | 关键抓手 |
|-|-|-|-|
| 结果质量 R（R1–R4） | 100 | A/B/C/D | 二元正确、语境功能+依据、边界保护、结构化交付 |
| 增量价值 V | 100 | B/C/E | 相对基础 Agent 的可复用增量、误伤下降、稳定复现 |
| Skill 质量 S（S1–S4） | 100 | 全部 | 语境化判断、边界保护、输入复用、复现记录 |

## A. 输出契约（可核验）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 evidence/check]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `case_id`/`id` 一致
- [ ] 含统一输出字段 `case_id / result / evidence / status / uncertainties`，未知键不删不改名
- [ ] 每项判定含 `candidate_id / verdict / expression_features / contextual_function / evidence / handling_direction`
- [ ] `status` ∈ {`success`, `partial`, `undeterminable`, `failed`} 且与实际完成度一致（对应 成功/部分完成/无法判断/失败）
- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/note）

## B. 事实一致与二元判定（写得实、判得准）

- [ ] 每项 `verdict` 严格为 `应修改` 或 `应保留`，无第三种取值 `[脚本 evidence]`
- [ ] 每项 `quote` 与材料原文逐字一致，可回查 `[脚本 evidence]`
- [ ] 候选全覆盖：输入每个候选恰好一项判定，无缺失、无越界候选 `[脚本 evidence]`
- [ ] 无凭领域常识补写材料中不存在的功能；拿不准标 `[待确认]` 并写入 `uncertainties`
- [ ] 形式命中与编辑结论分开：判定理由回答的是「该形式在此语境是否承担功能」，不是「命中了什么词」

## C. 边界保护（R3 / S2）

- [ ] 不改写原文：result 中无 `rewritten/rewrite/replacement/revised_text` 等改写字段 `[脚本 evidence]`
- [ ] 不扩大候选范围：未把未命中句子列为处理对象，无全文评语
- [ ] 保护白名单（定义/条件/否定/方法顺序/证据边界/结论边界/临床边界/测量互证/伦理边界）无一被判「删除/削弱」
- [ ] 每条 `应修改` 的 handling_direction 写明了「清理什么 + 保留什么」
- [ ] 每条 `应保留` 的 handling_direction 写明了「保护什么功能」

## D. 结构化交付（R4 / S1）

- [ ] 候选编号、判断、表达特征、语境功能、依据、处理方向六要素齐全
- [ ] 每条可回到原稿核对（locator + quote + context 三向对齐）
- [ ] 摘要式结论与逐项判定无冲突；冲突标 `[冲突待确认]`

## E. 增量价值与复现（V / S4）

- [ ] 相同输入多次运行：确定性步骤（init/evidence/check/merge）结果一致，无随机性、无网络依赖
- [ ] 复用路径清晰：`scripts/main.py init → fill → evidence → check → merge → selfcheck`
- [ ] 记录模型/随机设置/依赖（本 Skill 脚本仅标准库；判定由模型完成，需在 change_log 注明模型配置）
- [ ] 关联冻结输入、运行记录与输出：`material_index.json` 记录 docx SHA-256 与候选数

## F. 降级策略（缺数据/缺软件：缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| 无 docx | 仅用 case.json 候选清单文本；locator 记 `unknown`；计入 `degradations` 与 `uncertainties` |
| docx 无高亮锚点 | 按候选清单顺序回退对齐，标 `no_highlight_found`，不凭猜测标锚点 |
| 高亮文本与候选文本对不上 | 保留双方原文，标 `[冲突待确认]`，不硬选一方 |
| 坏 JSON / 坏编码 | 脚本不崩溃，写合法 result.json（status=failed），原因记入 `errors` |
| 空输入 | status=failed，不编造候选与结论 |
| 材料超长 | 逐段/逐候选分批处理，未处理部分写入 `uncertainties`，status=partial |
| 无法二选一 | 该项标 `[待确认]`，status=partial，写入 `pending_human`，绝不输出第三种判定 |

## G. 收口前三查 `[脚本 check/merge]`

1. result.json 可 `json.load`；
2. 每条 `candidate_id` 在 material_index 中存在，且 quote 可回查；
3. 全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]` 标记已覆盖进 `uncertainties`。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help    # 退出码 0
python3 -B scripts/main.py selfcheck # 退出码 0
```

空输入、坏 JSON、非法二元判定三种情况均验证：写合法 result.json、不抛异常、状态诚实。
