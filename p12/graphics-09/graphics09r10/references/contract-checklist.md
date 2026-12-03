# 输出契约与自检清单（contract-checklist）

## result.json 契约

`/app/output/result.json` 必须同时满足题目 `output_contract`（原样回填全部键）
与本包字段。示例：

```json
{
  "case_id": "challenge-xxx",
  "status": "complete",
  "primary_outputs": [{"path": "recovered_data.csv", "kind": "csv"},
                      {"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "recovered_data.csv", "kind": "csv", "editable": true,
     "note": "改数据后重跑 render 即可重绘"},
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 800, "height_px": 560,
     "dpi": 300, "color_space": "RGB", "tool": "rsvg-convert",
     "status": "ok", "note": ""}
  ],
  "calibration": {"x_axis": {"scale": "linear", "p0": 0, "p1": 100,
                              "v0": 0, "v1": 10, "label": "", "unit": ""},
                  "y_axis": {}},
  "series": [{"id": "s1", "label": "Control", "color": "#1f77b4",
              "marker": "o", "linestyle": "solid",
              "points": [{"x": 0.0, "y": 1.0, "u_x": 0.05, "u_y": 0.05}],
              "evidence": {"locator": "", "quote": "", "status": "confirmed"}}],
  "provenance": [{"element": "s1", "kind": "series", "evidence_id": "ev_s1",
                  "source_ref": "figure.png", "mapping": "label=Control",
                  "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_s1", "claim_kind": "series",
                    "claim": "曲线 s1", "source_ref": "figure.png",
                    "locator": "", "quote": "Control", "status": "confirmed",
                    "basis": "pixel_reading", "maps_to": ["s1"], "notes": ""}],
  "sources": [{"ref": "figure.png", "path": "/input/figure.png",
               "used_for": "曲线采样与标定"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "version": "1.0.0", "case_keys": []}
}
```

- `evidence_map` 每条必须有 `locator` 与 `quote`，缺一者 `validate` 报错。
- 空数组不得静默省略：没有证据就在 `evidence_map: []` 之外于 `uncertainty` 说明。
- `status` 合法值：`complete / partial / failed / insufficient_evidence /
  input_error / ok`。不伪造完成态。

## 自检清单（对应评分维度，逐条勾选）

**实际效果（数据恢复与重绘忠实度）**
- [ ] 每条曲线都从原图采样，没有套用模板数据或脑补数值
- [ ] 标定点取自已读到的轴刻度，线性/对数判定正确
- [ ] 曲线方向、形状、拐点与极值与原图一致，x/y 轴不倒置
- [ ] 图中不出现材料里没有的标签、单位、数值
- [ ] 图例、颜色、标记、线型与采样曲线的分类逐项一致
- [ ] 坐标轴标签、单位、刻度在重绘中保留
- [ ] 每个采样点/曲线可回溯到图像区域与读数（locator + quote）

**使用增益（可编辑、可复现）**
- [ ] 交付 CSV/JSON 可编辑数据，改动后重跑 `render` 能重绘
- [ ] 交付矢量 SVG，改标签/坐标轴文本不整张重画
- [ ] `change_log` 如实记录各阶段动作、返工与人工修改量

**创新增益（方法可说明、校验真实运行）**
- [ ] 标定模型（线性/对数映射 + 误差传播）在 digitization-protocol 中可说明
- [ ] 图例/曲线/坐标轴同源于 series，数据表驱动重绘
- [ ] `python -B scripts/selftest.py` 真实运行且退出码 0
- [ ] `validate` 真实运行，不是只写不校验

**可靠体验**
- [ ] 按 SKILL.md 步骤可独立完成一次「图 → 数据 → 重绘」
- [ ] 重复运行结果稳定（标定确定、布局确定、无随机性）
- [ ] 缺图像/缺刻度/无渲染器时如实标注，不编造数据与导出件

**生态贡献**
- [ ] 说明、依赖（仅标准库 + 外部渲染器）、路径、边界、维护信息齐全
- [ ] 标定 schema、CSV 列定义、SVG 图层约定可复用
- [ ] 沉淀可分享的协议与清单（digitization-protocol / 本清单）

## 交付前命令

```bash
python -B scripts/selftest.py          # 退出码 0
python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```
