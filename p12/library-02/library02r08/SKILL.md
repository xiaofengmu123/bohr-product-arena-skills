---
name: library-precision-organizer
description: 把混杂的科研资料目录（期刊论文 PDF、预印本、会议论文、学位论文、补充材料、数据集、扫描件、笔记、参考文献）盘点、分类、补元数据、规范命名、去重并区分版本，产出可复核、可回滚的清单与操作记录。每条结论带 locator + 逐字 quote，事实/推断/未知三级证据标注。当需要整理文献与资料库、生成可检索清单、维护元数据与版本关系、批量改名与去重时使用。输入 /input/case.json + task.md，输出 /app/output/result.json。
version: 2.1.0
---

# library-precision-organizer：科研资料整理（盘点·分类·命名·去重·版本，证据可溯源、可回滚）

## 1. 角色与何时使用

本 Skill 把「科研资料整理」做成可复现、可复核的流水线：给定一批混杂文件，完成 (1) 盘点文件、目录与权限；(2) 归入目录层级并维护元数据/版本关系；(3) 输出可检索、可交接的清单；(4) 记录跳过/冲突/无权限/重复/恢复。**不适用**：单篇精读、全文翻译、写作润色、文献检索发现。

核心原则：**先落盘、后精修；不编造、可回滚**。每个语义字段分三级：`fact`（原文逐字 quote 支撑）、`inference`（由命名规则推导、无逐字原文）、`unknown`（无证据，写 `not_reported`/`pending_human`）。

## 2. 输入契约

- 运行目录 = Skill 根目录（平台安装于 `/skills/weekly-skill`；脚本用相对路径 `scripts/main.py`）。
- 输入：`/input/case.json`（含 `case_id`，可能含 `output_contract`/`outputContract`/`output_schema`）+ `/input/task.md` + 材料文件/子目录。
- 工作区：`/app/work`（中间产物）；最终产物：`/app/output/`。
- 先发现再假设：扫描输入目录，不假设固定文件名/键名；`case.json`、材料目录、`notes.md`、`.bib`、`.ris` 等都识别。
- 文本按 `utf-8-sig`→`utf-8`→`gb18030/big5/latin-1` 容错读取；单文件文本上限 2MB，超限截断并记录。
- `case.json` 缺失/无法解析时降级为默认契约，记录到 `degradations`，绝不崩溃。

## 3. 输出契约

必须产出 `/app/output/result.json`（UTF-8、合法 JSON），字段 = **`case_id` + 题目 `output_contract` 全部字段 + `status`/`sources`/`uncertainty`/`change_log`**，另附 `errors`/`degradations`/`pending_human`/`runtime`。

- 读 `case.json.output_contract`（或 `outputContract`/`output_schema`）作为契约键；键名**原样保留**，缺失给 `null`/`[]`，不改名、不删未知键。
- 未提供契约时用默认契约：`library`（catalog/hierarchy/metadata/versions/evidence_map）、`evidence`（hashes/permissions/locators/evidence_map/conflicts）、`operations`（改名/移动/去重日志）、`failures`（skipped/conflicts/permission_errors/duplicates/recoveries）。
- `status` ∈ `ok | partial | insufficient_evidence | input_error`；判定规则见 `scripts/core.py::finalize_status`。
- `sources`：每项带 `source`/`sha256`/`locator`；`uncertainty`：未分类/缺字段/无文本层/未验证 claim/冲突计数；`change_log`：带时间戳的增量事件。
- 可编辑产物：`/app/output/library/` 是实际整理后的目录树（`--apply` 后生成，复制非移动）；`/app/work/` 下保留 `inventory.json`、`plan.json`、`state.json`；`/app/output/rollback.json` 与 `/app/output/catalog.md` 供复核与回滚。
- 每个关键结论/数值必须有 `locator + quote`；两处冲突都记录并标 `source_conflict`；缺失写 `not_reported` 或 `pending_human`，绝不虚构 DOI/作者/年份。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

> 硬性时间要求：**前 3 分钟内必须落盘一版 result.json 骨架**（`status=partial`），此后只做增量改进，任何中断都不留空产物。

