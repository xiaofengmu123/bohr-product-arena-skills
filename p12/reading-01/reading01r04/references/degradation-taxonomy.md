# 降级分类与人工接管表（degradation-taxonomy）

本文件定义解析失败/材料不足时的降级处置，供 Agent 在阶段 1–2 按此判定并写进
`result.json` 的 `limitations` / `uncertainty`。原则：**诚实降级，不猜值补齐。**

## 1. 检测与处置对照表

| 症状 | 检测方法 | limitations 键 | 处置 |
|---|---|---|---|
| PDF 打不开 / 提示口令 | pdf-text-tool 报错 | `encrypted` | 不硬解；标 `handoff`，status=partial |
| 每页文字层为空、块数≈0 | pdf-text-tool 输出空 | `scanned` | 换 pdf-render-tool + ocr-tool；OCR 不可用则 `missing_software` |
| 表格是整块图片、无文本坐标 | 块内无数值文本 | `image_table` | 记录 `pN.tM` 与 `handoff`，不猜行列 |
| 提取出乱码 / 替换符 | 文本含 `�` 或符号率异常 | `garbled_font` | 保留原文片段 + 标注，不转写 |
| 文件 >2MB | bootstrap 扫描 | `skipped_files` | 跳过并记录，不硬读 |
| 输出被截断 / 页缺失 | 块覆盖页数 < 应有页数 | `truncated` | 标注缺失页区间 |
| case.json 缺失 / 坏 JSON | bootstrap 解析 | `missing_case_json` / `bad_json` | status=input_error，仍写合法骨架 |
| 无任何材料 | bootstrap 扫描 | `no_materials` | status=insufficient_evidence |

## 2. 判定阈值（可复现）

- 页眉区：块底 ≤ 页面高 12%；页脚区：块顶 ≥ 页面高 88%。
- 跨页重复文本：同一规范化文本在 ≥60% 页面出现 → 页眉/页脚/边注，与正文分离。
- 栏数检测：块中心最大水平空隙 > 页面宽 15% → 两栏。
- 低置信：`confidence < 0.8` → 记入 `uncertainty.low_confidence`。

## 3. 人工接管（pending_human）示例

- `{"locator": "p5.col1.b3", "reason": "公式上下标存疑，需对照原图"}` 
- `{"locator": "p7.t1", "reason": "合并单元格归属无法由坐标唯一确定"}`
- `{"locator": "p2", "reason": "扫描页 OCR 置信过低，建议人工校对"}`

## 4. 自检对照（运行后逐条勾选）

- [ ] 空输入目录 → 退出码 0，`status=insufficient_evidence`，列出缺口
- [ ] 坏 JSON / 缺 case.json → `status=input_error`，仍写合法 result.json
- [ ] 加密 / 扫描 / 图片表格 / 乱码字体 → 各自写 `limitations`，不猜
- [ ] 每项 `null` 契约字段都能在 `uncertainty`/`limitations` 找到依据
- [ ] `verify.py` 正式校验退出码 0，`--selftest` 全部 PASS
