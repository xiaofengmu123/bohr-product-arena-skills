# 交付前核对清单（contract-checklist）

本清单对应 `SKILL.md` §5，交付前逐条勾选；`validate` 与 `selftest.py` 已把其中
可机器判定的条目固化为自动检查。

## A. result.json 契约（机器可检）

- [ ] 顶层含 `case_id`、`status`、`primary_outputs`、`sources`、`uncertainty`、`change_log`
- [ ] `case.json` 的 `output_contract` 每个键都已原样回填（`validate --case` 检查）
- [ ] `evidence_map` 每条含 `locator` 与逐字 `quote`（缺任一者 validate 报错）
- [ ] `status` 诚实：有 SVG + evidence + 成功 PNG 才 `complete`；导出失败为 `partial`；
      有 errors 为 `failed`
- [ ] `artifact_hashes` 记录 `figure.svg` 的 SHA-256，可独立校验完整性
- [ ] 空数组（uncertainty/pending_human/errors/degradations）不静默省略，写说明或留空并备注

## B. 图面正确性（人工核对）

- [ ] 每个 series 的 x/y 数据与来源列逐项一致（改数据后重跑 render 可重绘）
- [ ] 充放电曲线 x 为容量/时间、y 为电压；循环图 x 为循环数、左 y 容量、右 y 库仑效率
- [ ] 图例项与 series 同源、颜色/线型与数据分类一致；无材料中不存在的列名/单位
- [ ] 轴标签单位不重复（`(unit)` 已含于标签时不再追加）
- [ ] 子图编号、标题、轴标签、刻度、首末点标记齐全

## C. 确定性（本版侧重点，selftest 自动比）

- [ ] `SKILL_DETERMINISTIC=1 python -B scripts/selftest.py` 通过（退出码 0）
- [ ] 同一输入两次运行，`result.json`/`figure.svg`/`figure_spec.json` 逐字节一致
- [ ] 渲染无随机源；JSON 全部 `sort_keys=True`；刻度、配色、图例顺序稳定

## D. 降级与诚实标注

- [ ] PDF 无文本层 → OCR 且 sources 标「OCR 识别，需人工复核」
- [ ] 无渲染器 → 保留 SVG，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF
- [ ] 无可用字体 → font_check="none" 并写 uncertainty
- [ ] 材料缺失/矛盾 → uncertainty 说明，不确定系列不画或标「推测」

## E. 生态与可复用

- [ ] SKILL.md 说明、依赖（仅标准库）、路径、边界、维护信息齐全
- [ ] 调色板/图例/导出预设/列角色规则沉淀在 core.py 与 references，可复用
- [ ] 不预写正式答案；`GITHUB_URL.txt` 放提交目录根（若需）
