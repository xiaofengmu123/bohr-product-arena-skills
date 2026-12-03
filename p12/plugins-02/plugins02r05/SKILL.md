---
name: research-collab-reconcile
description: 科研协作插件：合并两名成员对同一批文献的独立筛选记录并定位分歧，或核对论文配图与其原始图像的裁剪对应关系。当需要把一方留下的记录、证据或方法交给另一方接着核对、补充或合并时使用。
version: 1.0.0
---

# 科研协作插件：把一方留下的材料交给另一方接着核对

## 1. 角色与何时使用

本 Skill 解决“两位成员先后处理同一批科研材料、需要交接并核对”的协作环节，覆盖两种典型场景：

- **场景 A：文献筛选合并**。两名成员各自对同一批文献给出 include/exclude 判断与理由，本 Skill 按文献编号合并两份结果，只列出意见不同的条目，供双方对照理由、讨论后记录最终决定。
- **场景 B：配图溯源核对**。制图者把论文配图小图关联到共享目录中的原图并标注裁剪区域，本 Skill 生成逐图核对表，供合作者并排核对“图 2B 截的是原图的哪一块”。

适用条件：输入目录中存在一方或多方留下的结构化记录（CSV/TSV/JSON/Markdown 表格）。不适用：一次性脚本、纯聊天问答、没有任何交接材料的空任务。

## 2. 输入契约（先发现，再假设）

- 运行时固定路径：原始输入在 `/input/`（必读 `case.json` 与 `task.md`），产物写到 `/app/output/`，临时工作目录 `/app/work/`。
- 不假设固定文件名或键名：扫描 `/input/` 及其 `materials/` 子目录，识别 `.csv`、`.tsv`、`.json`、`.md`、`.txt` 文件。
- `case.json` 可能含 `case_id`、`scenario`、`title`、`members`、`materials` 等键；若含 `output_contract`，其全部键须**原样回填**，缺值给 `null`/`[]`，不改名、不删未知键。
- 文本统一按 `utf-8-sig` 读取；BOM、坏编码、坏 JSON 都要降级处理并记录到 `degradations`，不得崩溃。
- 单文件上限 2 MB，超限跳过并记录。

## 3. 输出契约

必须产出 `/app/output/result.json`（JSON 对象），至少含：

| 字段 | 含义 |
| --- | --- |
| `case_id` | 从 `case.json` 或文件名解析，缺失时用 `unknown` |
| `status` | `ok` / `partial` / `insufficient_evidence` / `input_error`，须诚实 |
| `scenario` | `literature_reconciliation` / `figure_verification` / `unknown` |
| `summary` | 本次合并/核对的计数结论（总条目、一致、分歧、单方、缺失） |
| `artifacts` | 主产物相对 `/app/output/` 的路径列表 |
| `evidence_map` | 关键结论到材料逐字片段的映射，每项含 `locator` + `quote` |
| `sources` | 实际读到的输入文件清单及其角色 |
| `uncertainty` | 材料不足、歧义、冲突等不确定性说明 |
| `change_log` | 本次运行的关键操作与增量改动记录 |
| `errors` / `degradations` / `pending_human` | 异常、降级、需人工决定项 |

- 若 `case.json` 声明了 `output_contract`，上述字段之外还必须回填契约全部键。
- 主产物格式可打开、可编辑、可复现：文本给 `.md` / `.json` / `.csv`；图形给可编辑 `SVG` + 真实 `PDF`（本 Skill 核心输出为文本表格，无需图形）。
- 先写一版合法 partial 结果，再做分析，任何中途异常都不留不完整产物。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

1. **发现（≤60 秒）**：读 `/input/case.json`、`/input/task.md`，扫描材料文件，判断场景与成员角色。输入=输入目录，输出=已识别文件清单与场景。
2. **落盘骨架（前 3 分钟内必须完成）**：立即运行 `python scripts/main.py --input /input --output /app/output --work /app/work`，得到一版含 `case_id` + `status` 的合法 `result.json` 骨架。**这一步是硬门槛**：无论材料是否齐全，都先有合法 JSON。
3. **核对与增量改进（剩余预算）**：读骨架与中间产物，逐条核对分歧列表是否完整、证据引用是否逐字、计数是否与原始记录一致。每次修正都通过带参数重跑脚本完成，并用 `change_log` 记录“改了什么、为什么”。只做增量，不回退已有合法产物。
4. **降级与收尾（最后 60 秒）**：确认 `status` 诚实、`pending_human` 列出需人工决定项、`uncertainty` 列出缺口；缺材料写 `insufficient_evidence`，绝不编造判断或结果。
5. **自检（≤30 秒）**：跑第 6 节清单，确认 `result.json` 可被 `json.load` 解析且字段齐全。

时间预算约束：64 次模型请求主要用于步骤 3 的证据核对与理由归位，不用于重复解析；前 180 秒内必须已落盘第一版 `result.json`。

## 5. 自检清单（对应评分维度）

**科研问题与插件价值（30 分）**
- [ ] `result.json` 的 `summary` 能说明成员共同研究什么、配合在哪一步出了问题。
- [ ] `sources` 明确记录了每份交接材料来自哪位成员、扮演什么角色。

**插件解决问题的能力（30 分）**
- [ ] 一位成员留下的记录，脚本已解析成另一方可直接核对的产物（合并表/核对表）。
- [ ] 分歧或缺失条目全部列出，理由逐字保留，计数与原始材料一致（换一份材料或修订一次仍走通）。

**真实使用与科研收益（40 分）**
- [ ] `evidence_map` 每项关键结论都有 `locator + quote` 指向真实材料片段。
- [ ] `pending_human` 只列真实缺口，`uncertainty` 只列有依据的歧义，无虚构数值或结论。

**工程自检**
- [ ] `python -B scripts/main.py --help` 退出码 0。
- [ ] 空输入目录退出码 0，写 `insufficient_evidence`，不抛异常。
- [ ] 坏 JSON / 坏编码被捕获并记录，继续处理其余材料。
- [ ] 两次运行同一输入结果一致（确定性排序、固定种子）。
- [ ] `result.json` 可 `json.load`，`status` ∈ 允许集合，`case_id` 非空。

## 6. 降级策略

- **缺数据**：无法找到任何交接记录 → `status=insufficient_evidence`，`pending_human` 列出缺口，不填充示例。
- **缺软件**：本 Skill 只用 Python 标准库，无第三方依赖；若运行环境缺 Python，则如实写 `input_error` 并在 `errors` 说明。
- **单方材料**：只有一方记录时 `status=partial`，另一方缺失的条目标 `single` 并列入 `pending_human`。
- **冲突信息**：同一条目两个来源不一致时两个都记录并标 `source_conflict`，不擅自选一个。
- **禁止编造**：不虚构 DOI、数值、引用或最终决定；缺失就写 `not_reported`。

## 7. 脚本调用

```bash
python -B scripts/main.py --help
python -B scripts/main.py --input /input --output /app/output --work /app/work
```

脚本只用 Python 标准库，路径用相对路径；`--input/--output/--work` 缺省分别指向 `/input`、`/app/output`、`/app/work`。产物文件：`merge_report.md`、`disagreements.csv`、`merge.json`（场景 A）或 `figure_check.md`、`figure_check.json`（场景 B），以及 `result.json`。
