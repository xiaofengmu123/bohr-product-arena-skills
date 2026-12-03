---
name: bilingual-terminology-builder
description: >
  在给定科研材料上建设中英专业术语库并持续维护：搜集候选术语、核对原文用法与中英概念
  对应、归并重复词形、给出含义/使用边界/别名/来源位置/收录状态，输出 terms.json、
  pending.json、sources.json、evidence.json、changes.json、run-log.json、summary.md。
  核心保证：每个术语都溯源到 material 中可回查的 locator + 逐字 quote，每个证据都能
  反查到来源；重复词形只凭依据归并；无法确认的条目进入待补证表并注明原因，绝不编造。
  适用于 C01（旧表核对）、C02（从文献建新表）、C03（旧表补证/修订/扩充）。
version: 2.0.0
---

# 中英术语库建设（evidence-traceable terminology builder）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"可回查的术语库建设引擎"：只从给定材料取术语与证据，逐条绑定
来源位置与逐字引文，产出可维护、可复核的中英术语表。

- **何时使用**：当 `/input/case.json` 的任务属于术语库的建表/核对/维护（C01/C02/C03），
  目标产出结构化术语表与逐条证据时触发。
- **不使用**：纯文献检索、无材料凭空建库、仅问答、与术语整理无关的通用任务。
- **相对基础 Agent 的增益**：单一中间表示（working.json）先落盘再增量；术语稳定 ID；
  去重提案 + 全图引用校验（term↔evidence↔source↔change↔pending）；缺项显式标注。
- **适用范围**：流水线领域无关，适用于任何已声明领域/子方向；本包随题提供的公开任务冻结在
  "多孔材料的气体吸附与孔结构表征"，替换领域须在运行前公开并冻结，保留 C01–C03 业务结构。
  领域型任务不回答领域外问题；通用型按已验证领域分别提供公开任务。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单）与 `/input/task.md`
  （题目与评分/运行约定）。
- 材料可能在 `/input/` 或 `/input/materials/`、`/input/source-cards/` 等子目录。**先扫描
  目录，不假设固定文件名**；识别 `existing-library.json / brief.json / change-requests.json`
  等指纹推断 C01/C02/C03（`scripts/main.py init` 自动完成）。
- 所有材料真实解析：JSON 用 `utf-8-sig` 容错；`source-cards/` 为阅读版文本直接读；
  单文件 >2MB 跳过并记录。**不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；7 个交付物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径以命令行参数传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全部字段（缺省
7 个交付物）+ 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- `deliverables`：7 个文件路径（terms.json、pending.json、sources.json、evidence.json、
  changes.json、run-log.json、summary.md）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与完成度一致；
- `sources` / `uncertainty` / `pending_human` / `change_log` / `errors` / `degradations`。

7 个交付物 schema 与枚举见 `references/conventions.md`；每个术语必须有稳定 ID、中英文、
子方向、定义、使用边界、别名、证据 ID、收录状态；每条 evidence 有 locator + 逐字 quote +
read_status；重复词形去重或给出合并提案。`collected` 仅表示收录，评审状态单列。

## 4. 执行流程（预算 900 秒 / 64 次模型请求，单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 `result.json` 骨架与 working.json，之后只做增量改进；任何
阶段不得编造术语、引文或 DOI。** 题目样例预算（每案例 40 步 / 20 分钟）作为逐案上限，三个
案例共用总预算。

- **Step 0 读入与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/working.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial）。空输入自动降级，脚本不崩溃。

- **Step 1 材料扫描与候选抽取**（3–15 分钟，约 10–20 次请求）
  逐材料读取，抽取候选术语、原文用法、中英对应、来源位置，写回 working.json 的
  `terms/evidence/sources/pending`。每条 evidence 含 locator + 逐字 quote；quote 必须是
  材料原文字串，取不到标 `[无法解析]`。执行
  `python3 scripts/main.py normalize --work /app/work` 填稳定 ID、规范化中英文。

