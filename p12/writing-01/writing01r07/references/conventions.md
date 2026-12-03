# 约定与 Schema（Conventions）

本文件定义 result.json、material_index.json 与证据标记的精确格式。脚本只做结构校验，不生成科研内容。

## 1. result.json（最终产物，必须可被 `json.load` 读取）

顶层键 = `case_id` + `output_contract` 全部字段 + 固定附加字段。

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`；两者都缺省时取文件名，再缺省用 `unknown`。
- `output_contract` 字段：以 case.json 的 `output_contract` 为准，**未知键不删、不改名**；值缺失时给 `null`（列表字段给 `[]`）。未定义 output_contract 时默认 `deliverable`、`fact_source_map`、`version_limits` 三项。
- 固定附加字段：
  - `status`：`complete | partial | insufficient_evidence | input_error | failed`，必须与实际完成度一致；
  - `sources`：数组，每条 `{claim_id, locator, quote, source_file, status, ref_key?}`，可逐条回溯；
  - `uncertainty`：数组，无法确认/冲突/缺失/待核项；
  - `pending_human`：数组，需要人工确认或补写项；
  - `errors` / `degradations`：运行错误与降级记录；
  - `change_log`：数组，每条 `{ts, step, note}`，从骨架到成稿每次改动留痕；
  - `runtime`：输入/输出/工作目录与时间戳等运行元信息。

主稿件写 `/app/output/manuscript.md`（可编辑 Markdown，保留层级、图注编号、引用格式）。要求 docx/xlsx/pptx 时另渲染真实 PDF/PNG 预览。

## 2. 证据标记（正文内）

- `[S:claim_id]`：事实来源标记，紧跟数值/单位/样本量/图注/结论；每个 `claim_id` 必须在 material_index 中有 `locator` + 逐字 `quote`。
- `[C:key]`：引用标记，紧跟在被支撑的论断之后；每个 `key` 必须在文末参考文献区定义，且真正支撑所在句（不装饰、不错配）。
- 缺项显式标注：`[缺失]`、`[待确认]`、`[冲突待确认]`、`[无法解析]`、`[待核]`。

## 3. material_index.json（工作区中间产物）

```json
{
  "case_id": "…",
  "input_summary": {"case_path": "…", "task_path": "…", "materials": [{"path": "…", "rel": "…", "size_bytes": 0, "status": "ok", "note": ""}]},
  "claims": [
    {"id": "S1", "text": "一句话结论", "locator": "materials/paper.md#p3",
     "quote": "材料原文字串", "source_file": "materials/paper.md",
     "claim_type": "number|fact|figure|conclusion|citation", "status": "ok|unconfirmed|conflict|missing"}
  ],
  "citations": [
    {"key": "smith2020", "authors": "…", "year": "…", "title": "…", "journal": "…",
     "volume": null, "issue": null, "pages": null, "doi": null, "note": ""}
  ],
  "conflicts": [{"topic": "…", "sources": ["…"], "note": "…"}],
  "gaps": [{"field": "…", "note": "…"}],
  "degradations": [{"path": "…", "reason": "…"}]
}
```

规则：

- `quote` 必须是材料原文字串；取不到时写 `[无法解析]`，禁止凭文件名/领域标签补造。
- `locator` 用 `相对路径#段落/行` 或页码，便于人工复核。
- 冲突不隐藏：同一指标两个来源不一致时并列记录并标 `[冲突待确认]`。

## 4. 引用最小可核格式（材料引文格式不识别时统一为）

```text
[C:key] 作者. 题目. 期刊 年份;卷(期):页. DOI
```

缺失字段写 `unknown`，禁止杜撰 DOI/卷期/页码。

## 5. 鲁棒性约束（本变体第一设计目标）

| 场景 | 处置 |
|-|-|
| 空输入目录 | 退出码 0，写 `insufficient_evidence`，列出缺口，不编造章节 |
| 坏 JSON / 坏编码 | 记录到 `errors`/`degradations`，继续处理其余材料，状态 `input_error`（或 `partial`） |
| 缺参数 | `--input/--output/--work` 缺省 `/input`、`/app/output`、`/app/work` |
| 单文件 >2MB | 截断读取前 2MB 并标注 `oversized`/`truncated`，不静默丢弃 |
| 写盘失败 | 原子写（临时文件 + replace），失败降级为最小合法产物并记录 `errors` |
| 重复运行 | 结果确定（固定字段顺序、无随机数）；bootstrap 幂等，不追加重复 change_log |

文本读取编码回退顺序：`utf-8-sig → utf-8 → gb18030 → latin-1`。

## 6. 最小调用示例（示意，非正式案例）

```bash
# 1) 前 3 分钟落盘骨架（空/坏输入也会写出合法 result.json）
python3 scripts/main.py init --input /input --output /app/output --work /app/work

# 2) Agent 在 Step 1 填充 /app/work/material_index.json，Step 2 写出稿件后校验
python3 scripts/main.py evidence --draft /app/output/manuscript.md \
    --index /app/work/material_index.json --work /app/work
python3 scripts/main.py check --draft /app/output/manuscript.md \
    --index /app/work/material_index.json --result /app/output/result.json --work /app/work

# 3) 合并报告并推进状态
python3 scripts/main.py merge --result /app/output/result.json --work /app/work

# 4) 提交前自检
python3 scripts/main.py selfcheck
python3 scripts/selftest.py
```

示意输出（`status` 与内容随真实案例变化，仅说明字段形态）：

```json
{
  "case_id": "case-xxx",
  "deliverable": "manuscript.md",
  "fact_source_map": null,
  "version_limits": null,
  "status": "partial",
  "sources": [],
  "uncertainty": [],
  "pending_human": [],
  "errors": [],
  "degradations": [],
  "change_log": [{"ts": "…", "step": "init", "note": "result skeleton bootstrapped; status=partial"}]
}
```

运行 `scripts/selftest.py` 即可在临时目录内复现空输入 / 坏 JSON / 正常全流程三种场景，退出码 0 表示通过。
