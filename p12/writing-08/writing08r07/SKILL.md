---
name: bilingual-termbase-builder
description: >
  面向科研写作的中英专业术语库建设与维护。在给定材料（来源卡、旧表、证据、变更请求）
  上采集候选术语，核对原文用法与中英概念对应，归并重复表达，产出可逐条回查的术语表、
  待补证表、逐条文献证据与运行维护记录。核心保证：每条术语挂稳定 ID 与证据 ID，
  每条证据含来源标识 + 逐字短引文 + 具体位置 + 实际阅读范围；无法确认的条目进入
  待补证表并写明原因；空输入、坏 JSON、缺参数、超大文件均优雅降级，不编造条目。
  适用领域：以「多孔材料的气体吸附与孔结构表征」为参考，领域由输入声明驱动，不越界作答。
version: 1.0.0
---

# 中英专业术语库建设（traceable terminology builder）

## 1. 角色与何时使用

本 Skill 把通用模型约束为「事实可追溯的术语库工程师」：只从给定材料取术语、定义、边界与引文，
逐条挂证据，无法确认就进待补证表，绝不为了凑数量编造术语。

- **何时使用**：当 `/input/case.json` 的任务属于术语采集、核验、归并、补证或维护，且目标产物
  是术语表 + 待补证表 + 证据 + 运行记录时触发。三个固定案例分别对应：
  - C01 审计旧表（合并重复表达、核对中英对应、逐项问题与修订依据）；
  - C02 从原始文献语境建新表（确定规范表达、概念边界与证据关联）；
  - C03 在旧表上执行有记录的补证、修订与扩充（保留稳定 ID 与修改前后值）。
- **不使用**：纯问答、无材料凭空写作、与本领域无关的通用任务。
- **相对基础 Agent 的增益**：材料索引（含 sha256 与阅读状态）、证据映射（source_id + 逐字 quote +
  locator）、术语-证据-来源三方交叉引用、待补证/冲突显式标注、重复词形归并留痕、确定性重跑。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、领域范围、数量目标、来源与网络条件）
  与 `/input/task.md`（题目与评分约定）。
- 材料按题面放置，可能在 `/input/` 或 `/input/cases/C0X/`、`/input/materials/`、`/input/source-cards/`
  等子目录。脚本**扫描而不假设固定路径**，逐文件记录 size 与 sha256；PDF/图片需真实解析或 OCR，
  失败标 `[无法解析]`，**不得依据文件名或领域标签补造内容**。
- 输入 JSON 以 `utf-8-sig → utf-8 → gb18030 → latin-1` 顺序容错解码；单文件超 2MB 跳过并记录
  `degradations`；坏 JSON 单文件隔离、不拖垮全局。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段。`output_contract` 以 `/input/case.json` 为准；未定义时默认
`deliverables`、`fact_source_map`、`version_limits`。固定附加字段：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每条来源/证据的来源位置与阅读状态；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工复核项；
- `change_log`：每次改动的 ts/step/note；另含 `errors`、`degradations`、`runtime`。

七类主产物（示范结构与 task.md 对齐，schema 见 `references/conventions.md`）：

| 文件 | 最低内容 |
|-|-|
| `terms.json` | 稳定 ID、中英文、子方向、简要定义、使用边界、别名、证据 ID、收录状态 |
| `pending.json` | 待补证条目 + 原因 + 关联条目 |
| `sources.json` | 来源标识、元数据、阅读状态（`read/unread/missing/access_failed/concept_mismatch`）、sha256 |
| `evidence.json` | 证据 ID、来源标识、逐字短引文、具体位置、实际阅读范围、条目关联 |
| `changes.json` | 变更 ID、条目 ID、类型、修改前后值、理由、证据 ID |
| `run-log.json` | 步骤、预算、实际工具、未完成部分 |
| `summary.md` | 可读摘要（供人复核） |

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘一版 result.json 骨架与七类产物骨架，之后只做增量改进；
任何阶段不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读取 `/input/case.json`、`task.md`，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial）与七类产物骨架。空输入自动降级 `insufficient_evidence`，坏 JSON 降级
  `input_error`，均写合法结果、不崩溃。

- **Step 1 材料索引与候选抽取**（3–15 分钟，约 10–20 次请求）
  逐材料读取，抽取候选术语与证据，写回 `material_index.json` 的 `claims`（每条含
  source_id + 逐字 quote + locator）；记录 `conflicts` 与 `gaps`。quote 必须是材料原文字串，
  取不到标 `[无法解析]`；重复词形只在有依据时归并并留痕。

- **Step 2 建表/维护**（15–30 分钟，约 15–25 次请求）
  按领域模板写 `terms.json` / `pending.json` / `sources.json` / `evidence.json` /
  `changes.json` / `run-log.json` / `summary.md`；每条术语挂证据 ID，缺证据进 `pending.json`；
  缺项标 `[缺失]`/`[待确认]`，不硬填。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence --draft /app/output --index /app/work/material_index.json --work /app/work`
  与 `python3 scripts/main.py check --draft /app/output --result /app/output/result.json --work /app/work`，
  按报告修正悬空 source_id/evidence_id/term_id、缺 locator/quote、缺字段、状态非法。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work` 把
  evidence/check 报告合并回 result.json（自动回填 sources/uncertainty/pending_human，状态仅在
  无错误、无悬空、无缺字段、terms 非空且 summary 非空时提升为 complete）；留 5–10 分钟余量，
  最终执行 `python3 scripts/selftest.py`（或 `main.py selfcheck`）通过后交付。

（时间与请求数为预算示意；核心原则是「先落盘、再增量、终复核」。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 七类产物齐备且为可解析 JSON/Markdown，terms.json 是完整术语表而非提纲或素材堆叠
- [ ] 每条术语有稳定 ID、中英文、子方向、定义、使用边界、证据 ID、收录状态（R01/R03）
- [ ] 每个数值/定义/边界可在 evidence.json 回溯；每条证据有 source_id + 逐字 quote + locator（R02/R04）
- [ ] 每条 source_id/evidence_id/term_id 交叉引用无悬空、无重复 ID（R04）
- [ ] 无法确认/冲突/缺证据条目已进 pending.json 并写明原因，未凑数量（R02）
- [ ] 重复词形归并与修订有 changes.json 留痕（合并去向、前后值）（R09/R10）
- [ ] 改动留痕：change_log 记录每次修改；run-log 记录预算、工具与未完成部分（R07）
- [ ] 空输入/坏 JSON/缺参数/超大文件不崩溃且状态诚实（R12/R13）
- [ ] 未确认/冲突/缺数据如实写入 uncertainty/pending_human 与 limitations，无编造

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 空输入/坏 JSON/缺输入：写合法结果，状态分别为 `insufficient_evidence`/`input_error`，不抛异常。
- 超大文件（>2MB）：跳过并写入 `degradations`，其余材料继续处理。
- 缺 PDF 解析/OCR：用可用工具，失败标 `[无法解析]`，不凭文件名或标签补写。
- 材料状态如实记录：未提供 `missing`、已有未读 `unread`、访问失败 `access_failed`、
  概念不对应 `concept_mismatch`。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，禁止杜撰 DOI 或引文。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；取舍需显式声明依据。
- 缺来源/数量目标未达：按可用部分产出 `partial`，写 limitations，不编造术语凑数。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（result.json + 材料索引 + 七类产物骨架） |
| `scripts/main.py evidence` | Step 3 结构、必填字段与交叉引用校验 |
| `scripts/main.py check` | Step 3 result.json 契约、summary、文件齐备、状态合法检查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，回填并诚实提升状态 |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