- **Step 2 核对与归并**（15–30 分钟，约 15–25 次请求）
  核对概念对应与使用边界；执行
  `python3 scripts/main.py reconcile --work /app/work` 输出重复词形合并提案；按依据归并
  （记录 before/after/去向到 changes.json），无法确认进 pending 并写原因。C03 逐条响应
  change-requests.json。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py validate --work /app/work --output /app/output`，按报告
  修正悬空 ID、缺 locator/quote、缺字段、重复 ID、双向引用不齐。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py emit --work /app/work --output /app/output` 落盘 7 个交付物
  与 result.json（validate 全绿才升 `complete`，否则 `partial`）；补 pending_human，检查
  summary.md 数字一致；留 5–10 分钟余量。最终 `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 4.1 逐案例工作流（C01/C02/C03）

模式由 `init` 按材料指纹自动推断；每条证据都遵循第 2、3 节契约。

- **C01 基础案例（旧表核对）**：读 `existing-library.json`（旧表 7 行）、
  `existing-evidence.json`、`sources.json`、`provenance.json`、`source-cards/`。逐行核对
  中英对应、重复表达、缺学术来源的旧笔记；保留原稳定 ID，输出整理后的 terms/pending，并把
  每项问题与修订依据写进 changes。**不把模拟旧表当成真实成果**，仅用于统一核验流程。
- **C02 进阶案例（从文献建新表）**：读 `brief.json`（领域范围 + 6 个概念主题）、
  `sources.json`、`source-cards/`。自行确定规范表达、概念边界与证据关联，输出建表结果与
  待补证项，并在 run-log 记录"实际完成搜集范围"。**离线建表不得声称已完成联网检索**。
- **C03 挑战案例（补证/修订/扩充）**：读旧表、原证据、`change-requests.json`（6 项请求）、
  来源索引与来源卡。逐条响应：核对孔容对应、合并重复词形、处理同一论文不同入口、核对孔宽
  边界、尝试新增回滞环、说明未取得全文的影响。保留原始版本 + 稳定 ID，输出新版本 +
  pending + changes（含合并去向、前后值），不因访问受限而编造引文或静默删条。

三个案例统一：候选 → 核对概念 → 输出正式表与待补证表 → `validate` 检查关联 → `emit`
落盘 → run-log 保存运行与版本变化。每案例上限 40 步 / 20 分钟，超出交付当前结果并写
unfinished 说明。

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/change_log
- [ ] 7 个交付物真实存在且为合法 JSON，summary.md 与各表数字一致
- [ ] 每个术语有中英文/定义/使用边界/别名/证据 ID/收录状态；无裸术语
- [ ] 每条 evidence 有 locator + 逐字 quote + read_status，quote 来自材料原文字串
- [ ] term↔evidence↔source 无悬空引用、无重复 ID、双向回指 `[脚本 validate]`
- [ ] 重复词形已归并（记录去向）或给出提案；未确认条目进 pending 并写原因 `[脚本 reconcile]`
- [ ] 变更留痕：保留原始版本 + 稳定 ID + before/after + 依据
- [ ] 未确认/冲突/缺软件/缺数据已写入 uncertainty/pending_human 与 limitations，无编造

完整清单与逐项处置见 `references/checklist.md`；自动校验 `scripts/selftest.py`。

## 6. 降级策略

- 缺材料 / 访问失败：该证据标 `missing/access_failed`，候选进 pending 并写原因，不凭文件名补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]` 进 uncertainty；需取舍时显式声明依据。
- 概念确实不对应：标 `concept_mismatch` 进 pending，不硬收。
- 材料超长 / 格式不认识：按可用部分产出 `partial`，unfinished 说明原因。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。
- 输入为空 / 坏 JSON / 坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（result.json + working.json + contract_meta） |
| `scripts/main.py normalize` | 填稳定 ID、规范化中英文、清理别名 |
| `scripts/main.py reconcile` | 重复词形检测，输出合并提案 |
| `scripts/main.py validate` | 全图引用完整性校验（五表互查） |
| `scripts/main.py emit` | 由 working.json 落盘 7 个交付物 + result.json |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |

schema 见 `references/conventions.md`，清单与降级见 `references/checklist.md`。

## 8. 中间表示（working.json）与流水线

与"先写正文、再 grep 标记"的写法不同，本包以 `/app/work/working.json` 为**唯一事实源**，
五张表（terms/evidence/sources/pending/changes）+ 过程留痕（change_log）同处一个文件，任何
阶段都能断点续跑；最终由 `emit` 一次性投影为 7 个交付物，避免多文件漂移。

| 阶段 | 命令 | 输入 → 输出 | 幂等性 |
|-|-|-|-|
| discover | `init` | /input → working.json 骨架 + result.json(partial) | 是 |
| normalize | `normalize` | 术语 → 稳定 ID + 规范化文本 | 是 |
| reconcile | `reconcile` | 同词形 → merge_proposals（不自动合并） | 是 |
| validate | `validate` | 五表 → 引用完整性报告（悬空/重复/缺字段/反向引用） | 是（只读） |
| emit | `emit` | working.json → 7 交付物 + result.json | 是 |

- **稳定 ID**：`term_id = T-<md5(norm(subdomain)|norm(zh)|norm(en)) 前 8 位>`，重跑不漂移、
  插入不重排、跨版本保留旧 ID；旧表已有 ID 一律沿用。
- **去重不自动**：`reconcile` 只给提案，归并由 Agent 凭证据决定并写 changes（含去向与前后值），
  杜绝"同名即合并"的误归并。
- **全图校验**：五表互查 + 双向回指 + 状态枚举 + 数字一致，缺一项即降 `partial`，不虚标
  `complete`。

