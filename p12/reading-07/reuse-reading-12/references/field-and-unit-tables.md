# 字段字典、单位换算表与配置扩展

## 1. 规范字段（R-001 映射目标）

| 规范字段 | 含义 | 常见别名 |
|---|---|---|
| row_id | 行身份 | row_id / id / line / 行号 / 编号 |
| source | 来源文献 | source / paper / ref / pmid / doi / 文献 / 来源 |
| locator | 页码/段落/图表/字段定位 | locator / page / table / figure / 页码 / 段落 |
| entity | 物质/对象 | entity / substance / compound / drug / 物质 / 化合物 |
| metric | 指标 | metric / variable / parameter / 指标 / 变量 |
| value | 数值（原文） | value / result / number / 数值 / 结果 |
| unit | 单位（原文） | unit / units / 单位 |
| context | 条件/组别/处理 | context / condition / treatment / group / 条件 |
| method | 方法/技术 | method / assay / technique / 方法 / 检测 |
| tool | 抽取工具/版本 | tool / extractor / version / 工具 / 版本 |
| notes | 备注 | notes / comment / 备注 / 说明 |

未映射的列原样保留在 `rows_annotated.csv`（extra 字段），并逐列记入
`unmapped_fields` 与 R-012 变更记录，不静默丢弃。

## 2. 单位换算表（摘录，完整表见 scripts/lib.py 的 UNIT_TABLE）

规则：大小写敏感精确匹配优先；仅无歧义单位做大小写回退（`m/M`、`mm/mM`、`um/uM`、
`nm/nM`、`pm/pM`、`pa/pA` 除外）。复合单位按 `/` 拆分，分母支持数字系数
（`g/100mL` → `10 kg/m^3`）。温度用偏移公式；`%`、ppm、U、IU 因缺少上下文标记
`needs_context` 并进入 pending_human，不猜测质量/体积基准。

| 原单位 | 类别 | 换算系数 | SI 单位 |
|---|---|---|---|
| cm / mm / µm / nm | 长度 | 1e-2 / 1e-3 / 1e-6 / 1e-9 | m |
| g / mg / µg / ng / Da / kDa | 质量 | 1e-3 / 1e-6 / 1e-9 / 1e-12 / 1.6605e-27 / 1.6605e-24 | kg |
| L / mL / µL | 体积 | 1e-3 / 1e-6 / 1e-9 | m³ |
| min / h / day | 时间 | 60 / 3600 / 86400 | s |
| mol / mmol / µmol | 物质的量 | 1 / 1e-3 / 1e-6 | mol |
| M / mM / µM | 浓度 | 1000 / 1 / 1e-3 | mol/m³ |
| g/L / mg/mL / mg/dL / µg/mL | 浓度 | 1 / 1 / 1e-2 / 1e-3 | kg/m³ |
| mg/kg / µg/kg | 质量比 | 1e-6 / 1e-9 | kg/kg |
| kPa / mmHg / atm / bar | 压强 | 1e3 / 133.322 / 101325 / 1e5 | Pa |
| J / kJ / kcal / eV | 能量 | 1 / 1e3 / 4184 / 1.602e-19 | J |
| W / mW | 功率 | 1 / 1e-3 | W |
| Hz / kHz / MHz | 频率 | 1 / 1e3 / 1e6 | Hz |
| °C / °F | 温度 | x+273.15 / (x−32)·5/9+273.15 | K |

数值不识别、单位不识别、`%`/ppm/U/IU 等需要上下文的单位，一律保留原值并写入
`pending_human`，**不编造换算**。

## 3. 用配置扩展规则（无需改脚本）

在输入目录放置 `cleaning_config.json`，脚本自动加载并合并：

```json
{
  "entity_synonyms": { "sodium chloride": ["nacl", "sodium chloride"] },
  "metric_synonyms": { "half-life": ["half life", "t1/2"] },
  "field_aliases":   { "entity": ["compound_name"] },
  "units":           { "mu": ["length", 1e-6, "m", "custom micron"] },
  "allowed_ranges":  { "purity": [0, 100] }
}
```

- `entity_synonyms` / `metric_synonyms`：规范名 → 别名列表；合并动作会记入 R-005/R-006。
- `field_aliases`：规范字段 → 追加别名列表。
- `units`：`token → [类别, 系数, SI 符号, 备注]`；覆盖或新增单位。
- `allowed_ranges`：规范指标 → `[下限, 上限]`，用于 R-010 越界判定。

所有覆盖项都会体现在 `change_log` 的 `rule_id` 与 `formula` 中，保证可复核。
