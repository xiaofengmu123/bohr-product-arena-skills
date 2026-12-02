---
name: literature-translation
description: 把真实科研论文（或任务指定的明确段落区间）翻译成可复核的双语对照结果。用术语表锁定全篇译名、按语义边界分段并携带上下文续译、段落级对齐输出，对数字、单位、公式、图表编号、文献引用、否定与限定条件做自检，最终把 output_contract 全部字段与 case_id、status、sources、uncertainty、change_log 写入 /app/output/result.json。当任务要求文献翻译、双语对照或译文核验时使用。
version: 1.0.0
---

# 文献翻译 Skill（科研双语对照与核验）

## 1. 角色与何时使用
本 Skill 把真实科研论文（或任务指定的明确段落区间）翻译成**可复核的双语对照结果**，而不是大意、摘译或改写。适用：case 任务要求"翻译 / 双语对照 / 术语一致性 / 译文核验"。不适用：只要摘要、问答、润色改写，或根本没有可翻译原文材料的任务。

## 2. 输入契约（运行时）
- 事实依据只有 `/input/` 下的真实文件：`/input/case.json`、`/input/task.md` 及随附材料（`materials/` 下的 PDF、MD、TXT、JSON、TeX 等）。**不得按文件名或标签脑补内容，必须读实际文件内容。**
- `case.json` 或 `task.md` 里的 `output_contract` 是必须回填的字段清单：未知键不改名、不删除、不遗漏，缺值给 `null`（数组字段给 `[]`）。
- 中间产物放 `/app/work`，最终产物放 `/app/output`（必须含 `result.json`）。
- 脚本一律在 Skill 根目录（含本 `SKILL.md` 的目录）用**相对路径**运行，如 `python3 -B scripts/main.py ...`。

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层含：
- `case_id`：来自 case.json 的 `case_id`/`id`/`challenge_id`；都取不到就用输入文件名。
- `status`：`ok | partial | insufficient_evidence | input_error`，必须诚实。
- `output_contract` 的全部字段（扁平回填到顶层；缺值 `null`，数组字段 `[]`）。
- `sources`：数组，每条含 `locator`（页码/段落/图表/公式位置）+ 逐字 `quote`。
- `uncertainty`：数组，记录未报告、无法判断、材料冲突、译不准项，逐条说明。
- `change_log`：数组，每条含 `time`/`action`/`reason`；至少记录骨架落盘与每次增量修改。
- 附加字段：`errors`、`degradations`、`runtime`（记录降级与运行信息）。

其余可编辑产物（同时写，供人工复核）：
- `/app/output/translation.md`：主交付物，段落级双语对照（格式见第 4 步）。
- `/app/output/terminology.json`：术语表，条目含 `source_term`/`target_term`/`note`/`first_occurrence`/`verified_in`。
- `/app/output/evidence_map.json`：逐段 `seg_id`/`locator`/`source_quote`/`translation_quote`/`translation_basis`/`status`。

## 4. 执行流程（总预算 900 秒、64 次模型请求；**前 3 分钟必须先落盘一版结果骨架**，之后只做增量改进）

### 第 0 步：发现输入并落盘骨架（0–90 秒，1 次脚本调用）
输入 `/input`；输出 `/app/work/inventory.json`、`/app/work/contract.json`、`/app/output/result.json`（骨架，`status=partial`，全部契约字段已占位）。
```
python3 -B scripts/main.py --discover --input /input --output /app/output --work /app/work
```
骨架落盘后，任何后续异常都不会留下空 `result.json`。

### 第 1 步：取得原文文本层（30–150 秒）
输入 `inventory.json` 的材料清单；输出 `/app/work/source.txt`（含分页标记 `[[page N]]`）。
- 有文字层 PDF：用平台 `pdf-text-tool` 抽取并保留页码，写入 `source.txt`。
- 直接是 MD/TXT/TeX：`python3 -B scripts/main.py --dump-text --input /input --source /app/work/source.txt` 合并导出。
- 扫描件/无文字层/公式表格为图片：用 `ocr-tool`；读不清的图元写 `uncertainty` 标 `extraction_failed`，不硬读数字。
- 完全没有材料：`status=insufficient_evidence`，列出缺口，不编造内容。

### 第 2 步：分段并生成对齐计划（1 次脚本调用，秒级）
输入 `source.txt`；输出 `/app/work/segment_plan.json`（每段 `seg_id`、`para_index`、`locator`、`char_len`、`source_quote`）。
```
python3 -B scripts/main.py --segment --source /app/work/source.txt --work /app/work
```
脚本先按空行/标题切段、再合并 PDF 软换行。**你必须人工复核段界**：漏段、错位、跨页/跨栏/跨章节接续先在 plan 上修正再译，段号与原文一一对应。

