# 评分维度对齐表

本版设计取舍：**每个评分维度与子评分点都落到「流程步 → 输出字段 → 自检项 → 脚本门禁」四层**，使评审可从提交物直接核对应得分项，而非依赖文字自述。评分维度与分值取自题面公开部分。

## 维度一：实际效果（40 分）

| 子评分点(分) | 流程步 | 输出字段 | 自检项 | 脚本 |
|---|---|---|---|---|
| 任务完成度 15 | 步 2 抽取 | `assertions[]`（原子断言） | 断言为单主体/关系/客体，复合句已拆 | validate.py 原子性启发式 |
| 结果正确性 15 | 步 2 绑定 | `evidence.quote/locator` | quote 逐字、locator 真实、关系方向准确 | validate.py 逐字比对 |
| 结果完整性 5 | 步 2 来源 | `subject/predicate/object/scope/relation_type/confidence/source` | 字段齐全 | validate.py 缺字段检测 |
| 结果可核验性 5 | 步 1+3 | `evidence.locator` + `sources[]` | 按记录回到原文逐条复核 | validate.py `locator_verified_rate` |

关键产出物：`result.json` 的 `assertions` 不塞整段摘要；每条断言独立可判真伪。

## 维度二：使用增益（25 分）

| 子评分点(分) | 流程步 | 输出字段 | 自检项 | 脚本 |
|---|---|---|---|---|
| 质量增益 15 | 步 2+3 | 受控词表+粒度判据+去重规则 | 断言数/证据定位数明显增加 | validate.py `atomicity_pass_rate` 等 |
| 效率增益 5 | 步 0–1 | 证据语料 `evidence_corpus.jsonl` | 人工无需重复回原文定位 | main.py `index` 一次切好 locator |
| 增益可验证性 5 | 步 3 | `quality_metrics`（n_assertions、evidence_binding_rate、verbatim_quote_rate、source_linked_rate…） | 指标可复现、两次一致 | validate.py 写回 metrics |

设计取舍：**不靠文字宣称增益，而把增益量化为 `quality_metrics` 写入 result.json**，评审可直接核对。

## 维度三：创新增益（15 分）

| 子评分点(分) | 流程步 | 输出字段 | 自检项 | 脚本 |
|---|---|---|---|---|
| 新增能力 5 | 步 3 | `validation`（冲突/重复检测） | 同主体相反极性自动上报 `source_conflict` | validate.py 跨断言检测 |
| 方法改进 5 | 步 2 | `relation_type` 受控词表、`scope` 限定、`evidence_type` 三档 | 粒度/最小充分性判据可复现 | field-dictionary.md §3–§5 |
| 创新证据 5 | 步 3 | `quality_metrics` + `validation_report.json` | 边界与价值有据可查 | selftest.py 复现全部判定 |

设计取舍：以**可复现的判定依据**替代「自由文本质量描述」；同主体相反极性不静默择一，而是双留+标冲突。

## 维度四：可靠体验（10 分）

| 子评分点(分) | 流程步 | 输出字段 | 自检项 | 脚本 |
|---|---|---|---|---|
| 调用与易用性 3 | 步 0 | `--help` 退出码 0 | 三脚本可独立运行 | selftest.py 正常链路 |
| 运行稳定性 4 | 步 0–4 | 骨架先落盘、增量改进 | 900s/64 请求预算、确定性 | selftest.py 确定性场景 |
| 异常处理 3 | 步 0–4 | `errors/degradations/pending_human` | 空输入/坏JSON/无文本层/冲突/缺字段各降级 | selftest.py 五类异常场景 |

设计取舍：**T+180s 内必须先落盘 partial 骨架**，任何中途异常都不留下不完整产物。

## 维度五：生态贡献（10 分）

| 子评分点(分) | 流程步 | 输出字段 | 自检项 | 脚本 |
|---|---|---|---|---|
| 文档完整性 3 | 全部 | SKILL.md 用途/适用/调用/输入输出/异常 | SKILL.md 六节齐全 | — |
| 资源可复用性 4 | 全部 | field-dictionary.md 词表+规则、scoring-map.md 映射 | 他人可直接复用字段定义与判定依据 | scripts 仅标准库 |
| 分享推广价值 3 | 全部 | 最小示意标注「示例」 | 示意不冒充正式结果 | — |

## 总分构成速查

实际效果 40 + 使用增益 25 + 创新增益 15 + 可靠体验 10 + 生态贡献 10 = 100（GitHub 公开链接另计 5）。

> 本表依据题面公开评分维度编写，不含任何自造分数或运行结果；正式评分以平台固定案例与白板对照为准。
