# curve-recovery · 校准取点细则与确定性实现

## 1. 坐标轴校准

目标是建立 `data ↔ pixel` 的单调映射，每轴至少 2 个校准点。

1. 读图定位绘图区四角（x 轴基线、y 轴基线、左右上界）。
2. 沿轴读取**刻度数字**与对应像素位置：线性轴取两个相距远的刻度；对数轴取两个数量级刻度（如 1 与 100）。
3. 写 `calibration: [{data, pixel}]`，pixel 用 `[x_px, y_px]`。x 轴像素随 data 增大而增大；y 轴像素随 data 增大而减小（图像 y 向下）。
4. 若刻度是 OCR 读取，`basis="ocr"` 并在 `quote` 存识别原文，`pending_human` 里要求复核；无法确认的刻度写 `uncertainty`。

渲染用 `range` 与 `ticks` 决定坐标映射；`calibration` 作为可复核证据保留在 `content_map`/`evidence_map`，不参与绘制。

## 2. 系列取点

1. `survey` 确认图片路径与工具；PNG 直接 `show` 看尺寸，JPEG/PDF 先转 PNG。
2. 对每条系列确定一个**唯一颜色**（从图例取色，逐字记录 RGB）。
3. `probe --image plot.png --color '#RRGGBB' --tolerance 30` 返回匹配像素清单（按 y,x 排序）。
4. 过滤干扰：网格线（横/竖连续像素）、图例色块、坐标轴线段、文字笔画、标记填充。只保留曲线主干的像素。
5. 同一 x 处多条候选 y（噪声/粗细）取**中位数或中心线**；把像素坐标换算为 data 坐标，写 `points[]`。
6. 每个点保留 `pixel` 与 `source{source_id, locator:"px(x,y)", quote:"#RRGGBB", basis:"pixel"}`；若点来自刻度标注则 `basis="text"`、`quote` 为逐字文本。

## 3. 常见困难与对策

| 困难 | 对策 |
|---|---|
| 图例色与曲线色不完全一致 | 用 `probe` 以多个容差试取，选覆盖曲线主体者，并在 quote 记录实际取样色 |
| 多系列颜色相近 | 容差收紧（≤20），或按线型/标记区分后分别取样 |
| 网格线同色干扰 | 网格通常等间距且横平竖直，剔除连续长直线后取剩余散点 |
| 对数轴 | `scale:"log"`，`range` 用正数；≤0 的点不渲染并写 `uncertainty` |
| 曲线遮挡/断开 | 只恢复可见段，缺口写 `uncertainty`，不补插值编造 |

## 4. 像素证据规范

- `locator`：`px(x,y)`（像素点）或 `calib(x_axis,data 100→px 730)`（校准对）。
- `quote`：像素证据写逐字色值（如 `#1f77b4`）；刻度证据写逐字刻度文本（如 `"100"`）。
- `basis`：`pixel`（颜色）、`text`（可读文本）、`ocr`（OCR 识别需复核）。
- 每个 `data-evidence-id` 在 `evidence_map` 中有一条记录，`maps_to` 指向 SVG 元素 id。

## 5. 确定性实现要点

1. 渲染是 `curve_model.json` 的纯函数：不读 `datetime.now()`、不取随机数、不依赖文件系统顺序。
2. 坐标文本统一 `fmt_device`（3 位小数）；数据值用 `fmt`（整数不带小数点，浮点用 `repr`）。
3. `sort_model` 把每条曲线点按 `(x, y)` 升序排序；JSON 写入 `sort_keys=True`。
4. SVG/PNG/PDF/CSV 均为纯函数输出 → 同输入两次字节一致。
5. `result.json` 中 `runtime.started_at` 与 `change_log[*].time` 是唯一会变的运行时元数据；`content_sha256` 对其余内容取哈希，`selfcheck` 用 re-render 字节比对验证产物确定性。

## 6. 自检脚本覆盖

`scripts/selftest.py`（退出码 0 通过）验证四件事：

1. happy-path：合成案例 `init→check→build→selfcheck` 全链路，产物可解析、契约键齐全。
2. 确定性：连续两次 `build`，SVG/PNG/PDF/CSV 字节完全一致。
3. 空输入：`init` 退出码 0 且落盘合法 `result.json`。
4. 坏 JSON：`case.json` 损坏时退出码 0、落盘合法 `result.json` 并记录 `errors`。
