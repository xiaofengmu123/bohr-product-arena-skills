# 降级与不确定性处理清单

本文件是 `SKILL.md` 第 7 节的实施细则。核心原则：**缺什么就明说什么，不编造、不反推、不填零、不冒充满分。**

## 1. 状态判定（status）

| 状态 | 含义 | 触发条件（示例） |
|---|---|---|
| `ok` | 全部完成且可复核 | 公式、变量表、推导、核验都齐全，无未报告项 |
| `partial` | 部分完成，明确缺口 | 公式已解析但个别单位未报告；文字层缺失用 OCR 补 |
| `insufficient_evidence` | 证据不足，无法完成 | 无公式表示（C02 分支）、无科研材料、关键对象缺失 |
| `input_error` | 输入异常 | case.json 坏 JSON、输入目录不存在 |

规则：
- 只要 `uncertainty.not_reported` 非空，状态不得为 `ok`（至少 `partial`）。
- `missing_formula_representation=true` 时，需要公式对象的推导/复算必须 `partial` 或 `insufficient_evidence`，不得 `ok`。
- 状态与 `limitations`/`degradations` 必须一致；verify 会对明显不一致给出 WARN。

## 2. limitations 编码（limitations[].code）

| code | 场景 | 处置 |
|---|---|---|
| `missing_formula_representation` | 无 MathML 公式节点 | 置 `uncertainty.missing_formula_representation=true`；不反推公式、不填 0 |
| `no_text_layer` | PDF 无文字层 | 用 pdf-render-tool + ocr-tool；OCR 不可用标 `missing_software` |
| `scanned` | 扫描件 | 同上；OCR 结果标 `source=ocr`、`low_confidence` |
| `encrypted` | 加密 PDF | 报告后停止该文件的解析 |
| `image_table` | 表格为图片 | 进 `pending_human`，不猜测单元格数值 |
| `garbled_font` | 乱码字体 | 记录位置，进 `pending_human` |
| `missing_unit` | 单位未报告 | 写入 `uncertainty.not_reported` |
| `ambiguous_symbol` | 符号严重歧义 | 写入 `uncertainty.low_confidence` 并列出候选解释 |
| `missing_software` | OCR/渲染等工具不可用 | 用可用部分，诚实降级 `partial` |

## 3. uncertainty 结构

```json
{
  "not_reported": [{"item": "eq5 的边界条件", "reason": "原文未给出"}],
  "conflicts": [{"items": ["eq3", "eq6"], "conflict": "两式对 a 的定义不一致", "resolution": "两项均保留并标 source_conflict"}],
  "low_confidence": [{"item": "OCR 识别的下标", "reason": "图像模糊"}],
  "unverifiable": [{"item": "eq7 数值核验", "reason": "缺原始数据"}],
  "missing_formula_representation": false
}
```

## 4. 反编造红线（本版重点）

以下行为一律禁止，违者视为诚实性失分：
1. **不得反推公式**：无 MathML 且 PDF 文字层无逐字公式时，不"补写"一个看起来合理的公式。
2. **不得填 0**：未知数值不写 0、不写占位常数、不写"假设为 0"来让计算成立。
3. **不得伪造运行记录**：未实际运行的 OCR/渲染/复算不写进 change_log；缺软件写 `missing_software`，不写"已运行"。
4. **不得把常识当原文**：单位/取值范围/定义若为常识补充，标 `common_knowledge`，不得伪装成 `source_defined`。
5. **不得静默择一**：来源冲突时两项都保留并标 `source_conflict`。
6. **不得冒充满分**：缺失、部分完成、有效低分如实呈现，不把 `partial`/`insufficient_evidence` 写成 `ok`。

## 5. 异常与人工接管

- `pending_human[]` 每项：`{item, locator, action}`，说明需要人工核对什么、为什么自动流程无法判定。
- `errors[]` 记录自动流程的失败（坏 JSON、写盘失败、解析错误），与 `degradations[]`（可继续的降级）区分。
- 写盘失败时保留最小合法产物（至少 `case_id + status + limitations`），不让进程崩溃、不留空产物。

## 6. 交付前降级自检

- [ ] 每个 `not_reported` 都有 `reason`，且确实在原文中查找过（有查找记录）。
- [ ] 每个 `common_knowledge` 都有明确标注，未冒充原文。
- [ ] 每个 `source_conflict` 都保留了冲突双方，未静默择一。
- [ ] 每个 `limitation` 都有对应处置，未"标了不做"。
- [ ] status 与 uncertainty/limitations 一致，verify 无 FAIL。
- [ ] 未出现"填 0"、"反推公式"、"伪造运行记录"等红线行为。