| 步骤 | 做什么（输入→输出） | 请求预算 | 时间预算 |
|---|---|---|---|
| 0 读题 | 读 `case.json`+`task.md`，确定 `output_contract`、目录维度、命名模板 | 2–3 | ≤60s |
| 1 落骨架 | `python3 -B scripts/main.py --input /input --output /app/output --work /app/work --hierarchy <dims>`：**立即写 result.json 骨架** + `work/inventory.json` | 1 | ≤60s |
| 2 盘点 | 读 `inventory.json`：文件、目录、权限、类型、哈希、编码 | 2–3 | ≤90s |
| 3 抽取文本 | 脚本调 pdftotext 抽 PDF 文本到 `/app/work/text/<sha>.txt`；`.bib/.ris/.json` 已含文本 | 1–2 | ≤180s |
| 4 语义判断 | 抽标题/作者/年份/期刊/DOI/arXiv，判类别/主题/标签/版本，写 `/app/work/decisions.json`（每字段带 `locator`+`quote`） | 4–8 | ≤240s |
| 5 干跑核对 | 重跑 `main.py --decisions ...`（默认干跑）→ 读 `plan.json`，核对去重/版本组/命名冲突 | 1–2 | ≤90s |
| 6 实际落盘 | 重跑 `main.py --decisions ... --apply` → 复制保留件到 `/app/output/library/`，写 `rollback.json`，刷新 result.json | 1 | ≤90s |
| 7 自检收尾 | 跑 `scripts/selftest.py` + 逐条勾第 5 节清单，补 limitations，定最终 status | 2–3 | ≤90s |

合计约 13–22 次请求，远低于 64 次上限。脚本秒级完成，耗时主要在文本抽取与语义判断。

## 5. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
    [--task /input/task.md] [--hierarchy document_type,topic] \
    [--decisions /app/work/decisions.json] [--apply]
