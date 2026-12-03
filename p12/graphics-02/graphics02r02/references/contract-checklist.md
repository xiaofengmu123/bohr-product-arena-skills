# 输出契约与收尾检查清单（contract-checklist）

提交/交付前逐条勾选。脚本与字段一一对应，可独立复核。

## 1. result.json 字段检查

- [ ] `case_id`：来自 `/input/case.json`；缺失填 `"unknown"`，不得留空。
- [ ] `status`：取 `complete|partial|failed|insufficient_evidence|input_error` 之一，取值诚实。
- [ ] 题目 `output_contract` 的全部键已原样回填（缺值给 `null`/`[]`，不改名、不删未知键）。
- [ ] `primary_outputs`：至少含主 SVG 文件路径。
- [ ] `editable_source_files`：含可编辑 SVG（layers/editable_text 说明）。
- [ ] `export_files`：每条含 format/尺寸/状态；失败条带 `reason`，**不得伪造 ok**。
- [ ] `evidence_map`：每条含 `locator` + 逐字 `quote` + `status`（confirmed/inferred/pending_human/conflict/not_reported）。
- [ ] `provenance`：每个图元（node/edge）都有来源与映射。
- [ ] `sources`：列出实际读取的材料文件与用途。
- [ ] `uncertainty`：所有缺口/推断/冲突如实写入；空数组要说明原因。
- [ ] `pending_human`：需人工确认的项（OCR 结果、模糊关系）在此列出。
- [ ] `change_log`：记录 scaffold/extract/render/export/merge 各步与人工修改量、返工轮次。
- [ ] `runtime`：含 started_at、stages（阶段时间戳）、case_keys。

## 2. 时间预算与早落盘检查（本包侧重点）

- [ ] 总预算 900 秒、64 次模型请求；阶段预算 scaffold ≤8 / extract ≤20 / render ≤20 / 收尾 ≤16。
- [ ] **前 3 分钟内已运行 `scaffold` 并落盘 status=partial 的 result.json**。
- [ ] 每阶段后 `/app/work/state.json` 有对应时间戳（`scripts/main.py state` 可打印）。
- [ ] 中断可续跑：extract/render/export/merge 各自幂等，重跑不覆盖已写产物以外的数据。

## 3. 产物检查

- [ ] SVG 可被 XML 解析（validate 已检查）。
- [ ] 箭头方向/类型与真值一致；重排后布局符合层次规则。
- [ ] PNG 存在且为 PNG 魔数；PDF 存在且 `%PDF-` 开头（若渲染器可用）。
- [ ] 缺渲染器时 export_files 记 `failed+reason`，SVG 源文件仍保留。

## 4. 自检运行

```bash
python -B scripts/main.py --help          # 退出码 0
python -B scripts/selftest.py             # 退出码 0 = 通过
```

`selftest.py` 构造合成案例（方向倒置 + 类型错误），跑完整管线并断言：scaffold 早落盘、
extract 解析出边并产生校正、render 后方向/类型正确、export 诚实、validate 无硬错误、merge 契约齐全。
空输入、坏 JSON、缺渲染器三种异常场景也应在本地各跑一次，确认不崩溃且如实标注。

## 5. 依赖、边界与维护

- 运行依赖：Python 3.8+（仅标准库）。外部渲染器（可选）：rsvg-convert → inkscape → cairosvg → magick。
- 边界：只做关系图箭头校正与版面重排；不做统计计算、海报美化、论文正文。
- 单文件大小上限建议 2MB，超限跳过并记录到 degradations；材料路径以 case.json 为准。
- 维护：修改图面规则时同步更新 `references/figure-grammar.md`；新增字段时同步 `make_skeleton` 与 `validate_result`。
