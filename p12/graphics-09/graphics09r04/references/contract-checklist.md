# 输出契约与自检清单（contract-checklist）

本文件定义 `result.json` 契约、把题面五个评分维度映射为可勾选的机器/人工
检查项，并给出逐项自检命令。

## 1. result.json 契约

`scaffold` 读取 `/input/case.json` 的 `output_contract`（dict 键、list 键名或
`required_files` 三种形态皆兼容），**原样回填全部契约键**（未知键按启发式给
`null`/`[]`/`{}`/`0`），并增补本包扩展字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "partial | complete | failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "recovered_data_files": [
    {"path": "recovered_data.json", "kind": "json"},
    {"path": "recovered_data.csv", "kind": "csv"}
  ],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg",
                             "layers": true, "editable_text": true}],
  "export_files": [{"path": "figure.png", "format": "png", "status": "ok|failed",
                    "tool": "...", "reason": "..."}],
  "provenance": [{"element": "c1", "kind": "curve", "evidence_id": "ev_curve_c1",
                  "source_ref": "figure.png", "mapping": "...", "confirmed": true}],
  "evidence_map": [{"id": "ev_curve_c1", "claim_kind": "curve", "claim": "...",
                    "source_ref": "figure.png", "locator": {"bbox": [...]},
                    "quote": "...", "status": "confirmed", "basis": "pixel",
                    "maps_to": ["c1"], "notes": ""}],
  "sources": [{"ref": "figure.png", "path": "/input/figure.png",
               "used_for": "curve digitization"}],
  "uncertainty": [{"item": "...", "reason": "...", "impact": "...", "mitigation": "..."}],
  "limitations": [{"item": "...", "level": "confirmed|inferred|unknown|not_reported",
                   "evidence": "...", "impact": "..."}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "...", "detail": "..."}],
  "runtime": {"started_at": "ISO8601", "case_keys": [],
              "output_contract_keys": [], "required_files": []}
}
```

- `case_id` 缺失填 `unknown`；各空数组不得静默省略，`validate` 会在
  `status=complete` 且空数组时给 warning。
- `evidence_map` 每条必须含 `locator` 与 `quote`，缺任一 `validate` 报错。

## 2. 自检清单（对应评分维度）

### 实际效果（40）
- [ ] 走通「图片 → 标定 → 恢复数据 → 可编辑重绘 → 导出」，非套模板
- [ ] 坐标轴范围、标度（linear/log）、方向与源图一致，y 轴不倒置
- [ ] 恢复曲线与源图像素逐点对应，图例 label 逐字来自原图
- [ ] 图中不出现源图没有的曲线、轴范围、单位或刻度
- [ ] 每点含 ux/uy，标定残差与量化误差有据
- [ ] evidence_map/provenance 每条可定位到像素或图上文本，可独立复核

### 使用增益（25）
- [ ] 改 `digitize_spec.json` 重跑 render 即重绘，同 spec 字节一致
- [ ] 输出可编辑 SVG，改标签/曲线不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

### 创新增益（15）
- [ ] 视觉观察 → `digitize_spec.json` 的抽取方法可说明（digitizer-grammar）
- [ ] 逐点不确定性模型（量化 + 标定残差）真实计算
- [ ] validate 真实运行（evidence locator+quote、契约回填、产物一致性）

### 可靠体验（10）
- [ ] 按 SKILL.md 步骤可独立完成一次数字化
- [ ] 空输入/坏 JSON/坏图片/缺渲染器均受控降级不崩溃
- [ ] 缺数据/缺字体/导出失败如实标注，不编造

### 生态贡献（10）
- [ ] SKILL.md、digitizer-grammar、contract-checklist 与脚本齐全
- [ ] 标定/追踪/不确定性/降级规范可复用到其他曲线图
- [ ] 沉淀案例与经验，不预写正式答案

## 3. 自检命令

```bash
python -B scripts/main.py --help                       # 退出码 0
python -B scripts/selftest.py                          # 退出码 0 = ALL PASS
```

分步核验（真实运行）：

```bash
python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work
python -B scripts/main.py ingest   --input /input --out /app/output --work /app/work
python -B scripts/main.py calibrate --spec /app/work/digitize_spec.json --work /app/work --out /app/output
python -B scripts/main.py trace --spec /app/work/digitize_spec.json --image /input/figure.png --work /app/work --out /app/output
python -B scripts/main.py render --spec /app/work/digitize_spec.json --data /app/output/recovered_data.json --svg /app/output/figure.svg
python -B scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work
python -B scripts/main.py merge --result /app/output/result.json --spec /app/work/digitize_spec.json --data /app/output/recovered_data.json --calibration /app/work/calibration.json --work /app/work
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

三态核验：空输入目录（partial 骨架）、坏 JSON case.json（errors 记录）、缺
渲染器（export 记 failed + reason，status 保持 partial）。
