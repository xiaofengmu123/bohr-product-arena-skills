# 运行时检查清单（对照评分维度）

每次运行按“读得准 / 提得全 / 讲得清 / 交得出”四问逐条核对；每问对应评分维度。

## A. 读得准（坐标轴与单位，对应“结果正确性”）

- [ ] 每根轴判定类型：`linear` / `log10` / `ln` / `dual`；双轴图左右/上下轴分别标。
- [ ] 刻度起点、步长（间隔）、末值记入 `axes[].ticks`，保留原始量级。
- [ ] 单位单独记录（`unit`），量级核对：不把 `mV` 当 `V`、不把 `10^-2` 当 `10^2`。
- [ ] 对数轴用 `calibrate.py --scale log10`，不按线性硬读。
- [ ] 每个轴标定至少 2 个刻度像素点，刻度残差（`tick_residual_rms`）写入 evidence。

## B. 提得全（元素还原，对应“结果完整性”）

- [ ] 曲线/系列：逐系列记录名称（图例原文）、颜色/线型、数据点与连接关系。
- [ ] 数据点：像素位置 + 标定后的数值 + 单位 + 精度（`significant_figures`）。
- [ ] 误差线：逐点记录像素跨度和换算后的数值范围，注明 ±SD / ±SEM / 95% CI（图中可见才写）。
- [ ] 峰位与峰强：光谱/谱图记录峰值位置与强度，区分“可读峰”与“肩峰/噪声”。
- [ ] 显著性标记：`* / ** / *** / n.s. / 字母标记` 逐字记录并关联到对应两组。
- [ ] 比例尺：像素长 + 标注长 + 单位，换算成实际尺寸。
- [ ] 子图编号：panel_label 逐字记录，系列/数据不得跨子图错配。
- [ ] 图注/图题：整段逐字摘录，作为子图与系列的关联依据。
- [ ] 非数据元素（网格线、图框、水印、页码）不当作数据。

## C. 讲得清（趋势与结论，对应“科学解释有图中证据”）

- [ ] 每条趋势/统计结论都指向具体 series/子图 locator。
- [ ] 三级断言标注：`direct`（图中直接可读）/ `inferred`（合理推断，写明依据）/
      `unknown`（无法确定，进 `pending_human`）。
- [ ] 不把 `inferred`、`unknown` 写成事实；不把两条曲线“相关”写成“因果”。

## D. 交得出（结构化交付，对应“结果可核验性”）

- [ ] 每个数值带单位、精度、误差范围；数据列可导出 CSV 且与 result.json 一致。
- [ ] 每条数值/结论有 locator + 逐字 quote（见 `locator-spec.md`）。
- [ ] 冲突来源两条都记录并标 `source_conflict`；缺口写 `not_reported`。

## E. 运行契约（对应“可靠体验”）

- [ ] 前 3 分钟已落盘 `status=partial` 骨架（`bootstrap.py` 已运行）。
- [ ] `result.json` 含 case_id、status、全部 output_contract 字段、sources、
      uncertainty、pending_human、change_log。
- [ ] 字段状态四态齐全：`reported / not_reported / source_conflict / extraction_failed`。
- [ ] 缺数据/缺软件如实写入 `limitations`，无编造。
- [ ] `python3 -B scripts/selftest.py --verify ...` 退出码 0。
- [ ] 空输入、坏 JSON、缺输入、超大文件各能降级为合法结果。
- [ ] 重复运行结果一致（确定性，无随机成分）。
