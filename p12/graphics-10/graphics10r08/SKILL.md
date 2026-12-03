---
name: figure-export-check
description: 科研绘图「规范导出与文件检查」。读取 case.json/task.md 与图件材料，用纯标准库逐字节解析 PNG/JPEG/PDF/SVG/TIFF/BMP/GIF/EPS 的实际参数（尺寸、DPI、色彩空间、字体、线宽），对照期刊导出规范逐项判定 pass/fail，best-effort 导出/转换到目标格式并对产物复检，产出 /app/output/result.json 并回填 output_contract 全部字段。适用：投稿前图件合规检查、格式转换、导出参数核验；不用于统计计算、海报美化或论文正文写作。
version: 2.0.0
---

# 科研绘图·规范导出与文件检查（figure-export-check）

## 1. 角色与何时使用

负责「来源图件 → 规范解析 → 二进制级检查 → 导出/转换 → 复检 → 合规报告」全链路。
判定成功不看美观，只看三点可检验标准：① 每条 pass/fail 都给出「要求 + 实际读取值
+ 判定」三要素，且实际值来自逐字节解析而非文件名或肉眼；② 导出产物真实存在、可
打开、可复检；③ result.json 回填 case 的 output_contract 全部字段并如实标注状态。

适用：图件投稿前检查（DPI/色彩空间/字体/尺寸/线宽）、格式转换（PDF↔PNG/SVG/TIFF）、
导出参数核验。不适用：统计数值计算与统计方法选择、海报美化、论文正文与文献综述。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`（必须回填）、
  可选的 `export_spec`（格式/dpi/色彩空间/字体/尺寸）。
- `/input/task.md`：题目总体要求与评分维度。
- 图件材料（PDF/PNG/SVG/TIFF/JPEG/BMP/GIF/EPS）与脚本/数据由 case.json 或
  `/input/` 下文件路径指定。

**必须先读实际文件内容，禁止仅凭文件名脑补 DPI、尺寸、色彩空间或字体。**
无固定文件名：扫描 `/input` 全部图件/脚本/数据文件，按扩展名识别。工作目录
`/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，含核心字段并**原样回填 output_contract 全部字段**：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "fig.pdf", "kind": "pdf"}],
  "export_files": [{"path": "fig.png", "format": "png", "tool": "rsvg-convert",
                    "ok": true, "status": "ok", "note": ""}],
  "file_checks": [{"file": "fig.png", "check": "dpi", "requirement": ">=300 dpi",
                   "actual": "300 dpi", "pass": true, "level": "info", "detail": ""}],
  "compliance": {"total": 6, "passed": 5, "failed": 0, "warnings": 1},
  "sources": [{"ref": "fig.png", "path": "/input/fig.png", "used_for": "图件检查"}],
  "editable_source_files": [],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "scaffold", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "finished_at": "ISO8601", "spec": {}}
}
```

- `file_checks` 每项四要素：`check`（dpi/color_space/font_embedding/font_type3/
  svg_no_base64）、`requirement`、`actual`（实际读取值）、`pass`。
- output_contract 出现的每个字段名必须出现在顶层；未计算的填 `null`（集合类填
  `[]`），不改名、不删未知键。数组为空须在 `uncertainty` 说明原因。
- 字段语义与检查规则见 `references/export-spec.md` 与 `references/contract-checklist.md`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) |
| 1 检查 | 3–7 min | ≤20 | 图件 → inspection.json + file_checks 增量 |
| 2 导出复检 | 7–12 min | ≤20 | spec → 导出文件 → 复检项 |
| 3 收尾 | 12–15 min | ≤16 | 中间产物 → 修复 → 终版 result.json(status) |

步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读不到输入也要先写 `status=partial/insufficient` 骨架。
2. **检查**：`python scripts/main.py inspect ...` 发现图件、解析 `output_contract` 与
   `export_spec`，逐字节解析实际参数并逐条比对，写 `/app/work/inspection.json`，
   增量更新 result.json 的 `file_checks`。
3. **导出**：`python scripts/main.py export ...` 按 spec 的 formats 导出/转换，写
   `/app/work/export_records.json`；同格式透传也记录工具与结果。
4. **收尾**：`python scripts/main.py finalize ...` 组装终版 result.json、对导出产物
   复检、判定 status、回填 output_contract。
5. **自检**：`python scripts/main.py validate --result /app/output/result.json
   --output-dir /app/output`；交付前 `python -B scripts/selftest.py`（退出码 0）。

## 5. 规范抽取与判定（本包侧重点）

- 从 case.json 的 `export_spec`/`spec`/`requirements` 与 task.md 文本抽取规范参数
  （formats/dpi_min/color_space/fonts_embedded/no_type3/target_size），未明示用
  `references/export-spec.md` 默认值并写入 `runtime.spec`。
- 二进制检查只依赖标准库：PNG 读 IHDR/pHYs/IDAT(CRC+解压)、JPEG 读 SOF/JFIF、
  PDF 读 %PDF/MediaBox/字体/色彩空间、SVG 读 XML/viewBox/base64、TIFF 读 IFD
  tags 256/257/258/259/262/282/283/296、BMP/GIF/EPS 读头部。
- 规范比对由同一 spec 驱动：`file_checks` 与 `export` 同源，改 dpi/格式后重跑即变。
- 不编造 DPI/色彩空间/字体结论；读不到就标「未知」并降级为 warn。

## 6. 自检清单（逐条可勾选，对应评分维度）

- [ ] 实际效果：走通全链；每项有要求+实际值+判定；与材料逐项一致；不臆造结论；
      覆盖格式/分辨率/色彩空间/字体/尺寸/线宽；可独立复核
- [ ] 使用增益：改 spec 重跑可重算；SVG 可编辑；change_log 如实记录
- [ ] 创新增益：规范抽取方法可说明（§5）；spec 驱动比对；validate 真实运行
- [ ] 可靠体验：3 分钟先落骨架；重复运行一致；空/坏输入降级；缺数据缺软件如实标注
- [ ] 生态贡献：说明/依赖/边界齐全；export-spec 规范可复用；沉淀检查经验不预写答案

完整逐条映射见 `references/contract-checklist.md`。

## 7. 降级与诚实标注

- 缺 case.json/无图件 → status=`insufficient_evidence`，uncertainty 说明缺口。
- 坏 JSON/坏编码/超大文件 → 记录到 errors/degradations，继续处理其余材料。
- 缺渲染器（rsvg-convert/inkscape/pdftoppm/gs/convert）→ 导出记 `not_attempted` +
  原因，保留源文件与检查结果，status=partial；检查能力不受影响。
- 缺 DPI 元数据/字体信息被压缩流隐藏 → actual=「未知/抽样检查」，不冒充完整。
- 所有 limitations 写入 uncertainty 与 change_log，不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用、缺失即降级）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py inspect --input /input --out /app/output --work /app/work`
- `python scripts/main.py export --input /input --out /app/output --work /app/work`
- `python scripts/main.py finalize --input /input --out /app/output --work /app/work`
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python -B scripts/selftest.py`
