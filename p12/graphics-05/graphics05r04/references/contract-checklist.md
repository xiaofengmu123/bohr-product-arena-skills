# 输出契约与自检清单（contract-checklist）

本文件说明 result.json 的字段语义、evidence_map 的强制字段，以及交付前逐条
自检如何映射到评分维度。validate 子命令与本清单逐项对应。

## 1. result.json 字段语义

| 字段 | 语义 | 空时要求 |
|---|---|---|
| `case_id` | 案例标识，缺失填 `unknown` | 必填非空 |
| `status` | complete / partial / failed / insufficient_evidence / input_error / ok | 必填 |
| `primary_outputs` | 主产物（path + kind） | 空数组且 uncertainty 说明 |
| `editable_source_files` | 可编辑源文件（SVG 分层、可编辑文本） | 同上 |
| `export_files` | 导出件（PNG/PDF，含 format/dpi/tool） | 导出失败写 status=failed+reason |
| `provenance` | 图元→证据映射（element/evidence_id/source_ref） | 空数组说明原因 |
| `evidence_map` | 证据条目，**每条必含 locator + 逐字 quote** | 空数组说明原因 |
| `sources` | 输入来源（ref/path/used_for） | 空数组说明原因 |
| `uncertainty` | 不确定性（item/reason/impact/mitigation） | 空数组说明原因 |
| `limitations` | 本包第一公民：显式局限/缺数据（含 evidence_status） | 空数组说明原因 |
| `pending_human` | 待人工决断项 | 空数组说明原因 |
| `errors` / `degradations` | 错误与降级 | 空数组说明原因 |
| `change_log` | 时间序操作记录 | 至少含 scaffold 一条 |
| `runtime` | started_at / case_keys | 必填 |
| `contract` | output_contract 原样副本（审计用） | 可缺省 |

## 2. evidence_map 条目强制字段

```json
{
  "id": "ev_001",
  "claim_kind": "peak|axis|unit|phase|pdf_card|legend|format",
  "claim": "一句话结论",
  "source_ref": "材料文件",
  "locator": {"page": 1, "anchor": "line 3 / 图左上角"},
  "quote": "逐字原文或数据行",
  "status": "confirmed|inferred|pending_human|conflict|not_reported",
  "basis": "text|data|image|ocr",
  "maps_to": ["图元 id"],
  "notes": ""
}
```

- `locator` 与 `quote` 缺任一者，validate 直接报错。
- `status=not_reported` 用于显式负向核验（例如「无浓度值」「无时间点」「未给卡号」），
  不得静默省略；`basis=ocr` 时 sources 标注「OCR 识别，需人工复核」。
- 冲突信息不隐藏：同一指标两来源不一致时两条都记录并标 `conflict`。

## 3. 交付前自检（对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→自查→修复出图」，不是套模板
- [ ] 每个峰位/轴单位/图例/卡号与来源一致（抑制≠激活、上游下游不倒置）
- [ ] 图中不出现材料中不存在的峰位、卡号、hkl、单位
- [ ] 图例项、配色、刻度与数据表逐项一致
- [ ] evidence_map 每条含 locator + 逐字 quote，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 figure_spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 自查规则可说明（xrd-checklist.md），四态判级落地
- [ ] limitations 是显式第一公民，缺数据不编造
- [ ] validate 真实运行，能捕获缺 locator/quote 与产物缺失

**可靠体验（10）**
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定产出（确定性 SVG、幂等 merge）
- [ ] 缺数据/缺渲染器/坏 JSON 时如实标注，不崩溃不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`，退出码 0 为通过。
