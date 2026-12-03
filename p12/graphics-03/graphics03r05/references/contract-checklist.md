# 输出契约核对清单（contract-checklist.md）

收尾前逐条核对，全部勾选才允许 status=complete；任何一项不满足即 status=partial，
并把原因写进 `uncertainty` / `degradations`。

## A. 契约回填（本题变体侧重点）

- [ ] 已读取 `/input/case.json` 并取出 `output_contract`（或 `output_schema`）
- [ ] result.json 包含 `output_contract` 的全部字段，缺值给 `null`/`[]`，未改名、未删键
- [ ] `case_id` 存在（缺失填 `unknown`）
- [ ] `status` 为 `complete | partial | failed` 之一，取值与真实完成度一致
- [ ] `sources`、`uncertainty`、`change_log` 三字段存在且为数组
- [ ] 空数组有说明（写在对应字段或 `uncertainty`，不静默省略）
- [ ] `runtime.output_contract` 保存了原契约，供 validate 逐字段核对

## B. 产物可打开、可复核

- [ ] `editable_source_files` 指向真实存在的 SVG，且能被 XML 解析
- [ ] v0 原件 `versions/original.svg` 存在，从未被覆盖
- [ ] 每个 `versions/figure.<version>.svg` 存在且可解析
- [ ] `patches/patch.<version>.json` 与 `change_log` 条目一一对应
- [ ] `export_files` 中 `ok=false` 的项已写 reason，未伪造 PNG/PDF
- [ ] PNG/PDF 确实由渲染器生成（工具、尺寸、dpi 与 SVG 一致）

## C. 局部修改正确性

- [ ] `diff.changed/added/removed` 只含被指令点名的图元
- [ ] `diff.unchanged` 计数与全图元数相符（未误伤未点名图元）
- [ ] 每个被改图元有 `evidence_map` 条目，且含 locator + 逐字 quote
- [ ] 标签/颜色/方向等修改与指令逐字一致
- [ ] 未出现材料中不存在的基因名/浓度/时间点/单位

## D. 版本保护完整性

- [ ] 每次修改都落一条 `change_log`，append-only，历史未被抹掉
- [ ] `change_log[].detail` 含 evidence_id / locator / quote / diff / files
- [ ] `provenance` 把被改图元映射到 evidence_id 与版本号
- [ ] 同名版本重跑结果一致（幂等），不会产生重复或缺失条目

## E. 自检与交付

- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] `python scripts/main.py validate --result ...` 无 error（warning 需说明）
- [ ] SKILL.md 步骤、脚本、相对路径三者一致，第三方可照做复现
- [ ] 未预写任何隐藏案例的正式答案或测试产物