### 第 3 步：术语抽取与锁定（180–300 秒）
输入 `source.txt`；输出 `/app/work/term_candidates.json`，再人工筛选写入 `/app/output/terminology.json`。
```
python3 -B scripts/main.py --terms --source /app/work/source.txt --work /app/work
```
从候选中定出领域术语，每个术语只给**一个**译名。术语表是强约束：标题、摘要、正文、图注、结论、表头必须用同一译名；全篇回填时逐处核对，不一致就改正。

### 第 4 步：逐段翻译（300–660 秒，模型请求主体）
输入 `segment_plan.json` + `terminology.json` + 已译段落；输出 `translation.md`、`evidence_map.json`。
- 每段携带**上文要点 + 该段相关术语**再译；跨页/跨栏接续处先拼成完整句再译，避免漏译/重复。
- 每段格式：
```
## seg-0001 · paper.pdf#p1#para1
**原文**：…
**译文**：…
**译法依据**：…
**存疑**：…（无则写“无”）
```
- 数字、单位、公式、图表编号、文献标记 `[n]` 与作者-年份、否定词、限定条件（only/unless/if/within/at least 等）逐字保留或等价转写，不臆改。
- 每译 5–10 段运行一次 `--verify`，改动追加进 `change_log`。

### 第 5 步：译文核验与回填（660–780 秒，可重复）
输入 `result.json`、`translation.md`、`terminology.json`、`evidence_map.json`；输出 `/app/work/check_report.json`。
```
python3 -B scripts/main.py --verify --output /app/output --work /app/work
```
自动检查：契约字段是否齐全且非空、术语表是否被全篇执行、证据映射是否存在。逐条处理 `failures`/`warnings`：能改就改，确实拿不准的写进 `uncertainty` 与译文"存疑"，绝不静默。

### 第 6 步：定稿（780–900 秒）
把双语对照、术语表、证据映射的路径/摘要回填到 `result.json` 对应字段，再运行：
```
python3 -B scripts/main.py --finalize --output /app/output --work /app/work
python3 -B scripts/main.py --verify --output /app/output --work /app/work
```
校验 JSON 合法、字段齐全、`status` 诚实（全部覆盖且核验通过才 `ok`，否则 `partial`/`insufficient_evidence`）。剩余时间只做增量改进，不重做；每次改动记 `change_log`。

## 5. 自检清单（交付前逐条勾选，对应评分维度）
- [ ] 实际效果：产出段落级双语对照，而非大意/改写；每段译文能指回原文段落+句子。
- [ ] 术语稳：标题/摘要/正文/图注/结论/表头同一术语同一译名；`terminology.json` 被真正执行。
- [ ] 段落全：段号与原文一一对应，不漏段、不重复、不错位；跨页/跨栏/跨章节接续完整。
- [ ] 关系准：指代对象、否定与限定、因果/让步、数字单位、公式与文献编号与原文一致。
- [ ] 可核验：每段有 `locator` + 逐字 `quote` + 译法依据；译不准处明确标注。
- [ ] 覆盖全：全文段落、图表题注与表头、公式与编号、文献引用标记、术语表条目均覆盖。
- [ ] 契约全：`result.json` 含 case_id + 全部 output_contract 字段 + status/sources/uncertainty/change_log，JSON 合法。
- [ ] 增益可验证：术语表是强约束并全篇回填；脚本无随机数、重复运行结果一致。
- [ ] 异常处理：空输入/坏 JSON/坏编码/缺文字层/扫描模糊/公式表格为图片/文献不可解析均有诚实标注。
- [ ] 不编造：缺材料写 `insufficient_evidence`；未报告写 `not_reported`；不伪造分数、运行记录或引用。

## 6. 降级策略
- 缺材料/无法读取：`status=insufficient_evidence`，`errors`/`degradations` 记原因，`uncertainty` 列缺口，退出码 0。
- 坏 JSON/坏编码：脚本按 utf-8-sig → utf-8 → gb18030 → 有损替换逐级降级，记录并跳过，继续处理其余材料。
- 无文字层/扫描模糊/公式表格为图片：调用 `ocr-tool`；仍不可读则标 `extraction_failed` 并建议人工，不猜数字。
- 参考文献无法解析：保留原文标记原样照抄，在 `uncertainty` 说明"未解析，仅保形"。
- 缺软件：如实写 `limitations`（如"无 OCR 可执行文件，需人工转录"），绝不虚构运行结果。
- 任何异常都不得让 `result.json` 缺失或损坏：先写骨架再做事，失败只降级 `status`。

## 7. 脚本与重复运行
- `scripts/main.py`：`--discover / --dump-text / --segment / --terms / --verify / --finalize`；`--help` 看全部参数。
- `scripts/lit_utils.py`：文本读取、分段、抽取、自检的纯标准库函数。
- 仅依赖 Python 3 标准库，无第三方依赖、无网络；最小自检：`python3 -B scripts/main.py --help`（退出码 0）。
- 详细格式与口径见 `references/translation-rules.md`。
