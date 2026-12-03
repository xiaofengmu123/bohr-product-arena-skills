---
name: sci-library-organizer
description: 把混杂科研资料目录（期刊论文 PDF、预印本、会议论文、学位论文、补充材料、数据集、扫描件、笔记等）盘点、分类、补元数据、规范命名、去重并区分版本，产出可复核、可回滚的清单与操作记录；每条结论带 locator + 逐字 quote 的证据映射。当需要整理文献/资料库、生成可检索清单或知识结构、维护元数据与版本关系时使用。输入 /input/case.json + task.md，输出 /app/output/result.json。
version: 2.1.0
---

# sci-library-organizer：科研资料整理（分类·命名·去重·版本，证据可溯源、可回滚）

## 1. 角色与何时使用

本 Skill 把「科研资料整理」做成可复现流程：盘点文件与权限 → 按维度归入目录层级并维护元数据/版本关系 → 输出可检索、可交接的清单与操作记录 → 记录跳过/冲突/无权限/重复/恢复。**不适用**：单篇精读、全文翻译、写作润色、文献检索发现。

核心原则：**先落盘、后精修；不编造、可回滚**。每个被采纳字段必须有 `locator + quote` 证据；无证据写 `not_reported`/`null` 并进 `uncertainty`/`pending_human`，**不创建无证据 claim**。

## 2. 输入契约

- 运行目录：Skill 根目录（平台安装于 `/skills/weekly-skill`；脚本用相对路径 `scripts/main.py`）。
- 输入：`/input/case.json`（含 `case_id`，可能含 `output_contract`/`outputContract`/`output_schema`）+ `/input/task.md` + 材料文件/子目录（PDF、`.bib`、`.ris`、`.csv`、笔记等）。
- 工作区：`/app/work`（中间产物）；最终产物：`/app/output/`。
- 先发现再假设：扫描整个 `/input`，不假设固定文件名/键名；根目录 `case.json`、`task.md` 视为控制文件，其余均为材料。
- 文本按 `utf-8-sig`→`utf-8`→`latin-1` 容错读取；单文件文本上限 2MB，超限截断并记录。
- `case.json` 无法解析时降级为默认契约并写入 `degradations`。

## 3. 输出契约

必须产出 `/app/output/result.json`（UTF-8 合法 JSON），字段 = **`case_id` + 题目 `output_contract` 的全部字段 + `status`/`sources`/`uncertainty`/`pending_human`/`change_log`**，另附 `errors`/`degradations`/`runtime`。

- 契约键名**原样保留**，缺失给 `null`/`[]`，不改名、不删未知键；未提供契约时默认 `library`/`evidence`/`operations`/`failures`。
- `status` ∈ `ok | partial | insufficient_evidence | input_error`；由脚本按覆盖/失败/缺文本判定。
- `library.catalog` 每个文件一条，显式交代**六类要素**：文件类型（`file_type`/`document_type`）、元数据字段（`metadata`）、目录层级（`hierarchy_path`/`destination`）、重复文件（`duplicate_of`）、版本差异（`version.group_id`/`version.role`）、权限与来源（`permissions`/`source`/`sha256`）。
- 实际整理结果在 `/app/output/library/`（`--apply` 后复制生成，**不移动** `/input`）；`/app/work/` 保留 `inventory.json`、`organization.json`、`rollback.json` 供复核回滚。
- 每个关键结论/数值必须有 `locator + quote`；两处冲突都记录并标 `source_conflict`；缺失写 `not_reported`，绝不虚构 DOI/作者/年份。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

> 硬性要求：**前 3 分钟内必须落盘一版 result.json 骨架**（`status=partial`），之后只做增量改进，任何中断都不留空产物。

