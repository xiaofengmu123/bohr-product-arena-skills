---
name: sci-library-organizer
description: 把混杂的科研资料目录（期刊论文 PDF、预印本、会议论文、学位论文、补充材料、数据集、扫描件、笔记等）盘点、分类、补元数据、规范命名、去重并区分版本，产出可复核、可回滚的清单与操作记录。每条结论带 locator + 逐字 quote 的证据映射。当需要整理文献/资料库、生成可检索清单或知识结构、维护元数据与版本关系时使用。输入 /input/case.json + task.md，输出 /app/output/result.json。
version: 1.0.0
---

# sci-library-organizer：科研资料整理（分类·命名·去重·版本，中间表示可复核）

## 1. 角色与何时使用

本 Skill 把「科研资料整理」做成可复现流程：给定一批混杂文献/资料文件，完成
(1) 盘点文件、目录与权限；(2) 按规则归入目录层级并维护元数据与版本关系；
(3) 输出可检索、可交接的清单；(4) 记录跳过/冲突/无权限/重复/恢复。

**不适用**：单篇精读、全文翻译、写作润色、文献检索发现。

核心原则：**先落盘、后精修；不编造、可回滚**。所有语义字段（作者/年份/DOI/类别/标签/版本）
必须能指回原文片段或元数据；证据缺失写 `not_reported`，材料不足写 `insufficient_evidence`。

## 2. 输入契约

- 运行目录：Skill 根目录（平台安装在 `/skills/weekly-skill`；脚本用相对路径 `scripts/main.py`）。
- 输入：`/input/case.json`（含 `case_id`，可能含 `output_contract`/`outputContract`/`output_schema`）
  + `/input/task.md` + 材料文件/子目录。
- 工作区：`/app/work`（中间产物）；最终产物：`/app/output/`。
- 先发现再假设：扫描输入目录，不假设固定文件名/键名；`.bib`/`.ris`/`.json`/`.md`/`.csv` 等都要识别。
- 文本按 `utf-8-sig`→`utf-8`→`gb18030`→`latin-1` 容错读取；单文件文本上限 2MB，超限截断并记录。
- `case.json` 存在但无法解析时，降级为默认契约并记录到 `degradations`。

## 3. 输出契约

必须产出 `/app/output/result.json`（UTF-8、合法 JSON），字段 = **`case_id` + 题目
`output_contract` 的全部字段 + `status`/`sources`/`uncertainty`/`change_log`**，另附
`errors`/`degradations`/`pending_human`/`runtime`/`intermediate_artifacts`。

- 读取 `case.json.output_contract`（或 `outputContract`/`output_schema`）作为契约键；键名**原样保留**，
  缺失给 `null`/`[]`，不改名、不删未知键。
- 未提供契约时默认契约：`library`（catalog/hierarchy/metadata/versions/evidence_map）、
  `evidence`（hashes/permissions/locators/claims/conflicts）、`operations`、`failures`
  （skipped/conflicts/permission_errors/duplicates/recoveries）。
- `status` ∈ `ok | partial | insufficient_evidence | input_error`；判定规则见 `scripts/core_impl.py`。
- 可编辑产物：`/app/output/library/` 是实际整理后的目录树（复制非移动，绝不修改 `/input`）。
- 本版重点——五层中间表示：`/app/work/inventory.json`（事实）、`/app/work/decisions.json`（语义）、
  `/app/output/plan.json`（操作计划，执行前可逐条复核）、`/app/work/rollback.json`（回滚）、
  `/app/work/verification.json`（重扫核对）；schema 见 `references/rules.md`。
- 每个关键结论/数值必须有 `locator + quote`；两处信息冲突时两处都记录并标 `source_conflict`；
  缺失写 `not_reported` 或 `pending_human`，绝不虚构 DOI/作者/年份。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

> 硬性时间要求：**前 3 分钟内必须落盘一版 result.json 骨架**（`status=partial`）；此后只做增量改进，
> 任何中断都不应留下空产物。

| 步骤 | 做什么（输入→输出） | 请求预算 | 时间预算 |
|---|---|---|---|
| 0 读题 | 读 `case.json`+`task.md`，确定 `output_contract`、目录维度、命名模板 | 2–3 | ≤60s |
| 1 落骨架 | `python3 -B scripts/main.py --input /input --output /app/output --work /app/work [--hierarchy <dims>]`：立即写骨架 + 事实层 `inventory.json` | 1 | ≤60s |
| 2 盘点 | 读 `inventory.json`：文件、目录、权限、类型、哈希、编码、文本层 | 2–3 | ≤90s |
| 3 抽取文本 | 脚本调用 pdftotext 抽 PDF 文本到 `/app/work/text/<sha256>.txt`（空文本⇒扫描件无文本层）；`.bib/.ris/.json` 已含文本 | 1–2 | ≤180s |
| 4 语义判断 | 读 `decisions.json`，据原文修正标题/作者/年份/期刊/DOI/arXiv/类别/标签/版本，写回 `decisions.json`（每字段带 locator+quote） | 4–8 | ≤240s |
| 5 干跑核对 | 重跑 `main.py --decisions ...`（默认干跑）→ 读 `plan.json`，核对去重/版本组/命名冲突 | 1–2 | ≤90s |
| 6 实际落盘 | 重跑 `main.py --decisions ... --apply` → 复制保留件到 `/app/output/library/`，写 `rollback.json`，刷新 result.json | 1 | ≤90s |
| 7 自检收尾 | 跑 `scripts/selftest.py` + 逐条勾 `references/checklist.md`，补 limitations，定最终 status | 2–3 | ≤90s |

