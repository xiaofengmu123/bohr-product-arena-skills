# 保真改写自检清单与 schema（v1.0.0）

收口前逐条勾选；未通过时按右侧动作处置。脚本可自动化的项标注 `[脚本]`。

## A. result.json schema

顶层键 = 题目统一字段 + Skill 附加字段（未知键不删不改名，缺失值给 `null`/`[]`）：

| 键 | 必需 | 说明 |
|-|-|-|
| `case_id` | 是 | 固定案例编号 C01/C02/C03（优先 case.json，其次材料文件名推断） |
| `result` | 是 | 主结果：`{deliverable, targets[]}`，deliverable 指向 `/app/output/rewrite.md` |
| `evidence` | 是 | 来源/定位/依据/差异记录列表 |
| `status` | 是 | `complete \| partial \| insufficient_evidence \| input_error \| failed` |
| `uncertainties` | 是 | 未报告、冲突、权限与适用边界；同义别名 `uncertainty` 可保留相同内容 |
| `sources` | 附加 | 每条 claim/ref 的来源：locator + 逐字 quote |
| `pending_human` | 附加 | 需人工确认/复核项 |
| `change_log` | 附加 | 每次改动 `{ts, step, note}` |
| `errors` / `degradations` / `runtime` | 附加 | 异常、降级与耗时记录 |

每个 `result.targets[]` 单元：

```json
{
  "target_id": "E01",
  "locator": {"file": "C01_固定案例.docx", "paragraph": 12},
  "original_text": "原稿逐字片段",
  "diagnosis": ["AI 式问题…"],
  "replacement_text": "可直接粘贴替换的成稿",
  "locked_segments": ["必须逐字保留的锁定文本"],
  "fidelity_check": [
    {"guard": "研究状态与对象", "original": "拟验证", "preserved": true, "evidence": "…"}
  ],
  "status": "complete | partial | pending",
  "notes": ""
}
```

`fidelity_check` 必须覆盖八大守卫（对应 R1/R2）：研究状态与对象、数据及比较基准、术语与定义、方法步骤与方向、引文与归属、共同前提与否定范围、观测/解释/方案/示例区分、结论强度与适用边界。

## B. 评分维度 → 清单映射

| 评分维度 | 分值 | 关键抓手 |
|-|-|-|
| R1 事实与技术含义保真 | 30 | 研究状态与对象、数据及比较基准、术语与定义、方法步骤与方向各 7.5 |
| R2 证据与论断保真 | 25 | 引文与归属、共同前提与否定范围、观测/解释/方案/示例区分、结论强度与适用边界各 6.25 |
| R3 去 AI 味儿与场景适配 | 35 | 清理套话/重复/机械结构/拔高 20；具体顺畅语气适配 10；遵守指定段落与锁定范围 5 |
| R4 交付与可核对性 | 10 | 八段替换稿完整可直接粘贴 5；保真核对表对应原稿与改稿、状态准确 5 |
| S1 诊断与保真改写 | 30 | 按圈定目标定位问题；区分重复与必要复现；拆句/重排/压缩并保持段落功能 |
| S2 证据与边界保护 | 30 | 核对事实/术语/引文与归属；不增强因果或外推；标出缺证据风险而不编造 |
| S3 输入与复用 | 20 | 明确 Word 目标段、只读上下文与核对字段的读取；支持体裁/语言/锁定范围/作者要求配置 |
| S4 复现与记录 | 20 | 说明加载、依赖与随机设置；关联冻结输入、输出与核对；定义完成/部分完成/异常状态 |

## C. 逐条自检（提交/交付前勾选）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 case_id 与统一字段，output_contract 未知键原样回填，缺值给 null/[] `[脚本 init]`
- [ ] status 与实际完成度一致；有缺项用 partial，不虚标 complete `[脚本 merge]`
- [ ] `result.targets[]` 覆盖材料索引中的全部 E01–E0X，无多余目标 `[脚本 check]`
- [ ] 每个目标段有逐字 `original_text` + `replacement_text` + `fidelity_check` `[脚本 fidelity]`
- [ ] 每个数值/单位/引文落点逐字保留，锁定段未改动 `[脚本 fidelity]`
- [ ] 未编号段落未出现改写内容（仅圈定段可改，S2/S3）
- [ ] 八大守卫逐段齐备；方案/示例/解释未被写成已完成研究（R1/R2/S2）
- [ ] 套话、趋势重报、机械结构、拔高已清理，表达具体顺畅（R3/S1）
- [ ] 改写稿与核对表、原文与改稿无未说明冲突；冲突标 `[冲突待确认]`（R4）
- [ ] change_log 从骨架到成稿每次改动留痕 `[脚本 init/merge]`
- [ ] `python3 -B scripts/main.py --help` 与 `python3 -B scripts/selftest.py` 退出码 0（S4）

## D. 降级与诚实状态表

规则：**缺什么标什么，绝不编造。**

| 情况 | 处置 | 状态 |
|-|-|-|
| 空输入目录 / 无材料 | 写合法 result.json，列出缺口 | `insufficient_evidence` |
| 坏 JSON / 坏编码 | 捕获并记录到 errors，不崩溃 | `input_error` |
| docx 解析失败 | 标 `[无法解析]`，不凭文件名/标签补内容 | `partial` |
| 高亮/编号缺失 | 按题面 E01–E0X 与逐案说明定位；仍缺写 uncertainties | `partial` |
| 材料冲突 | 并列各方 + 来源，标 `[冲突待确认]`；取舍需声明依据 | `partial` |
| 引文取不到全文 | 仅用给定元数据，缺失写 unknown，不杜撰 DOI/作者/年份 | `partial` |
| 锁定段无法确认 | 保守不改，标 pending_human | `partial` |
| 脚本失败 | 保留骨架，手工补字段，原因写 errors | `partial`/`failed` |
| 全部目标齐全且无悬空/无待核 | 升 complete | `complete` |

## E. 自动校验命令

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/selftest.py           # 退出码 0（全流程 + 三种降级）
```

空目录、坏 JSON、缺输入三种情况均验证：写合法 result.json、不抛异常、状态诚实。
