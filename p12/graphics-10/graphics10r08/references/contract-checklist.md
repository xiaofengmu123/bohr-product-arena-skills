# 输出契约与自检清单（contract-checklist）

## 1. result.json 契约

必含核心字段（无论 case 是否显式要求）：

- `case_id`：优先取 case.json 的 `case_id`/`id`/`challenge_id`，缺失填 `"unknown"`。
- `status`：`complete | partial | insufficient_evidence | input_error`。
- `primary_outputs`、`export_files`：实际交付物清单（路径 + 格式 + 工具 + 状态）。
- `file_checks`：每个图件解析出的实际参数（逐字节），以及每条规范比对项
  `{file, check, requirement, actual, pass, level, detail}`。
- `compliance`：`{total, passed, failed, warnings}` 汇总。
- `sources`、`editable_source_files`、`uncertainty`、`pending_human`、
  `errors`、`degradations`、`change_log`、`runtime`。

**output_contract 回填规则**：case.json 中 `output_contract` 出现的每个字段名
都必须出现在 result.json 顶层；未计算的键填 `null`（集合类字段填 `[]`），
**不改名、不删未知键、不静默省略**。数组为空时在 `uncertainty` 说明原因。

## 2. 评分维度 → 流程 → 自检项映射

| 评分维度 | 对应流程步骤 | 可勾选自检项 |
|---|---|---|
| 实际效果（40） | inspect→export→finalize 全链 | 见 §3 的 A1–A6 |
| 使用增益（25） | 改 spec 重跑 export；SVG 可编辑；change_log | 见 §3 的 B1–B3 |
| 创新增益（15） | 二进制级文件检查；数据驱动规范比对；validate 真跑 | 见 §3 的 C1–C3 |
| 可靠体验（10） | 骨架先行；确定性；异常可识别 | 见 §3 的 D1–D4 |
| 生态贡献（10） | 说明/依赖/边界；规范复用；案例沉淀 | 见 §3 的 E1–E3 |

## 3. 自检清单（逐条勾选）

### 实际效果（40）
- [ ] A1 走通「读材料 → 解析规范 → 二进制检查 → 导出 → 复检」，不是套模板
- [ ] A2 每个 pass/fail 都对应「要求 + 实际读取值 + 判定」三要素
- [ ] A3 图中实际 DPI/尺寸/色彩空间/字体与结果逐项一致，无误报
- [ ] A4 不出现材料中不存在的格式/DPI/色彩空间/字体结论
- [ ] A5 覆盖格式、分辨率、色彩空间、字体、尺寸、线宽等必要检查项
- [ ] A6 每条 file_checks 都能定位到具体图件与读取方式，可独立复核

### 使用增益（25）
- [ ] B1 改 `export_spec`（如 dpi 300→600）重跑 inspect/finalize 结果随之变化
- [ ] B2 输出可编辑 SVG（有则交付），改标签不整张重画
- [ ] B3 `change_log` 如实记录每阶段动作与时间，不伪造人工修改量

### 创新增益（15）
- [ ] C1 「文字描述 → 规范参数」的抽取方法可说明（见 SKILL.md §5）
- [ ] C2 规范比对由同一 spec 驱动（file_checks 与 export 同源，非散落硬编码）
- [ ] C3 `scripts/main.py validate` 真实运行且退出码 0（通过时）

### 可靠体验（10）
- [ ] D1 前 3 分钟先落盘 partial 骨架，中途异常不丢合法产物
- [ ] D2 同一输入重复运行结果一致（无随机种子问题，确定性解析）
- [ ] D3 空目录/坏 JSON/坏编码/超大文件均降级并记录，不崩溃
- [ ] D4 缺 DPI/缺字体/缺渲染器时如实标注，不编造参数与分数

### 生态贡献（10）
- [ ] E1 SKILL.md 说明角色、输入输出契约、依赖、边界、维护信息齐全
- [ ] E2 `references/export-spec.md` 的期刊规范与检查规则可复用
- [ ] E3 沉淀可分享的检查经验（检查器自包含，不预写正式答案）

## 4. 交付前硬性命令

```bash
python -B scripts/main.py --help          # 退出码 0
python -B scripts/selftest.py             # 退出码 0
```

在目标机（/input、/app/output、/app/work）重复运行：scaffold → inspect →
export → finalize → validate，确认 result.json 含全部契约字段且产物可解析。
