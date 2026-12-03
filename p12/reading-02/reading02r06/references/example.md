# 最小调用示例（合成数据，非正式案例）

> 本文件全部输入与输出均为**合成示例**，仅说明接口与完整调用流程，不冒充任何正式案例结果。

## 1. 目录约定

- Skill 根（含本 SKILL.md 与 `scripts/`）：`/skills/weekly-skill`
- 运行时输入：`/input/case.json` + `/input/task.md` + 材料（如 `/input/figures/kinetics.png`）
- 工作目录：`/app/work`；最终产物：`/app/output/`

## 2. 合成输入示例

`/input/case.json`：

```json
{
  "case_id": "demo-kinetics-001",
  "output_contract": {
    "axis_type": "x/y 轴类型与单位",
    "peak_values": "各时间点均值（带单位）",
    "trend": "趋势结论"
  }
}
```

`/input/task.md`：*解析给出的动力学曲线图，输出轴类型/单位、各时间点均值与趋势结论。*

## 3. 调用流程（与 SKILL.md 第 5 节一致）

```bash
# 阶段 0：骨架 + 中间表示
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work

# 阶段 1：视觉读图 + OCR + 标定（合成锚点示例）
# 假设测得 x 轴两个锚点 pixel/data：(100,0) -> 0 min，(1100,0) -> 10 min
cat > /app/work/calib_request.json <<'JSON'
{
  "image": {"width": 1200, "height": 900},
  "axes": {
    "x": {"type": "linear", "unit": "min",
          "anchors": [{"pixel": 100, "data": 0}, {"pixel": 1100, "data": 10}]},
    "y1": {"type": "linear", "unit": "mM",
           "anchors": [{"pixel": 800, "data": 0}, {"pixel": 100, "data": 2}]}
  },
  "points": [{"pixel": [600, 450], "label": "t5"}]
}
JSON
python3 -B scripts/calibrate.py --file /app/work/calib_request.json \
  --out /app/work/calib_result.json

# 阶段 3：自检
python3 -B scripts/selftest.py --input /input --output /app/output --work /app/work --full
```

## 4. 合成输出片段（示意，非正式结果）

`calibrate.py` 输出（合成）：

```json
{
  "axes": {
    "x": {"type": "linear", "unit": "min", "m": 0.01, "c": -1.0,
          "residual": {"max": 0.0, "rms": 0.0, "n_anchors": 2}},
    "y1": {"type": "linear", "unit": "mM", "m": 0.002857143, "c": -2.285714286,
           "residual": {"max": 0.0, "rms": 0.0, "n_anchors": 2}}
  },
  "points": [{"index": 0, "pixel": [600, 450], "label": "t5",
              "data": {"x": 5.0, "y1": 1.0}, "roundtrip_px": {"x": 600.0, "y1": 450.0},
              "residual_px": 0.0}]
}
```

`/app/output/result.json` 骨架（合成，阶段 0 后）：

```json
{
  "case_id": "demo-kinetics-001",
  "status": "partial",
  "axis_type": null,
  "peak_values": [],
  "trend": null,
  "artifacts": {"result": "result.json", "manifest": "manifest.json", "plan": "plan.json"},
  "sources": [],
  "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
  "pending_human": [],
  "change_log": [{"at": "2026-12-04T00:00:00+00:00", "stage": "bootstrap",
                  "action": "write_skeleton", "detail": "case_id=demo-kinetics-001 status=partial"}]
}
```

阶段 2 完成后（合成）：`axis_type` 填 `"x=linear(min), y=linear(mM)"`、`peak_values` 填带单位数值数组、`trend` 填带 `direct/inferred` 分级的结论，并同步填 `sources`（每项 locator+quote）、`figure_model.json` 与 `fig1.csv`。

## 5. 完整性约定

- `output_contract` 的三个键 `axis_type/peak_values/trend` 必须全部出现在 result.json 顶层；缺值阶段 0 给 `null`/`[]`，阶段 2 再填充。
- `sources` 中每个数值条目须含 `locator`（如 `fig1.panelA.axis:y1`）与逐字 `quote`（OCR 原文或“视觉读数 + 像素锚点”）。
- 本示例不含任何真实论文数据，正式案例由平台运行时提供。
