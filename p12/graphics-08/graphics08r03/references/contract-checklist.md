# contract-checklist.md — 契约与交付检查清单

本清单供 agent 在「抽取→成图→收尾」各阶段逐条勾选，与评分维度一一对应。
任何一项不满足都必须在 `uncertainty` 或 `change_log` 中写明原因，不得静默。

## A. result.json 契约

- [ ] `case_id` 已从 case.json 读取，缺失填 `unknown`
- [ ] `status` 取值合法：complete / partial / failed / insufficient_evidence
- [ ] case.json 的 `output_contract` 全部字段已回填（缺失给 null/[]，不改名）
- [ ] `primary_outputs` / `figure_files` / `editable_source_files` / `export_files` 已写
- [ ] `sources` 列出实际读取的材料（path + used_for）
- [ ] `uncertainty` / `pending_human` / `errors` / `degradations` 非空时逐条有 reason
- [ ] `change_log` 记录 scaffold/extract/render/export/merge 关键动作
- [ ] `runtime.started_at` / `runtime.finished_at` / `runtime.contract_fields` 已写

## B. 证据溯源

- [ ] `evidence_map` 每条含 `id` / `claim_kind` / `claim` / `source_ref` / `locator` / `quote`
- [ ] 每条含 `status`（confirmed/inferred/pending_human/conflict/not_reported）
- [ ] 每个 series 有 `evidence_id`，与 evidence_map 双向互指（maps_to）
- [ ] 数值、误差、n、单位、误差线类型逐项可指回逐字 quote
- [ ] 冲突（两来源不一致）两条都记录并标 `conflict`

## C. 图面正确性

- [ ] 分组标签、计数、误差、n、单位与来源逐项一致
- [ ] 误差线类型（SD/SEM/95%CI）与来源一致，并在图注/图例写明
- [ ] 计数柱状图基线从 0 开始
- [ ] n≤10 时个体数据点可见
- [ ] 图中不出现材料中不存在的组名/数值/单位
- [ ] 图例项与 series 同源（改 spec 重跑 render 图例同步更新）

## D. 确定性与自检

- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 同输入两次 render 的 figure.svg 字节一致（无随机数、无时间戳进图面）
- [ ] result.json 去掉时间戳字段后内容一致
- [ ] `python -B scripts/main.py validate ...` 无 errors

## E. 降级与诚实

- [ ] PDF 无文本层 → 标 `ocr_needed`，sources 标「OCR 识别，需人工复核」
- [ ] 缺渲染器 → export_files 记 failed+reason，保留 SVG，不伪造 PNG/PDF
- [ ] 缺字体 → 记录替换或 font_check="none"
- [ ] 材料缺失/矛盾 → uncertainty 写明，不编造数值
- [ ] 不伪造评测分数与运行结果

## 交付前最终动作

```bash
python -B scripts/main.py --help
python -B scripts/selftest.py
```

两条命令均需退出码 0。selftest 覆盖空输入、坏 JSON 之外的正常路径；坏输入场景
由 SKILL.md §7 的降级策略与 validate 的报错机制兜底（见 main.py 顶层 try/except，
任何异常退出码 3 并写 errors，不崩溃）。
