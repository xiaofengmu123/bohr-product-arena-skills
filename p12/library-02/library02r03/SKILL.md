---
name: sci-library-organizer
description: 把混杂的科研资料目录（期刊论文 PDF、预印本、会议论文、学位论文、补充材料、数据集、扫描件、笔记、BibTeX/RIS 等）盘点、分类、补元数据、规范命名、去重并区分版本，产出可复核、可回滚、可复现的清单与操作记录。每条结论带 locator + 逐字 quote 证据映射；同一输入两次运行结果逐字节一致（canonical_sha256 自证）。当需要整理文献/资料库、生成可检索清单或知识结构、维护元数据与版本关系时使用。输入 /input/case.json + /input/task.md，产物写 /app/output/result.json。
version: 3.0.0
---

# sci-library-organizer：科研资料整理（分类·命名·去重·版本，证据可溯源、可回滚、可复现）

## 1. 角色与何时使用

把「科研资料整理」做成可复现流程：给定一批混杂文献/资料文件，完成 (1) 盘点文件、目录与权限；(2) 按规则归入目录层级并维护元数据与版本关系；(3) 输出可检索、可交接的清单；(4) 记录跳过/冲突/无权限/重复/恢复。**不适用**：单篇精读、全文翻译、写作润色、文献检索发现。

核心原则：**先落盘、后精修；不编造、可回滚、可复现**。所有语义字段（作者/年份/DOI/类别/标签/版本）必须能指回原文片段或结构化元数据；证据缺失写 `not_reported`，材料不足写 `insufficient_evidence`。

## 2. 输入契约

- 运行目录：Skill 根目录（平台安装在 `/skills/weekly-skill`；脚本用相对路径 `scripts/main.py`）。
- 输入：`/input/case.json`（含 `case_id`，可能含 `output_contract`/`outputContract`/`output_schema` 与案例规则）+ `/input/task.md` + 材料文件/子目录。
- 工作区：`/app/work`（中间产物）；最终产物：`/app/output/`。
- 先发现再假设：扫描输入目录，不假设固定文件名/键名；`case.json`、材料目录、`notes.md`、`.bib`、`.ris`、`.csv` 等都要识别。
- 文本按 `utf-8-sig`→`utf-8`→`gbk/big5`→`latin-1` 容错读取；单文件文本上限 2MB，超限截断并记录。
- `case.json` 存在但无法解析时，降级为默认契约并记录到 `degradations`。

## 3. 输出契约

必须产出 `/app/output/result.json`（UTF-8、合法 JSON），字段 = **`case_id` + 题目 `output_contract` 的全部字段 + `status`/`sources`/`uncertainty`/`change_log`**，另附 `errors`/`degradations`/`pending_human`/`runtime`/`apply_report`/`determinism`。

- 读取 `case.json.output_contract`（或 `outputContract`/`output_schema`）作为契约键；键名**原样保留**，缺失给 `null`/`[]`，不改名、不删未知键。
- 未提供契约时默认契约：`library`（catalog/hierarchy/metadata/versions/evidence_map）、`evidence`（hashes/permissions/locators/evidence_map/conflicts）、`operations`（意图计划）、`failures`（skipped/conflicts/permission_errors/duplicates/recoveries）。
- `status` ∈ `ok | partial | insufficient_evidence | input_error`；判定规则见 `scripts/main.py::_final_status`。
- `sources`：每项带 `source`/`sha256`/`size`/`extension`/`role`/`readable`/`writable`/`document_type`；`uncertainty`：unclassified/missing_fields/no_text_layer/unverified_claims/has_source_conflict 计数；`change_log`：带 `at` 时间戳的增量事件。
- `determinism.canonical_sha256`：对「去掉 runtime/change_log/apply_report/determinism 与时间戳」后的确定性核心计算 SHA-256；**相同输入 + 相同 decisions ⇒ 相同哈希**，是确定性自证。
- 可编辑产物：`/app/output/library/` 是实际整理后的目录树（`--apply` 后生成，复制非移动）；`/app/work/` 下保留 `inventory.json`、`organization.json`、`rollback.json` 供复核与回滚。
- 每个关键结论/数值必须有 `locator + quote`；两处信息冲突时两处都记录并标 `source_conflict`；缺失写 `not_reported` 或 `pending_human`，绝不虚构 DOI/作者/年份。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

