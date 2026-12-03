# 规范导出与文件检查规则（S06）

本文件定义「规范导出」的默认目标值、逐格式检查项与降级约定。case.json 的给定参数
优先于本文默认值；本文默认值仅在被 case 未指定时生效，且写入 result.json 的
uncertainty 说明「使用了默认值」。

## 1. 检查顺序（不可跳步）

每个导出件按固定顺序检查，前一项失败仍继续记录后一项，不因单项失败中断：

1. 文件存在且非空（字节数 > 0）。
2. 格式签名合法（PNG 八字节签名 / PDF `%PDF-` / JPEG `FF D8` / TIFF `II*` 或 `MM*` /
   SVG 可被 XML 解析）。
3. 物理尺寸（宽 × 高，像素或点）与实际读取一致，且 ≥ case 指定的最小尺寸。
4. 有效分辨率（DPI）≥ case 指定下限；未指定时位图 ≥ 300 dpi，矢量图记录点尺寸。
5. 色彩空间符合 case 指定（RGB/CMYK/Grayscale/Indexed）；未指定时位图优先 RGB。
6. 字体/文本：PDF 检查字体是否嵌入与是否有文本层；SVG 检查文本是否仍为可编辑
   `<text>`（未被转曲）；位图记 font_check=`rasterized`。
7. 内容非空白：PNG/JPEG 统计非背景像素（简单抽样），PDF 有绘图操作符或文本，
   SVG 有图形或文本节点。

每项读数写入 `file_checks[].readings`，目标写入 `file_checks[].targets`，不一致写
`issues`，一致写 `passed=true`。读数来源写入 evidence_map（locator + quote）。

## 2. 默认目标值（case 未指定时）

| 项 | 默认值 | 说明 |
|-|-|-|
| 位图 DPI 下限 | 300 | 位图（PNG/JPEG/TIFF）有效分辨率 |
| 色彩空间 | RGB | 投稿常用；CMYK 仅在 case 明确要求时使用 |
| 位图最小宽 | 1200 px | 不足时记 issue，不强行放大 |
| PDF 最小字号 | 5 pt | 文本层可读取时按 PDF 字号近似判断 |
| 文本可编辑 | 保留 | SVG 文字不得整段转曲；PDF 保留文本层 |
| 命名 | 见 case | 未指定时用源文件 basename + 格式后缀 |

## 3. 逐格式检查项与字节级读数来源

### 3.1 PNG

- 签名：文件头 8 字节 `89 50 4E 47 0D 0A 1A 0A`。
- 尺寸/位深/颜色类型：IHDR chunk 第 8–13 字节（宽、高、位深、color type）。
  color type：0=灰度、2=RGB、3=索引、4=灰度+α、6=RGBA。
- 分辨率：pHYs chunk，pixels_per_meter × 0.0254 = DPI；unit=1 才可换算，unit=0 记
  `dpi_unknown`。若 pHYs 缺失，读 tEXt 中 `dpi`/`pHYs` 键，仍无则 `dpi=null`。
- 色彩空间：sRGB chunk 存在 → `sRGB`；iCCP 存在 → 记录 profile name；否则按 color
  type 归为 Grayscale/RGB/Indexed/RGBA。色彩空间与 color type 同时记录。
- 元数据：tEXt/iTXt/zTXt 键值对按需抽取（software、date 等）。
- 内容非空：抽样中心 21×21 网格像素，非纯背景比例 < 0.5% 记 issue。

### 3.2 PDF

- 签名与版本：`%PDF-x.y`。
- 页数与页面尺寸：统计 `/Type /Page`（不匹配 `/Pages`），`/MediaBox [a b c d]` 求
  宽高（单位 pt，1 pt = 1/72 in）。多页时逐页记录。
- 字体：`/BaseFont /<name>` 全量收集；名字含 6 位十六进制前缀（如 `ABCDEF+`）视为
  子集嵌入；出现 `/FontFile`、`/FontFile2`、`/FontFile3` 视为有内嵌字体程序。
  综合为 `embedded` / `none` / `partial`。
- 文本层：存在 `BT`/`Tj`/`TJ` 或 `/ToUnicode` 视为有文本层。
- 可用时以 `pdffonts <file>`、`pdfinfo <file>`、`mutool info <file>` 复核，并把工具
  与版本写入 file_checks 与 runtime.tool_versions；工具缺失则只用标准库启发式，
  并写 uncertainty。

### 3.3 JPEG

- 签名：`FF D8`。扫描 SOF 段（C0/C1/C2/C3/C5/C6/C7/C9/CA/CB/CD/CE/CF）读宽高与
  精度。
- 分辨率：JFIF APP0（FF E0）的 density units（0=无、1=dpi、2=dpcm）与 X/Y density；
  EXIF 缺失时 `dpi=null`。
- 色彩空间：SOF 的 component 数与 JFIF 判断 Grayscale/RGB/CMYK。

### 3.4 TIFF

- 字节序：`II*\0` 或 `MM\0*`。解析 IFD，读 ImageWidth(256)、ImageLength(257)、
  BitsPerSample(258)、XResolution(282)、YResolution(283)、ResolutionUnit(296)、
  PhotometricInterpretation(262)。
- 分辨率单位 2=inch、3=cm；Photometric 2=RGB、0/1=灰度/黑白、5=CMYK。

### 3.5 SVG

- 根 `<svg>` 的 width/height/viewBox；缺尺寸时由 viewBox 推断。
- 文本：`<text>` 节点数量、font-family/font-size 集合；无 `<text>` 且含 `<path>`
  转曲记 `text_converted_to_path`。
- 图层：`<g>` 分组与 `id`；可编辑性 = 文本仍为 `<text>` 且图形未栅格化为
  `<image>`。

### 3.6 EPS

- 读 `%%BoundingBox: llx lly urx ury` 求尺寸（pt）；`%%Pages:`；字体引用
  `/BaseFont`。EPS 需后续转换时由外部工具（ghostscript）处理，无工具则记 failed。

## 4. 导出工具优先级与降级

SVG 源 → PDF/PNG：`rsvg-convert` → `inkscape` → `cairosvg`（经 `python -c`）→
`magick/convert`。PDF 源 → PNG：`pdftoppm` → `gs` → `mutool draw` → `magick/convert`。
PNG/JPEG 源：直接作为位图交付件（若 case 要 PDF 则尝试 `img2pdf`/ImageMagick 封装）。
每次导出记录 `tool`、`command`、`exit_code`、`stderr 摘要`；全部工具缺失时保留源
文件，export_files 记 `status=failed` + 原因，整体 status=partial，绝不伪造。

## 5. 诚实标注要求

- 无法判定（如 DPI 无 pHYs/JFIF 密度、字体无法确认）→ 对应字段 `null` 或 `unknown`，
  并在 uncertainty 说明「无法从字节判定，建议人工复核」。
- 位图原始分辨率 < 目标 → 记 issue `low_resolution`，不重采样冒充达标。
- 所有外部分析工具与版本写入 `runtime.tool_versions`；未调用到的工具不写「已用」。