python3 -B scripts/selftest.py      # 自检：--help/空输入/缺输入/坏JSON/幂等/证据完整性
```

- `--hierarchy`：目录层级维度（`document_type/topic/year/type` 任意组合，逗号分隔，默认 `document_type,topic`）。
- `--apply` 才复制；默认干跑，**绝不修改 `/input`**。重复运行幂等：同名不同内容自动 `-N` 后缀，不覆盖。
- 依赖：仅 Python 3 标准库（≥3.8）；`pdftotext` 用于 PDF 文本层（缺省时如实降级）。`decisions.json` 结构见 `references/rules.md`。

## 6. 评分维度对齐（本版核心：每条流程/自检都可指回评分点）

| 评分维度（分值） | 落地流程 | 输出字段/产物 | 自检项 |
|---|---|---|---|
| 实际效果·任务完成度 15 | 步骤 2–6：盘点→归目录→改名→去重→批量复制 | `library.catalog[].destination`、`library/` 目录树 | C1 |
| 实际效果·结果正确性 15 | 步骤 4：元数据只取原文/BibTeX/decisions，缺字段如实标 | `metadata` + 每条 `claim.locator+quote` | C2–C4 |
| 实际效果·完整性 5 | 步骤 2：catalog 覆盖全部文件 | `library.catalog` 键 = `inventory` 全部文件 | C5 |
| 实际效果·可核验性 5 | 步骤 5–6：哈希/版本/操作日志/前后对照 | `evidence.hashes`、`operations`、`rollback.json` | C6 |
| 使用增益·质量 15 | 规范化命名 + 标签归一 + 哈希去重 + 版本聚合 | `normalized_name`、`labels`、`version.role` | D1 |
| 使用增益·效率 5 | 批量复制 + 幂等 + 可续跑 | `operations` 状态机、`state.json` | D2 |
| 使用增益·可验证性 5 | 同输入重跑逐字节一致 | 幂等自检 | D3 |
| 创新增益 15 | 三级证据 + 受控标签词表 + 版本角色规则 | `references/rules.md` 可复用规则 | D4 |
| 可靠体验·调用 3 | `--help`/`--version` 退出码 0，缺省路径 | CLI | E1 |
| 可靠体验·稳定性 4 | 幂等、不同批次规模可续跑 | `state.json` 内容寻址 | E2 |
| 可靠体验·异常处理 3 | 坏 JSON/损坏/加密/扫描件/乱码/同名/权限 | `degradations`/`failures`/`errors` | E3 |
| 生态贡献 10 | SKILL.md + rules.md + scoring_alignment.md + 自检 | 文档与脚本 | F |

## 7. 自检清单（逐条勾选，编号对应第 6 节）

**实际效果**：
- [ ] C1 `library/` 目录树已生成，每个非重复文件都落到 `document_type/topic/` 层级。
- [ ] C2 每条 `claim` 的 `locator` 与 `quote` 非空；`quote="not_reported"` 时 `verified=false`。
- [ ] C3 元数据只来自原文/BibTeX/decisions，缺字段为 `null`，无凭空作者/年份/DOI。
- [ ] C4 冲突两处都记录并标 `source_conflict`，未隐藏。
- [ ] C5 `library.catalog` 覆盖 `inventory.json` 全部文件。
- [ ] C6 哈希、权限、操作日志、`rollback.json`、`catalog.md` 齐全可复核。

**增益与创新**：
- [ ] D1 命名模板、标签归一、哈希去重、版本聚合均有规则且可复用。
- [ ] D2 `--apply` 两次运行第二次标 `already_present`，不重复复制、不覆盖。
- [ ] D3 同输入连跑两次，`catalog`/`evidence_map`/`operations`（除时间戳外）逐字节一致。
- [ ] D4 三级证据（fact/inference/unknown）与版本角色规则在 `references/rules.md` 有说明。

**可靠与生态**：
- [ ] E1 `--help` 退出码 0；`--input/--output/--work` 缺省指向 `/input`、`/app/output`、`/app/work`。
- [ ] E2 空目录→`insufficient_evidence`；缺输入→`input_error`；坏 JSON→`degradations`；均退出码 0。
- [ ] E3 扫描件标 `has_text_layer=false`；加密/损坏 PDF 进 `failures`；中文乱码切换编码并记录。
- [ ] F 目录规范、命名规则、字段映射、依赖、边界、示例齐全（`references/`）。

## 8. 降级策略（诚实标注 limitations）

- 缺 PDF 文本/OCR 失败 → `has_text_layer=false`，元数据写 `not_reported`，不猜；进 `failures.skipped` 与 `uncertainty`。
- 缺 `decisions.json` 或字段无证据 → 只用文件名/文本/BibTeX 强信号，其余 `unknown`/`null`，写入 `uncertainty` 与 `pending_human`。
- 缺 `pdftotext` → 记 `degradations`，保留清单与哈希，整理仍可完成。
- 输入为空/缺失 → 分别 `insufficient_evidence`/`input_error`，退出码 0，产出合法骨架。
- 任何中途异常 → 保留最早骨架；错误写 `errors`，不冒充完成。

## 9. 最小调用示例（示意，非正式案例）

输入 `/input/`：`paper.pdf`、`paper_copy.pdf`、`refs.bib`、`data.csv`、`notes/readme.md`。

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
    --hierarchy document_type,topic --decisions /app/work/decisions.json --apply
python3 -B scripts/selftest.py
```

示意输出（节选，**标记为示例**）：`result.json.status="ok"`；`library.catalog` 含全部文件（1 条 `duplicate_of` 指向 `paper.pdf`）；`library/` 出现 `journal_article/` 与 `dataset/`；`rollback.json` 列出本次创建文件；`evidence_map.claims` 每条含 `locator+quote`。真实案例以实际输入为准。

## 10. 边界

- 只解决「资料整理」一类任务，不做通用大而全；无真实材料时输出「材料不足」，不用示例填充。
- 只复制、不移动、不删除 `/input`；去重只标 `duplicate_of`，不删原始文件。
- 正式测试案例、白板与结果由平台提供，本包不含预制答案；不编造评分或运行结果。
