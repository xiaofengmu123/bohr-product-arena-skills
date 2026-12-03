# 输出契约与交付自检清单

## 1. result.json 字段语义

- `case_id`：案例标识，缺填 `unknown`。
- `status`：`complete`（全部完成且核验通过）/ `partial`（部分完成或降级）/
  `failed`（无法完成）。材料不足也可用 `insufficient_evidence`，但本赛道常规用
  `complete/partial/failed`，由 merge 阶段按实况设置。
- `primary_outputs`：主产物（当前版图，通常 `figure.svg`）。
- `editable_source_files`：可编辑源文件（分层、可改文本的 SVG）。
- `export_files`：导出件（PNG/PDF），含 `format / width_px / height_px / dpi /
  color_space / font_check / tool / note`；导出失败记 `ok:false + reason`，不得伪造文件。
- `figure_model` / `edit_plan` / `versions`：三份中间产物与版本保护的指针。
- `provenance`：图元→证据映射（`element → evidence_id → source_ref`）。
- `evidence_map`：证据清单，每条必含 `locator`（结构化定位）+ `quote`（逐字原文），
  缺任一 validate 报错。`status` 五态：`confirmed / inferred / pending_human /
  conflict / not_reported`。
- `sources`：来源文件及其 `locator / used_for`。
- `uncertainty`：每条 `item / reason / impact / mitigation`，用于如实记录缺口。
- `pending_human`：需人工确认项；`errors`：已识别的错误；`degradations`：降级项。
- `change_log`：`time / action / detail`，如实记录修改量与返工轮次。
- `runtime`：`started_at` 与 `case_keys`。

除上述字段外，必须**原样回填 case.json `output_contract` 声明的全部键**：缺值给
`null`/`[]`，不改名、不删未知键；无对应语义时在 `uncertainty` 说明待 Agent 补齐。

## 2. 交付前逐条勾选（对应评分维度）

### 实际效果（40）
- [ ] 走通「原图→建模→计划→局部修改→版本→导出」，不是套模板重画整图
- [ ] 每个实体、关系、方向、层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 图中不出现材料中不存在的标签/数值/时间点/单位；未请求内容逐项保持
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 版本链完整：原始版、修改版、manifest、change_log 齐全，可回滚
- [ ] provenance/evidence_map 每条能定位到来源，plan.json 每条可独立复核

### 使用增益（25）
- [ ] 改数据后能重跑（改 plan 重跑 apply；或改 model 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画（surgical patch 保持未触及字节）
- [ ] change_log 如实记录修改量与返工轮次

### 创新增益（15）
- [ ] figure_model.json / plan.json 中间表示真实落盘且可被 validate 校验
- [ ] before/after 最小 diff 驱动图例与图元修改（legend 与 entities 同源）
- [ ] 版本保护（哈希快照 + 回滚）真实运行，导出前合规检查真实运行

### 可靠体验（10）
- [ ] 按 SKILL.md 步骤可独立完成一次局部修改与回滚
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

### 生态贡献（10）
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 图元模型/编辑计划/版本清单规范可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

## 3. 降级决策表

| 场景 | 处置 |
|-|-|
| 缺 PDF 文本层 | pdftotext/pdftoppm 提取，sources 标注「OCR/位图识别，需人工复核」 |
| 缺字体 | 找替代并记录替换；无法嵌入则 `font_check="none"` 并写 uncertainty |
| 无 SVG 渲染器 | 保留 SVG 源文件，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF |
| 位图 PNG 无矢量文本层 | 不硬抠文字，标注重建区域交人工确认 |
| surgical patch 无法唯一定位 | 报错并写 uncertainty，改走 render 或标 pending_human，不盲改 |
| 材料缺失或矛盾 | 写 uncertainty；不确定实体不画或标「推测」，不编造标签/数值/单位 |
| 修改后非目标内容漂移 | 判本轮失败，保留上一版，不把新版提升为当前版 |

## 4. 复现命令（均以退出码 0 为通过）

```bash
python -B scripts/selftest.py
python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

重复运行同一输入两次，产物哈希应一致（确定性布局与快照）；哈希不一致应能在 change_log
定位原因。
