# 期刊规范导出与文件检查规则（export-spec）

本文件是「规范导出与文件检查」的判定依据。Skill 把这些规则转化为
`/app/output/result.json` 中 `file_checks` 的逐项 pass/fail；每条规则都
给出「要求 → 实际读取方式 → 判定」三要素，避免凭文件名或肉眼臆断。

## 1. 文件格式与适用图型

| 图型 | 首选格式 | 原因 |
|---|---|---|
| 数据图（线/柱/散点/箱线/热图） | PDF / SVG / EPS（矢量） | 无损缩放、文字可编辑 |
| 显微图 / 照片 / 凝胶图 | TIFF / PNG（位图） | 保真像素；TIFF 更利于印刷 |
| 组合图（照片 + 标注） | PDF / TIFF | 兼顾矢量和位图 |

数据图禁用有损 JPEG（细节丢失）；照片优先 TIFF、避免 JPEG 反复压缩。

## 2. 分辨率（DPI）

- 彩色照片：≥ 300 dpi；灰度照片：≥ 600 dpi；线稿/单色：≥ 600–1200 dpi。
- 组合图（照片 + 标注）：≥ 500–600 dpi。
- 有效分辨率 = 像素尺寸 ÷ 目标物理尺寸；**只内嵌像素尺寸、没有 DPI/物理尺寸
  元数据时，不能判「达标」，只能如实标注「未知」**。
- 判定读取：PNG `pHYs`、JPEG `JFIF APP0`、TIFF `XResolution/YResolution
  (tag 282/283)` + `ResolutionUnit (tag 296)`。

## 3. 色彩空间

- 数字阅读/在线出版：RGB 或 sRGB；避免用 CMYK（高饱和色在 RGB 下更鲜活）。
- 印刷出版要求 CMYK 时：图件应内嵌 CMYK；RGB 转 CMYK 会造成色偏，需在转换后
  复核并记录，不得静默替换。
- 判定读取：PDF 的 `/DeviceRGB`、`/DeviceCMYK`、`/ICCBased`；TIFF 的
  `PhotometricInterpretation (tag 262)`。

## 4. 字体

- 矢量图（PDF/EPS/SVG）必须嵌入字体；未嵌入的字体在他人设备上会被替换成
  Courier，导致字符错位或丢失。
- 标准字体优先：Helvetica / Arial / Times / Symbol；同一张图字体 ≤ 2 种。
- 禁止 Type 3 位图字体（缩放到大尺寸发虚）。
- 判定读取：PDF 的 `/BaseFont` 与 `/FontFile{,2,3}` 嵌入标记、`/Subtype /Type3`。
  压缩对象流（PDF 1.5+）可能藏起字体字典，此时标注「抽样检查，可能不完整」。

## 5. 尺寸与线宽

- 单栏约 3.5 in，双栏约 7.2 in（按期刊定）；排版后正文标签 7–9 pt、刻度
  6–8 pt、最小字 ≥ 6 pt。
- 印刷线宽 ≥ 0.3 pt（部分期刊 0.5–1.0 pt）；细于 0.3 pt 的「发丝线」可能漏印。
- SVG 不得内嵌 base64 位图（破坏矢量优势）；判定读取 `<image href="data:image/...">`。

## 6. 导出流程（顺序固定）

1. 先读 `/input/case.json` 与 `/input/task.md`，提取 `output_contract` 与
   `export_spec`（格式、dpi、色彩空间、字体、尺寸）。
2. 逐字节检查源图件（`scripts/main.py inspect`），形成事实表。
3. 按目标格式导出（`scripts/main.py export`）；同格式透传也要在 result.json 记录。
4. 对导出产物**复检**（`scripts/main.py finalize` 内含复检），不只看源文件。
5. 写 `result.json`，逐条填 `file_checks`、`compliance`、`uncertainty`。

## 7. 诚实降级（不编造）

- 缺 DPI 元数据 → `actual="未知"`，`level="warn"`，写入 `uncertainty`。
- 缺渲染器（rsvg-convert/inkscape/pdftoppm/gs/convert）→ 导出记
  `status="not_attempted"` + 原因，保留源文件与检查结果，`status=partial`。
- PDF 压缩流藏字体 → 标注「抽样检查」；不据此断言「已嵌入」或「未嵌入」。
- 检查是**事实报告**，不保证「符合某期刊」——期刊间规范不同，只对标
  case 中明示的 `export_spec`，未明示的用本文档默认值并在 `runtime.spec` 记录。