> 硬性时间要求：**前 3 分钟内必须先落盘一版 result.json 骨架**（`status=partial`）；此后只做增量改进，任何中断都不应留下空产物。

| 步骤 | 做什么（输入→输出） | 请求预算 | 时间预算 |
|---|---|---|---|
| 0 读题 | 读 `case.json`+`task.md`，确定 `output_contract`、目录维度、命名模板、案例规则 | 2–3 | ≤60s |
| 1 落骨架 | `python3 -B scripts/main.py --input /input --output /app/output --work /app/work`：**立即写 result.json 骨架** + `work/inventory.json` | 1 | ≤60s |
| 2 盘点 | 读 `inventory.json`：文件、目录、权限、类型、哈希、编码、是否扫描件 | 1–2 | ≤90s |
| 3 抽取文本 | 脚本已调 pdftotext 抽 PDF 文本到 `/app/work/text/<sha256>.txt`；`.bib/.ris/.md/.txt` 已含文本 | 1 | ≤180s |
| 4 语义判断 | 从原文/BibTeX/RIS 抽标题/作者/年份/期刊/DOI/arXiv，判定类别/主题/标签/版本，写 `/app/work/decisions.json`（每字段带 `locator`+`quote`） | 4–8 | ≤240s |
| 5 干跑核对 | 重跑 `main.py --decisions ...`（默认干跑）→ 读 `work/organization.json` 计划，核对去重/版本组/命名冲突 | 1–2 | ≤90s |
| 6 实际落盘 | 重跑 `main.py --decisions ... --apply` → 复制保留件到 `/app/output/library/`，写 `rollback.json`，刷新 result.json | 1 | ≤90s |
| 7 自检收尾 | 跑 `scripts/selftest.py` + 逐条勾第 5 节清单，补 limitations，定最终 status | 2–3 | ≤90s |

合计约 13–20 次请求、远低于 64 次上限。脚本秒级完成，耗时主要在文本抽取与语义判断。

## 5. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
    [--task /input/task.md] [--decisions /app/work/decisions.json] \
    [--hierarchy document_type,topic] [--name-template author-year-title] [--apply]
