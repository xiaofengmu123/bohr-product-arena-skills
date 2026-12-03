# 自检清单（交付前逐条勾选）

本清单对应评分维度，运行 `python3 -B scripts/verify.py --selftest` 会自动验证其中带 [自动] 标记的项；其余为 Agent 交付前的人工勾选。

## 调用与易用
- [ ] [自动] `python3 -B scripts/bootstrap.py --help` 退出码 0
- [ ] [自动] `python3 -B scripts/layout.py --help` 退出码 0
- [ ] [自动] `python3 -B scripts/verify.py --help` 退出码 0
- [ ] [自动] `python3 -B scripts/verify.py --selftest` 退出码 0（空输入/坏 JSON/缺输入/确定性/契约校验五类全过）

## 输出契约
- [ ] [自动] `result.json` 存在且为合法 JSON
- [ ] [自动] 含 `case_id`、`status`、全部 output_contract 字段、`sources`、`uncertainty`、`change_log`、`pending_human`
- [ ] `status` 是 `ok/partial/insufficient_evidence/input_error` 之一且诚实
- [ ] 契约字段原样键名，未报告字段为 `null`/`[]` 并已写入 `not_reported`

## 提得全 / 排得对 / 拆得清 / 核得回
- [ ] 正文逐字提取：不漏行、不丢段，页眉页脚与脚注已分离，未混入正文
- [ ] 多栏按阅读顺序输出：跨栏块（标题/摘要/宽图表）按 top 排序，单栏列左→右、列内上→下
- [ ] 章节层级、表格行列与单元格归属、公式上下标与希腊字母保留原样
- [ ] 每段文字、每张表/图/公式可指回 `p页.col列.b块号`
- [ ] 读不出的部分如实标注 `extraction_failed` / `scanned` / `image_table` 等 limitations

## 可核验性 / 诚实性 / 异常处理
- [ ] 每个关键数值/结论都有 locator + 逐字 quote
- [ ] 冲突来源全部记录并标 `source_conflict`，未静默择一
- [ ] 未报告内容不编造；缺软件/缺数据写 limitations，不伪造运行记录
- [ ] [自动] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果

## 确定性
- [ ] [自动] 同一输入两次运行 `result.json` 字节一致
- [ ] [自动] `result.json` 内无墙钟时间（时间只写 `/app/work/run.log`）
- [ ] 所有排序键固定，无随机种子、无 `set` 顺序依赖

## 运行稳定性（交付前手工复核）
- [ ] 不同页数、不同语言、不同版式的 PDF 均产出可用结果或诚实降级
- [ ] 脚本只依赖标准库，路径用相对路径
- [ ] `verify` 退出码非 0 时已修复后重跑通过
