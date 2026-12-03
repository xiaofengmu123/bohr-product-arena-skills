---
name: context-ai-edit-review
description: >
  对科研稿件中每个被脚本圈出的疑似 AI 式表达候选，结合上下文判断其是否构成真正的编辑问题，
  输出“应修改 / 应保留”的严格二元结论。确定性锚定 Word 黄色高亮候选并与脚本清单交叉，
  强制逐项可回溯（定位 + 逐字原文），保护定义、条件、否定、方法顺序、证据与结论边界；
  不改写原文、不扩大候选范围。适用于写作类“语境判别”任务。
version: 1.0.0
---

# 语境判别：AI 特征是否构成编辑问题

## 1. 角色与何时使用

把“脚本命中某形式”与“应当修改”分开。逐候选判断：`triggered_features` 只描述脚本圈出的
形式，**不自动等于应修改**；结论必须由语境功能决定。

- 何时使用：`/input/case.json` 任务要求对脚本候选做“应修改 / 应保留”二元判断时。
- 不使用：改写整稿、凭空补写、候选清单之外的全文评语、与语境判别无关的通用写作。

## 2. 输入契约

- 运行时读 `/input/case.json`（任务、output_contract、候选清单、锁定要求）与 `/input/task.md`。
- Word 材料（`.docx`）在 `/input/` 或 `/input/materials/`；用脚本解析黄色高亮与上下文，
  不凭文件名补造内容。候选清单可能内嵌在 case.json，或以 `C01-1` 等编号出现在 JSON/文本中。
- 中间产物写 `/app/work/`，最终 `result.json` 写 `/app/output/`。
- 脚本只用标准库，在 `/skills/weekly-skill` 根下以相对路径 `scripts/main.py` 调用。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + 题目统一输出字段 + 附加可核字段：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省取候选编号前缀；
- `result`：逐候选判断数组（覆盖全部候选、不多不少）；
- `evidence`：每个候选的定位 + 逐字原文 + 相邻句；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际一致；
- `uncertainties`：未报告、冲突、权限、适用边界；`sources`：材料定位与候选清单来源；
- `uncertainty`：与 `uncertainties` 同义的摘要键；`pending_human`：需人工确认项；
- `change_log`：ts/step/note 逐次改动留痕；`errors`/`degradations`：异常与降级。

`result` 每项（canonical）：
```json
{"candidate_id":"C01-1","verdict":"应保留","triggered_features":"程度/范围限定表达",
 "contextual_function":"适用人群边界限定",
 "evidence":{"locator":"C01_固定案例.docx 第1段","quote":"仅适用于轻度患者",
             "context_quote":"该方案仅适用于轻度患者，不适用于重症。"},
 "handling_direction":"保留；删除会扩大适用人群并失真","protected_info":"轻度/重症适用边界"}
```
`verdict` 仅二值：`应修改` 或 `应保留`。禁止改写原文、禁止加入候选外的处理对象。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 `result.json` 骨架（status=partial），之后只做增量改进。**

- Step 0 骨架（0–3 分钟）：读 case.json/task.md；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `material_index.json`、`contract_meta.json`、`candidates.json` 与 partial 骨架。
- Step 1 逐候选定锚（3–15 分钟）：核对脚本清单与 Word 高亮，读所在句 + 相邻段，
  逐项判定并写回 `result.json`（每项带 locator + 逐字 quote）。
- Step 2 收口复核（15–30 分钟）：执行
  `python3 scripts/main.py check --result /app/output/result.json --input /input --work /app/work`，
  修正覆盖/二元/溯源/越界；再执行 `python3 scripts/main.py merge` 回填 sources/uncertainties。
- Step 3 终检（30–40 分钟）：执行 `python3 scripts/main.py selfcheck`，留余量；
  status 提升为 complete 当且仅当覆盖无缺、verdict 全部二元、证据可回溯、无越界。

（时间为预算示意；原则“先落盘、再增量、终复核”。）

## 5. 判断方法（R1/R2/R3 核心）

详见 `references/judging.md`。要点：

1. 先锚定原文：取高亮逐字 quote 与其所在句、相邻句，判定语境功能；
2. 语境功能分类：定义 / 适用条件 / 否定范围 / 方法顺序 / 证据限定 / 结论边界 / 章节衔接 /
   程度排序 / 纯强调包装；
3. **应保留**：表达承担定义、条件、顺序、证据、边界等实质信息，删除会扩权或失真；
4. **应修改**：空泛强调、无依据比较、无信息包装、观察性研究越权处方、范围外推等真正编辑问题；
5. 结论绑定：对“应修改”说明只清理对象 + 不可丢失信息，对“应保留”说明必须保护的对象；
6. 形式命中只写入 `triggered_features`，不写进 verdict 依据。

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + result + evidence + status + uncertainties + change_log
- [ ] result 覆盖候选清单全部编号且无多余项（脚本 check）
- [ ] 每项 verdict ∈ {应修改, 应保留}，无第三值、无空值（脚本 check）
- [ ] 每项 evidence 有 locator + 逐字 quote，quote 与 Word 高亮一致（脚本 check）
- [ ] 每项有 triggered_features / contextual_function / handling_direction
- [ ] 对“应修改”写了保留内容，对“应保留”写了保护对象（R3/S2）
- [ ] 无改写稿、无候选外评语、无锁定段被主张删除（S2）
- [ ] change_log 记录每次改动；异常与缺项如实写入 errors/uncertainties
- [ ] `python3 scripts/main.py selfcheck` 退出码 0

完整清单与降级见 `references/checklist.md`。

## 7. 降级策略

缺 Word 解析/高亮识别失败：以候选清单 + 文本抽取为准，quote 取不到标 `[无法解析]`，不凭
文件名补写；候选清单与高亮不一致：并列两源写入 uncertainties；锁定段不明：标 pending_human，
保守倾向保留；坏 JSON/坏编码/空输入：脚本不崩溃，写合法 `insufficient_evidence`/`input_error`。

## 8. 脚本调用

| 命令 | 用途 |
|-|-|
| `scripts/main.py init` | 扫描输入、提取 Word 高亮候选、落盘 partial 骨架 |
| `scripts/main.py check` | 覆盖 / 二元 / 溯源 / 越界校验 |
| `scripts/main.py merge` | 把 check 报告合并回 result.json 并回填状态 |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 通过（与 `scripts/selftest.py` 等价） |
