# 科研图表解析自检清单（逐条可勾选）

本清单是 `scripts/selftest.py` 的人类可读版，供 Agent 在阶段 2/3 逐条核对；每条右侧标注其对应评分维度。结构校验交给脚本，语义核对靠逐条勾选。

## A. 结构完整性（result.json / 中间表示）

- [ ] `/app/output/result.json` 存在且为合法 JSON，非空产物。
- [ ] 含 `case_id`（字符串）、`status`（`ok|partial|insufficient_evidence|input_error`）、`artifacts`、`sources`、`uncertainty`、`pending_human`、`change_log`。
- [ ] `output_contract` 的**全部字段**原样出现在顶层，缺值给 `null`/`[]`，未知键不删、不改名。
- [ ] `manifest.json`、`plan.json`、`figure_model.json` 三个中间表示已落盘，且 result.json 的 `artifacts` 用相对路径指向实际存在的文件。
- [ ] `change_log` 每次落盘记一条（`at/stage/action/detail`），可回溯每一步改动。

## B. 读得准（坐标轴与单位）

- [ ] 轴类型判定：线性 / 对数 / 双轴逐轴记录，不把对数当线性。
- [ ] 刻度起点与间隔：至少两个刻度锚点（pixel + data）录入 `figure_model.json`，标定残差（max/rms）已由 `calibrate.py` 计算。
- [ ] 单位量级读对：`mV` 不写成 `V`、`µm` 不写成 `nm`、`nM` 不写成 `µM`；单位原文（OCR/图注）作为 quote 记录。
- [ ] 双轴（y1/y2）分别标定，系列明确归属到 y1 或 y2，不跨轴串值。
- [ ] 对数轴锚点 data > 0；负值/零值轴如实标 `unit_unknown`/`no_ticks`。

## C. 提得全（元素还原）

- [ ] 曲线/系列逐条列出，名称取图例逐字原文（`legend_ocr`），颜色/线型/符号与图内一致。
- [ ] 数据点：峰值、拐点、端点等关键点数字化，输出 CSV，每点含像素锚点 `.px:<x>,<y>`。
- [ ] 误差线：类型（SD/SE/CI/范围）与幅度、单位、位置全部记录；无法判读类型标 `uncertain`。
- [ ] 峰位/峰强（光谱）：峰位置、强度、单位逐峰记录，基线/噪声不入数据。
- [ ] 显著性标记：`*`/`**`/`***`/`ns`/p 值标记，配对关系（哪两组比较）明确。
- [ ] 比例尺（显微）：标尺长度、像素长度、换算单位，实际尺寸换算有计算式。
- [ ] 子图编号与图注：每个 panel 的编号/标题与图注逐字关联，不跨子图错配。
- [ ] 非数据元素（网格线、水印、箭头、装饰）不入数据点集合。

## D. 讲得清（结论与证据分级）

- [ ] 趋势与统计结论逐条区分三类：`direct`（图中直接可读）/ `inferred`（合理推断）/ `unknown`（无法确定）。
- [ ] 每条结论带 locator+quote；“合理推断”额外写明推断依据（如“端点连线外推”）。
- [ ] 统计比较（谁显著高于谁、n 值、检验方法）有图内证据，无证据不写结论。

## E. 交得出（结构化输出）

- [ ] 数值带单位、精度、误差范围；CSV 列有表头（x/y/unit/error 等）。
- [ ] 标定参数与残差公开（`calib_result.json` 或 figure_model.json 的 `calibration` 字段）。
- [ ] `report.md` 人类可读摘要与 `result.json` 字段一致，不含未落盘的“口头结论”。

## F. 可核验与诚实性

- [ ] 每个数值/结论可回到原图逐字片段（OCR 原文或“视觉读数 + 像素锚点”）。
- [ ] 冲突来源两项都记录并标 `source_conflict`，不静默择一。
- [ ] 字段状态四态齐全：`reported` / `not_reported` / `source_conflict` / `extraction_failed`。
- [ ] 未给像素的图表列入 `mentioned_but_absent` + `uncertainty.not_reported`，不构造。
- [ ] 缺软件/缺数据写 `limitations`，不伪造运行记录。

## G. 异常与稳定性

- [ ] 空输入、坏 JSON、缺 case.json 三场景均降级为合法 result.json（`selftest.py --full` 验证）。
- [ ] 单文件 >2MB 跳过并记录；坏编码容错解码并记 `degradations`。
- [ ] 写盘失败降级最小合法产物，进程不崩。
- [ ] 重复运行结果确定（固定排序、稳定键序；时间戳可 `--now` 注入）。