| 步骤 | 输入 → 输出 | 请求 | 时间 |
|---|---|---|---|
| 0 读题 | `case.json`+`task.md` → 确定契约、目录维度、命名模板 | 2–3 | ≤60s |
| 1 落骨架 | `python3 -B scripts/main.py --input /input --output /app/output --work /app/work --hierarchy document_type,topic,year`：**立即写 result.json 骨架** + `work/inventory.json` | 1 | ≤60s |
| 2 盘点 | 读 `inventory.json`：文件、目录、权限、类型、哈希、编码 | 2–3 | ≤90s |
| 3 抽文本 | 脚本已用 pdftotext 抽取 PDF 文本到 `/app/work/text/<sha>.txt`（空文本⇒扫描件无文本层）；`.bib/.ris/.json/.csv/.md` 直接读 | 1–2 | ≤180s |
| 4 语义判断 | 从原文抽取标题/作者/年份/期刊/DOI/arXiv，判定类别/主题/标签/版本，写 `/app/work/decisions.json`（每字段带 `locator`+`quote`） | 4–8 | ≤240s |
| 5 干跑核对 | `python3 -B scripts/main.py --decisions /app/work/decisions.json ...`（默认干跑）→ 读 `organization.json` 核对去重/版本/命名 | 1–2 | ≤90s |
| 6 落盘 | 重跑加 `--apply` → 复制到 `/app/output/library/`，写 `rollback.json`，刷新 result.json | 1 | ≤90s |
| 7 自检收尾 | `python3 -B scripts/selftest.py` + 逐条勾第 5 节清单，补 limitations，定最终 status | 2–3 | ≤90s |

合计约 13–22 次请求，远低于 64 次上限；脚本秒级完成，耗时主要在文本抽取与语义判断。

## 5. 自检清单（逐条可勾选，对应评分维度）

- [ ] 实际效果：`library.catalog` 覆盖输入全部材料，六类要素逐一交代（完成度/完整性）。
- [ ] 实际效果：目录归属、标签、文件名、去重结论均可由 `evidence_map.claims` 的 `locator+quote` 或 `sha256` 核对（正确性/可核验性）。
- [ ] 使用增益：同一输入重跑两次，`catalog`/`evidence_map`/`operations`（除时间戳）逐字节一致（增益可验证）。
- [ ] 创新增益：命名模板、标签归一、哈希去重、版本聚合、BibTeX 标题匹配均有规则（见 `references/rules.md`）。
- [ ] 可靠体验：`--help` 退出码 0；空目录→`insufficient_evidence`；坏 JSON→`degradations`；缺输入→`input_error`；均不抛异常。
- [ ] 可靠体验：`result.json` 合法，含 case_id、契约全字段、status/sources/uncertainty/change_log；每条 claim 的 locator 与 quote 非空且非占位符。
- [ ] 生态贡献：目录规范、命名规则、字段映射、依赖、边界、示例齐全（`references/rules.md`）。

## 6. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
    [--hierarchy document_type,topic,year] [--decisions /app/work/decisions.json] [--apply]
python3 -B scripts/selftest.py   # 自检：--help/空输入/缺输入/坏JSON/幂等/证据完整性
```

- `--hierarchy`：目录维度（`document_type/topic/year/type` 逗号组合，默认 `document_type`），按 task.md 调整。
- `--apply` 才复制；默认干跑，**绝不修改 `/input`**；重复运行幂等，同名不同内容 `-2/-3` 后缀，不覆盖。
- 依赖：仅 Python 3 标准库（≥3.8）；`pdftotext` 用于 PDF 文本层（缺省时如实降级）。`decisions.json` 结构见 `references/rules.md`。

## 7. 降级策略（诚实标注 limitations）

- 缺 PDF 文本/OCR 失败 → `has_text_layer=false`，元数据 `not_reported`，不猜。
- 缺 `decisions.json` 或字段无证据 → 脚本只用文件名/文本/BibTeX 强信号，其余 `unknown`/`null`，写 `uncertainty` 与 `pending_human`。
- 缺软件（pdftotext 不可用）→ 记 `degradations`，保留清单与哈希，整理仍可完成。
- 输入为空/缺失 → 分别 `insufficient_evidence`/`input_error`，退出码 0，产出合法骨架。
- 任何中途异常 → 保留最早骨架；错误写 `errors`，不冒充完成。

## 8. 最小调用示例（示意，非正式案例）

输入 `/input/`：`paper.pdf`、`paper_copy.pdf`、`refs.bib`、`data.csv`、`notes/readme.md`。

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
    --hierarchy document_type,topic,year --decisions /app/work/decisions.json --apply
python3 -B scripts/selftest.py
```

示意输出（**标记为示例**）：`status="ok"`；`library.catalog` 含全部文件（1 条 `duplicate_of`）；`library/` 出现 `journal_article/` 与 `dataset/`；`rollback.json` 列出本次创建文件；`evidence_map.claims` 每条含 `locator+quote`。真实案例以实际输入为准。

## 9. 边界

- 只解决「整理/元数据/版本/检索清单」一类任务；不做精读、翻译、润色、检索发现。
- 没有真实材料时输出「材料不足」，不用示例填充正式结果。
- 交付前先在非作者环境跑一遍 `selftest.py`，确认三个失败场景与幂等均通过。
