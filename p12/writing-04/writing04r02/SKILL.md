---
name: ai-feature-context-judgment
description: >
  在给定科研原稿（Word，含黄色高亮候选锚点）与脚本候选清单上，逐项做语境化二元判别：
  只输出“应修改/应保留”，不改写原文、不扩大候选范围，把“形式命中”与“编辑问题”分开，
  保护承担正式定义、方法顺序、适用条件、否定范围、证据限定、结论边界与临床/伦理边界的
  正常学术表达。每项判定附带表达特征、语境功能、可回查依据（locator + 逐字 quote）与
  处理方向，产出可复核的 result.json。适用于科研写作的“AI 特征是否构成编辑问题”判别任务。
version: 2.0.0
---

# 科研写作·语境判别：AI 特征是否构成编辑问题

## 1. 角色与何时使用

本 Skill 把模型约束为“语境化编辑判别器”：脚本负责确定性定位候选，模型负责判断“命中某种
形式”是否真的构成编辑问题，二者严格分离。

- **使用**：`/input/case.json` 的任务为「对带候选锚点的科研原稿，逐项判断 AI 式表达应修改
  还是应保留」时触发；候选以 docx 黄色高亮或脚本候选清单给出。
- **不使用**：改写/润色任务、无材料的凭空写作、纯文献检索、与编辑判别无关的通用任务。
- **相对基础 Agent 的增益**：高亮锚点自动抽取与候选索引（locator+逐字 quote）、保护白名单
  的边界强制、二元输出与越界检测、早落盘骨架与增量收口、可复核的自检脚本。

## 2. 输入契约

- 运行时读 `/input/case.json`（任务说明、候选清单、作者编辑范围、锁定要求、docx 路径或
  base64）与 `/input/task.md`（题目与评分约定）；docx 也可能在 `/input/materials/` 下。
- 脚本从 docx 抽黄色高亮（或黄色底纹）锚点及其前后句上下文，**不依据文件名或领域标签补造
  候选文本**；取不到原文就标 `[无法解析]`。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下以相对路径
  `scripts/main.py` 调用，路径参数命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，含任务统一字段 + Skill 附加字段：

- `case_id`：来自 case.json 的 `case_id`/`id`，缺省用文件名；
- `result`：主结果，每项含 `candidate_id / verdict / expression_features /
  contextual_function / evidence{locator, quote, context} / handling_direction`；
- `evidence`：与 result 对齐的来源与依据（locator + 逐字 quote + 上下文）；
- `status` ∈ {`success`, `partial`, `undeterminable`, `failed`}，对应 成功/部分完成/无法判断/失败；
- `uncertainties`：未报告、冲突、权限与适用边界（Skill 另镜像一份 `uncertainty`）；
- Skill 附加：`sources / pending_human / change_log / errors / degradations / status_reason`。

`verdict` 只允许 `应修改` / `应保留` 二选一；**不改写原文、不扩大候选范围**。完整判定规程见
`references/judgment_protocol.md`，schema 与处置见 `references/checklist.md`。

## 4. 判定规程（核心，逐项必走）

对每条候选走三步，缺一即标 `[待确认]` 并降为 partial：

1. **定位**：从 `material_index.json` 取 quote + locator + context，逐字回查原文；
2. **判读**：先描述表达特征（比较/编号/强调/程度/因果/排比），再判定语境功能
   （定义/条件/否定/方法顺序/证据限定/结论边界/临床边界/测量互证/伦理边界）；
3. **判定**：形式命中且不承担功能 → `应修改`；形式承担保护功能或删去会改变边界 → `应保留`。

硬规则：保护白名单（定义、方法顺序、适用条件、否定范围、证据边界、结论边界）判“删除/削弱”
即严重误伤；`应修改` 必须写明“清理什么+保留什么”，`应保留` 写明“保护什么”。详见
`references/judgment_protocol.md`（含 C01/C02/C03 判读侧重）。

## 5. 执行流程（预算 900 秒 / 64 次模型请求，单次 ≤16384 token）

**硬规则：前 3 分钟先落盘 partial 骨架与候选索引，之后只做增量改进；任何阶段不得编造判定或
补写材料中不存在的功能。**

| 阶段 | 时间/请求预算 | 动作 | 输入 → 输出 |
|-|-|-|-|
| Step 0 骨架 | 0–3 min / 4–8 次 | `main.py init` 抽取高亮锚点、建候选索引 | case.json+docx → `material_index.json`、`contract_meta.json`、`result.json`（partial） |
| Step 1 逐项判读 | 3–25 min / 15–25 次 | 逐候选按第 4 节三步法判读，写 `judgments.json` | material_index → judgments.json |
| Step 2 填充 | 25–28 min / 2–4 次 | `main.py fill` 合并判定进 result.json | judgments.json → result.json |
| Step 3 复核 | 28–40 min / 8–12 次 | `main.py evidence`、`main.py check` 校验 | result.json → 报告 |
| Step 4 收口 | 40–48 min / 5–8 次 | `main.py merge` 合并报告、诚实定 status | 报告 → result.json（success/partial） |
| 余量 | 48–60 min / — | `main.py selfcheck`，留 5–10 分钟余量 | 自检通过后交付 |

核心原则：**先落盘、再增量、终复核**。骨架落盘后只改 result.json 与工作文件，不重建流程。

## 6. 自检清单（逐条可勾选，对应评分维度）

- [ ] result.json 含 case_id + 统一字段 + status/sources/uncertainty/change_log `[脚本]`
- [ ] 每项 verdict 严格二选一，候选全覆盖，无越界、无缺失 `[脚本 evidence]`
- [ ] 每项 quote 逐字可回查、locator 齐备，与 material_index 三向对齐 `[脚本 evidence]`
- [ ] 无改写稿字段、无扩大候选、无全文评语 `[脚本 evidence]`
- [ ] 保护白名单无一被判“删除/削弱”；应修改项说明保留内容，应保留项说明保护功能 `[脚本 check]`
- [ ] 状态诚实：缺项用 partial/undeterminable/failed，不虚标 success
- [ ] change_log 每次改动留痕；未确认/冲突/缺数据写入 uncertainties/pending_human
- [ ] `python3 scripts/main.py selfcheck` 退出码 0

完整清单（含逐项处置与降级动作）见 `references/checklist.md`。

## 7. 降级策略（缺什么标什么，绝不编造）

- 无 docx：仅用候选清单文本，locator 记 `unknown`，写入 `degradations`/`uncertainties`。
- docx 无高亮：按候选清单顺序回退，标 `no_highlight_found`，不凭猜测标锚点。
- 高亮文本与候选文本对不上：并列双方原文，标 `[冲突待确认]`。
- 坏 JSON/坏编码/空输入：脚本不崩溃，写合法 result.json（`failed`/`undeterminable`），
  原因记入 `errors`；不生成科研判定。
- 无法二选一：该项标 `[待确认]`，status=partial，写入 `pending_human`，不输出第三种判定。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 高亮锚点抽取 + 候选索引 |
| `scripts/main.py fill` | Step 2 把 judgments.json 合并进 result.json |
| `scripts/main.py evidence` | Step 3 二元/覆盖率/quote/不越界不改写校验 |
| `scripts/main.py check` | Step 3 状态/保护方向/缺口标记一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告回 result.json，诚实定 status |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |

依赖：仅 Python 标准库（zipfile/xml.etree/json/argparse/hashlib/base64），无第三方包、无网络。
模型与随机设置：脚本侧确定性、无随机数；判定由模型完成，运行记录写入 `change_log`。
