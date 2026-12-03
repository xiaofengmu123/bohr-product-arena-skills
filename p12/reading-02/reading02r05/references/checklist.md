# 检查清单、降级矩阵与最小调用示例（checklist）

## 1 交付前逐条自检（对照评分维度）

- [ ] `result.json` 合法 JSON，含 case_id、status、全部契约字段、sources、uncertainty、pending_human、change_log、contract 快照。
- [ ] 坐标轴类型（线性/对数/双轴）、刻度起点与间隔、单位量级已判别；mV 不读成 V、对数轴不读成线性轴。
- [ ] 曲线、数据点、误差线、峰位峰强、显著性标记、比例尺、子图编号完整还原，非数据元素未混入。
- [ ] 每个数值带单位、精度与误差范围；趋势与结论标注「直接可读/推断/无法确定」。
- [ ] 每条数值与结论有 locator + 逐字 quote；冲突来源都记录并标 source_conflict。
- [ ] 表格行列与单元格归属还原；多子图与图注/正文正确关联，不跨图错配。
- [ ] 字段四态齐全：reported / not_reported / source_conflict / extraction_failed。
- [ ] 未报告内容不编造；缺软件/缺像素通道写入 limitations，不伪造运行记录。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果。
- [ ] `bootstrap.py --help`、`calibrate.py selfcheck`、`selftest.py` 三处退出码 0。

## 2 降级矩阵

| 场景 | status | limitations 标注 | 处置 |
|---|---|---|---|
| 无 case.json | insufficient_evidence | `missing_case_json` | 缺省契约 `answer:null`，列缺口 |
| case.json 坏 JSON | input_error | — | 记 errors，仍写合法骨架 |
| 输入目录不存在 | insufficient_evidence | `missing_input_dir` | 写最小合法产物 |
| 无原图 | insufficient_evidence | `missing_image` | 不编造图元 |
| 无文字层/扫描件 | partial | `scanned` | OCR + 标注来源 |
| 图片型表格 | partial | `image_table` | 标注人工接管位置 |
| 无坐标刻度 | partial | `no_scale` | 只做定性描述，不伪造数值 |
| 图被裁剪/过曝/曲线重叠 | partial | `crop` / `overexposure` / `curve_overlap` | 标注可读部分与缺口 |
| 单位不明 | partial | `unit_unknown` | 数值不加单位，标注待核 |
| OCR/渲染不可用 | partial | `missing_software` | 用可用部分，诚实降级 |

## 3 最小调用示例（示意，非正式案例结果）

```bash
# 阶段 0：落盘骨架
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work

# 阶段 1：某线性 x 轴标定（像素 100 -> 0，像素 500 -> 10）
python3 -B scripts/calibrate.py calibrate --axis linear --points "100=0,500=10"

# 阶段 1：曲线数字化（x 线性、y 对数，像素点 120,340 与 350,180）
python3 -B scripts/calibrate.py digitize \
  --x-axis linear --x-points "100=0,500=10" \
  --y-axis log    --y-points "400=0.001,100=0.1" \
  --points "120,340;350,180" --out /app/work/series_a.csv

# 阶段 3：契约校验
python3 -B scripts/selftest.py --verify-contract \
  --case /input/case.json --result /app/output/result.json

# 交付前：完整自检（空输入/坏 JSON/缺输入/契约回环/键冲突）
python3 -B scripts/selftest.py
```

示意输出（标明为示例）：

```json
{
  "case_id": "example-0000",
  "status": "partial",
  "answer": "（示例占位，正式运行由 Agent 回填）",
  "sources": [],
  "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": [], "extraction_failed": []},
  "pending_human": [],
  "change_log": [{"ts": "2026-12-04T00:00:00+08:00", "action": "bootstrap_skeleton", "detail": "status=partial"}],
  "contract": {"answer": null}
}
```

## 4 维护说明

- 脚本只依赖 Python 标准库（>=3.8）；运行环境无 numpy 亦可用。
- 路径一律相对调用；重复运行的科学结果一致（确定性标定，无随机成分）。
- 修改契约口径时同步更新 `SKILL.md` 第 3 节与 `field_schema.md`，并重跑 `scripts/selftest.py`。
