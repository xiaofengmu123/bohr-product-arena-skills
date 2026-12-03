# 自检清单、评分维度对齐与降级规则

收口前逐条勾选；未通过按右侧动作处置。带 `[脚本]` 的项由 `scripts/main.py` 自动校验。

## 0. 评分维度 → 流程与自检映射（本题变体：逐条对齐）

| 评分维度 | 满分 | 对应流程步 | 对应自检项 | 关键抓手 |
|-|-|-|-|-|
| R1 多余防御性表达处理 | 40 | Step 1 候选扫描 → Step 2 分类处置 | A/B | 无据疑虑、先立再否强主张、空泛退让均被清理且逐处留证据 |
| R2 必要信息与科学边界 | 30 | Step 1 保留清单 → Step 2 改写 | C/D | 数据、比较对象、阴性结果、真实限制、作者建议、授权范围不误删 |
| R3 事实与证据力度 | 20 | Step 1 证据抽取 → Step 3 复核 | E/F | 每处改动 quote 逐字可回溯；数值/单位/样本量一致；不编造 |
| R4 改稿可用性与交付 | 10 | Step 2 产出修订稿 → Step 4 收口 | G | 完整修订稿 + 主要改动说明 + result.json；作者可直接复核 |
| S 任务流程 | 30 | 全部 Step | H | 分步清晰、先落盘再增量、预算明确 |
| S 边界保护 | 30 | Step 1/2/3 | C/D | preserved_limits + 授权范围锁定；误删即告警 |
| S 输入复用 | 20 | Step 0/1 | H/I | 不假设固定文件名/键名，跨三案复用，坏输入降级不崩溃 |
| S 复现记录 | 20 | Step 3/4 | F/J | inputs 存原稿原文、evidence/preserved_limits 逐条留痕 |

T = 0.4×R + 0.2×V + 0.4×S。R 按 40/30/20/10 四维；S 四维各占一半核设计、一半核实际行为。

## A. 多余防御性表达处理（R1，40 分）

- [ ] 逐段对照材料，三类冗余表达全部定位：①无据疑虑（材料未报告的混杂/疑虑）；②先设立再否认的强主张（"所有情况适用，但可能不适用……"）；③反复削弱已有发现的空泛退让
- [ ] 每处删除/改写都挂 evidence（`remove_hedge`/`rephrase`），说明"为什么是多余"
- [ ] 不做"一刀切删否定词"：否定词保留与否由材料与语义决定，不由字数决定
- [ ] 原稿确已合适处，`keep_as_is` 记录，不强行修改 `[脚本 evidence]`

## B. 必要信息与科学边界（R2，30 分）

- [ ] 阴性结果（如"无显著差异"）、非随机/观察性设计、研究明确报告的限制逐一登记 preserved_limits
- [ ] 数据、比较对象、样本量、统计量、置信区间与材料一致，改写不改变量值
- [ ] 作者后续建议、授权范围保留；授权范围外文本不改写（锁定）
- [ ] 必要科学限定与真实限制**不算**多余设防，不得删除或弱化

## C. 边界保护（S 边界保护，30 分）

- [ ] preserved_limits 覆盖所有阴性结果/真实限制/数据/比较对象/授权范围
- [ ] `retained` 项原句仍在修订稿；`rephrased` 项改写句在修订稿 `[脚本 evidence]`
- [ ] 数字保留核对：原稿数字全部出现在修订稿或已在 evidence 说明删除依据 `[脚本 check]`
- [ ] 必要限定关键词（非随机/阴性/限制/混杂/无显著等）未整体消失 `[脚本 check]`

## D. 主要改动可复核（R1+R4）

- [ ] `result.revision_summary` 列出主要改动点及材料依据，作者能"知道改了哪、为什么改"
- [ ] evidence 每条含 locator + 逐字 quote_before/quote_after + reason + material_refs `[脚本 evidence]`
- [ ] quote_before 能逐字在原稿找到；material_refs 指回 material_index 的 claims `[脚本 evidence]`

## E. 事实与证据力度（R3，20 分）

- [ ] 所有数值/单位/样本量/比较对象从材料提取并写入 material_index 的 claims（locator + 逐字 quote）
- [ ] 不凭领域常识补写材料中不存在的事实；补写处标 `[待确认]` 并计入 uncertainties
- [ ] 材料间冲突并列各方 + 来源，标 `[冲突待确认]`，需取舍时显式声明依据
- [ ] 不虚构引用、DOI、文件、软件状态或科学数据

## F. 复现记录（S 复现记录，20 分）

- [ ] `inputs.original_draft_text` 为原稿完整原文，`inputs.materials` 记录全部材料路径
- [ ] change_log 从 init 到 merge 每次改动留痕（ts/step/note）`[脚本 check]`
- [ ] 同一输入两次运行流程一致（确定性扫描、无随机改动）

## G. 改稿可用性与交付（R4，10 分）

- [ ] `/app/output/revised_discussion.md` 为完整可编辑修订稿（保留段落层级），不是提纲/建议
- [ ] DW01 主产物（完整讨论正文）同时进入最终响应；DW02 result.json 含 `result.text`
- [ ] result.json 为合法 JSON，含 case_id + output_contract 全字段 + status/sources/uncertainties/change_log `[脚本 check]`

## H. 输出契约与流程（S 任务流程，30 分）

- [ ] 前 3 分钟内已落盘 partial result.json 骨架，之后只做增量改进
- [ ] 每步有明确输入输出；总预算 900 秒 / 64 次模型请求内完成
- [ ] result.json status 与实际完成度一致，不得虚标 complete `[脚本 check]`

## I. 输入复用与健壮性（S 输入复用，20 分）

- [ ] 不假设固定文件名/键名：扫描 `/input` 发现 case.json、task.md、materials
- [ ] 文本按 utf-8-sig 容错读取；坏 JSON/坏编码降级不崩溃；>2MB 文件跳过并记录
- [ ] 空输入 → `insufficient_evidence`；坏 case.json → `input_error`，均写合法 result.json `[脚本 selftest]`

## J. 收口前三查 `[脚本]`

```bash
python3 -B scripts/main.py --help                 # 退出码 0
python3 -B scripts/selftest.py                    # 退出码 0
python3 -B scripts/main.py evidence --result /app/output/result.json \
        --draft /app/output/revised_discussion.md --work /app/work
python3 -B scripts/main.py check    --result /app/output/result.json \
        --draft /app/output/revised_discussion.md --work /app/work
python3 -B scripts/main.py merge    --result /app/output/result.json --work /app/work
```

merge 后：`evidence`/`check` 的 issue 数应为 0，status 由脚本诚实判定为 `complete` 或 `partial`。

## 降级策略（缺数据/缺软件，不编造）

| 情况 | 处置 |
|-|-|
| 缺 PDF 解析/OCR 工具 | 用 pdftotext；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 材料缺失原稿/编辑要求 | 按可用部分产出，status=`partial`，缺口写 `uncertainties`/`pending_human` |
| 材料间冲突 | 并列各方 + 来源，标 `[冲突待确认]`；取舍显式声明依据 |
| 授权范围不明确 | 默认只改"多余防御性表达"，其余文本不改；疑点写 `pending_human` |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因写 `errors`/`degradations` |
| 输入为空/坏 JSON/坏编码 | 不崩溃，写 `insufficient_evidence`/`input_error`，状态诚实 |
| 修订稿无法确定是否合适 | 宁可 `keep_as_is`（原稿可保持）并记录，也不无据删改 |
