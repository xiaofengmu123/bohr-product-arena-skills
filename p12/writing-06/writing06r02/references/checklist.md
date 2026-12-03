# 自检清单与降级规则（Checklist & Degradation）

## 0. 评分维度 → 清单映射

| 评分维度 | 满分 | 清单节 | 关键抓手 |
|-|-|-|-|
| R1 多余防御性表达处理 | 40 | B | T1/T2/T3 全覆盖，最小必要修改 |
| R2 必要信息与科学边界 | 30 | C | 保护清单 6 项零误删 |
| R3 事实与证据力度 | 20 | D | locator + 逐字 quote + 材料依据 |
| R4 改稿可用性与交付 | 10 | E | 完整修订稿 + 改动说明，可编辑 |
| S 任务流程 | 30 | F | 分步流程 + 时间预算 + 早落盘 |
| S 边界保护 | 30 | C | 阴性结果/非随机设计/真实限制/忠实翻译/授权外文本不自动算冗余 |
| S 输入复用 | 20 | G | 三案通用，无硬编码案例答案 |
| S 复现记录 | 20 | H | change_log + evidence + 可重复运行 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且为合法 JSON
- [ ] 含 `case_id`，与 case.json 的 `id`/`case_id` 一致
- [ ] 含 output_contract 全部字段（原样回填键，缺值 null/[]，未知键不删不改名）
- [ ] 含 `status`/`sources`/`uncertainties`/`pending_human`/`change_log`
- [ ] `status` 诚实；`change_log` 从骨架到成稿留痕

## B. 冗余防御处理（R1）

- [ ] T1 无据疑虑已删或替换为具体材料限制
- [ ] T2 先设强主张再否认已合并为实际范围陈述
- [ ] T3 空泛退让已删或写实为一次性限制
- [ ] 不以删除字数/否定词数为目标；准确稿可保持原样

## C. 必要信息与边界保护（R2 / S 边界）

- [ ] 保护清单 6 项逐一核对，无一条被误删
- [ ] 阴性结果、非随机设计、真实限制、数据/样本量/单位/显著性完整
- [ ] 忠实翻译不改含义；授权范围外文本未触碰

## D. 事实与证据力度（R3）

- [ ] 每处改动有 change_id + locator + original_quote + revised + basis
- [ ] basis_quote 是材料逐字原文，无杜撰
- [ ] 摘要与正文、改动说明与原文一致；冲突并列来源

## E. 改稿可用性与交付（R4）

- [ ] `result.text` 是完整修订稿（非提纲/建议/素材堆叠）
- [ ] `manuscript.md` 可编辑，保留原稿章节层级
- [ ] 主要改动说明逐条可复核（改了什么、为什么改、依据）

## F. 任务流程（S 流程）

- [ ] 前 3 分钟落盘 partial 骨架 + 材料索引
- [ ] 之后只做增量改进；900s/64 请求分阶段预算
- [ ] 收口跑 evidence/check/merge/selftest

## G. 输入复用（S 复用）

- [ ] 不硬编码 C01–C03 答案；不依赖个人凭据/未交资源
- [ ] 换材料/换学科/换完整度仍可用；空输入/坏 JSON 不崩溃

## H. 复现记录（S 复现）

- [ ] change_log 记录每次改动 ts/step/note
- [ ] evidence/check 报告可回查；同一输入两次运行结构一致（确定性）

## I. 降级规则

规则：**缺什么标什么，绝不编造。** 无法产出部分写 `partial`，在 `uncertainties`/`change_log` 说明 limitations。

| 情况 | 处置 |
|-|-|
| PDF/图片解析失败 | 用可用工具（pdftotext/渲染/OCR），失败标 `[无法解析]`，不凭文件名补内容 |
| 材料缺原稿 | `insufficient_evidence` |
| 材料缺编辑要求 | 仅做保守清理，标 limitations |
| 材料间数值/口径冲突 | 并列各方+来源，标 `[冲突待确认]` |
| 材料超长/格式不认识 | 按可用部分产出 `partial`，说明未处理部分 |
| 脚本运行失败 | 保留骨架，手工补字段，失败原因记 `errors` |
| 空输入/坏 JSON/坏编码 | 不崩溃，写 `insufficient_evidence`/`input_error` |

## J. 提交前自检

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（最小夹具全流程）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