python3 -B scripts/selftest.py   # 自检：help/空输入/缺输入/坏JSON/幂等/确定性/证据完整性
```

- `--hierarchy`：目录层级维度（`document_type/topic/year/type` 任意组合，逗号分隔，默认 `document_type`）；按 task.md 规则调整。
- `--apply` 才复制文件；默认干跑，**绝不修改 `/input`**。重复运行幂等：同内容目标标 `already_present`，不重复复制、不覆盖；同名不同内容自动 `-2/-3` 后缀。
- `decisions.json` 结构见 `references/rules.md`；依赖仅 Python 3 标准库（≥3.8），`pdftotext` 仅用于 PDF 文本层（缺省如实降级）。

## 6. 确定性设计（本版重点，区别于一般整理脚本）

- `operations` 记录**确定性意图计划**（copy/skip_duplicate/skip_control），与实际磁盘拷贝结果分离；实际拷贝效果写入 `apply_report`/`change_log`（带时间戳，不进入确定性比较）。这同时满足「幂等不覆盖」与「operations 逐字节一致」。
- 遍历/排序一律按归一化相对路径；JSON 固定 `sort_keys=True`、`ensure_ascii=False`、`indent=2`。
- 时间戳只出现在 `runtime`/`change_log`/`apply_report`，`canonicalize()` 去之；相同输入两次运行 `determinism.canonical_sha256` 必等。

## 7. 证据溯源规则

- 每条 `claim` 必须含：`claim_id`、`claim`、`subject`、`field`、`value`、`basis`、`locator`、`quote`、`method`、`confidence`、`verified`、`note`。
- `quote` 为空时该条 `confidence=low`、`verified=false`、`quote="not_reported"`，绝不伪造。
- 冲突不隐藏：同一字段两处来源不一致时两条都记录，并在 `uncertainty.has_source_conflict`/`failures.conflicts` 标 `source_conflict`。
- 证据来源只限：`filename`/`pdf_text`/`text`/`bibtex`/`ris`/`sha256`/`decisions`/`rule`/`extension`；缺失字段进 `pending_human`。
- `library.catalog` 每条记录自带 `type_evidence`，`library.evidence_map` 与 `evidence.evidence_map` 双向链到 claims。

## 8. 自检清单（逐条可勾选，对应评分维度）

- [ ] 实际效果：`library.catalog` 覆盖输入批次**全部文件**，六类要素（文件类型/元数据字段/目录层级/重复文件/版本差异/权限与来源）逐一交代。
- [ ] 实际效果：目录归属、标签、文件名、去重结论均可由 `evidence_map.claims` 的 `locator+quote` 或 `sha256` 核对。
- [ ] 使用增益：同一输入重跑两次，`catalog`/`evidence_map`/`operations` 除时间戳外逐字节一致；`determinism.canonical_sha256` 相等。
- [ ] 创新增益：命名模板、标签归一、哈希去重、版本聚合、BibTeX/RIS 标题匹配有规则且可复用（`references/rules.md`）。
- [ ] 可靠体验：`--help` 退出码 0；空目录→`insufficient_evidence`；坏 JSON→`degradations`；缺输入→`input_error`；均不抛异常。
- [ ] 可靠体验：`result.json` 合法，含 case_id、契约全字段、status/sources/uncertainty/change_log；每条 claim 的 `locator` 与 `quote` 非空。
- [ ] 生态贡献：目录规范、命名规则、字段映射、依赖、边界、示例齐全（`references/rules.md`、`references/checklist.md`）。

## 9. 降级策略（诚实标注 limitations）

- 缺 PDF 文本/OCR 失败 → `has_text_layer=false`，元数据写 `not_reported`，不猜。
- 缺 `decisions.json` 或字段无证据 → 脚本只用文件名/文本/BibTeX/RIS 强信号，其余 `unknown`/`null`，写入 `uncertainty` 与 `pending_human`。
- 缺软件（pdftotext 不可用）→ 记录到 `degradations`，保留清单与哈希，整理仍可完成。
- 输入为空/缺失 → 分别 `insufficient_evidence`/`input_error`，退出码 0，产出合法骨架。
- 任何中途异常 → 保留最早骨架；错误写入 `errors`，不冒充完成。

## 10. 最小调用示例（示意，非正式案例）

输入 `/input/`：`paper.pdf`、`paper_copy.pdf`、`refs.bib`、`data.csv`、`notes/readme.md`。

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work \
    --hierarchy document_type,topic --decisions /app/work/decisions.json --apply
python3 -B scripts/selftest.py
```

示意输出（节选，**标记为示例**）：`result.json.status="ok"`；`library.catalog` 含全部文件（1 条 `duplicate_of` 指向 `paper.pdf`）；`library/` 出现 `journal_article/` 与 `dataset/`；`rollback.json` 列出本次创建文件；`evidence_map.claims` 每条含 `locator+quote`；`determinism.canonical_sha256` 两次运行相等。真实案例以实际输入为准。

## 11. 边界

- 一个 Skill 只解决「资料整理」一类任务；不追求通用大而全。
- 没有真实材料时输出「材料不足」，不用示例填充。
- 交付前在非作者环境跑一遍 `scripts/selftest.py` 并全绿。