合计约 13–22 次请求，远低于 64 次上限。脚本秒级完成，耗时主要在文本抽取与语义判断。

## 5. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
    [--hierarchy document_type,topic,year] [--decisions /app/work/decisions.json] [--apply]
python3 -B scripts/selftest.py      # 自检：--help/空输入/缺输入/坏JSON/幂等/证据完整性
```

- `--hierarchy`：目录层级维度（`document_type/topic/year/type/kind` 任意组合，逗号分隔，默认 `document_type`）；按 task.md 规则调整。
- `--apply` 才复制文件；默认干跑，**绝不修改 `/input`**。重复运行幂等：同名不同内容自动 `-2/-3` 后缀，不覆盖。
- 依赖：仅 Python 3 标准库（≥3.8）；`pdftotext` 用于 PDF 文本层（缺省时如实降级）。`decisions.json` 结构见 `references/rules.md` 第 9 节。

## 6. 证据溯源规则

- 所有结论先写成 `evidence.claims[]` 一条 `claim`，再反向挂到 `catalog[source].claims`，形成「条目 ↔ 证据」双向链。
- 每条 `claim` 必须含：`claim_id`、`claim`、`subject`、`field`、`value`、`basis`、`locator`、`quote`、`method`、`confidence`、`verified`、`note`。
- `quote` 为空时该条置信度降为 `low`、`verified=false`、`quote="not_reported"`，绝不伪造。
- 只对**已确定**字段生成 claim；未提取字段进 `uncertainty.missing_fields` 与 `pending_human`。
- 证据来源只限：`filename`/`pdf_text`/`text`/`bibtex`/`ris`/`sha256`/`decisions`/`extension`。

## 7. 自检清单（对应评分维度，逐条见 `references/checklist.md`）

- [ ] 实际效果：`library.catalog` 覆盖输入批次**全部材料文件**，六类要素（文件类型/元数据/目录层级/重复/版本/权限与来源）逐一交代。
- [ ] 实际效果：目录归属、标签、文件名、去重结论均可由 `evidence.claims` 的 `locator+quote` 或 `sha256` 核对。
- [ ] 使用增益：同一输入重跑两次，`catalog`/`claims`/`operations`（除时间戳外）逐字节一致。
- [ ] 创新增益：五层中间表示、命名模板、标签归一、哈希去重、版本聚合、BibTeX 标题匹配有规则且可复用（`references/rules.md`）。
- [ ] 可靠体验：`--help` 退出码 0；空输入→`insufficient_evidence`；坏 JSON→`degradations`；缺输入→`input_error`；均不抛异常。
- [ ] 可靠体验：`result.json` 合法，含 case_id、契约全字段、status/sources/uncertainty/change_log；每条 claim 的 `locator` 与 `quote` 非空。
- [ ] 生态贡献：目录规范、命名规则、字段映射、依赖、边界、示例齐全（`references/rules.md`、`references/checklist.md`）。

## 8. 降级策略（诚实标注 limitations）

- 缺 PDF 文本/OCR 失败 → `has_text_layer=false`，元数据写 `not_reported`/`null`，不猜。
- 缺 `decisions.json` 或字段无证据 → 脚本只用文件名/文本/BibTeX 强信号，其余 `unknown`/`null`，写入 `uncertainty` 与 `pending_human`。
- 缺软件（pdftotext 不可用）→ 记录到 `degradations`，保留清单与哈希，整理仍可完成。
- 输入为空/缺失 → 分别 `insufficient_evidence`/`input_error`，退出码 0，产出合法骨架。
- 任何中途异常 → 保留最早骨架；错误写入 `errors`，不冒充完成。

## 9. 最小调用示例（示意，非正式案例）

输入 `/input/`：`paper.pdf`、`paper_copy.pdf`、`refs.bib`、`data.csv`、`notes/readme.md`。

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
    --hierarchy document_type,topic --apply
python3 -B scripts/selftest.py
```

示意输出（节选，**标记为示例**）：`result.json.status` 为 `ok` 或 `partial`；`library.catalog` 含全部文件
（`paper_copy.pdf` 的 `duplicate_of` 指向 `paper.pdf`）；`library/` 出现 `journal_article/` 与 `dataset/`；
`plan.json`/`rollback.json` 列出计划与已创建文件；`evidence.claims` 每条含 `locator+quote`。真实案例以实际输入为准。

## 10. 边界

- 不移动、不删除 `/input` 下任何文件；一切变更只发生在 `/app/output` 与 `/app/work`。
- 不凭文件名臆造作者/年份/DOI；弱信号如实标低置信度。
- 单一 Skill 只解决「资料整理」这一类任务；不做通用大而全的抽象。
