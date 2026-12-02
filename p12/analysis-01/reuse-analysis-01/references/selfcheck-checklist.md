# 自检与交付检查清单（sci-data-cleaning）

提交/结束前逐条核对；任何一条不满足都应先修复再交付。对应评分维度括号内标注。

## A. 自动自检（必跑，退出码 0）

```bash
cd /skills/weekly-skill
python scripts/main.py --phase selfcheck --output /app/output
```

期望输出 `selfcheck_ok: true`，且 checks 全部 `ok`。同时跑一次空目录与坏 JSON：

```bash
python scripts/main.py --phase full --input /empty --output /app/output/empty_test
python scripts/main.py --phase full --input /badjson --output /app/output/badjson_test
```

两者退出码均为 0，status 分别为 `insufficient_evidence` / `input_error` 或 `partial`，result.json 均合法。

## B. 结果契约（结果完整性/可复核性）

- [ ] `result.json` 存在且为合法 JSON；`case_id` 非空。
- [ ] `output_contract` 全部字段已回填，未知键未删除、未改名，缺值给 `null`/`[]`。
- [ ] `status` 诚实：`ok`/`partial`/`insufficient_evidence`/`input_error`。
- [ ] `sources`/`uncertainty`/`change_log` 均存在且非空（正常案例）。

## C. 实际效果（40 分维度）

- [ ] 数据字典、单位/QC 规则、工单均已打开并按内容执行，未按文件名臆测。
- [ ] 缺失/未检测/低于检出限/真值 0 四类分开，无插补、无静默改值、无删行。
- [ ] 异常值有物理上下界依据，保留/剔除/截帽理由成文并带 locator。
- [ ] 重复识别基于真实主键，保留策略明确，被剔除行有快照。
- [ ] 单位/编码转换无损耗或留映射表；摩尔单位标 `pending_human`。
- [ ] 报告数字与 cleaned_data.csv 逐字段一致（可重算核对）。
- [ ] 统计假设与图表选择有记录；不做总体推断。

## D. 可靠体验（10 分维度）

- [ ] 空表、全列缺失、编码乱码、单位不明、主键冲突、文件损坏、权限不足均识别并诚实记录，进程退出码 0。
- [ ] 同一输入两次运行，数据结果一致（仅时间戳等元数据可变）。
- [ ] partial 结果明确标注局限，不冒充完整。

## E. 生态贡献（10 分维度）

- [ ] SKILL.md 含用途、调用方式、输入输出契约、异常处理、自检。
- [ ] `scripts/` 为标准库可执行脚本，`references/` 讲清规则与清单。
- [ ] 规则表、缺失分类、单位换算表、报告模板可被他人复用。

## F. 禁止事项

- 不编造评测分数、运行结果、引用、DOI、数值。
- 不预写正式答案，不把脚本输出冒充人工判断。
- 不静默覆盖原始文件（清洗前保留快照）。
