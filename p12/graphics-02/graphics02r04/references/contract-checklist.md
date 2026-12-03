# 交付契约与检查清单（contract-checklist）

## 1. result.json 必须字段

| 字段 | 类型 | 说明 |
|-|-|-|
| case_id | string | 缺失填 `unknown` |
| status | enum | complete/partial/failed/insufficient_evidence/ok；诚实设置 |
| primary_outputs | list | 主产物对象 `{path, kind}` |
| figure_files | list | 交付图文件对象 |
| corrections | list | 箭头/关系校正记录（before/after/evidence_id/status） |
| layout_report | object | 重排度量（重叠/交叉/节点/边） |
| evidence_map | list | 每条含 locator + 逐字 quote |
| sources / uncertainty / pending_human / errors / degradations | list | 空数组必须在 uncertainty 说明原因 |
| change_log | list | `{time, action, detail}` |
| runtime | object | `{started_at, case_keys}` |

外加：**原样回填 case.json `output_contract` 的全部字段**（缺值 `null`/`[]`，不改名、
不删未知键）。校验键列表写入 `_contract_keys`，最终 `validate` 据此核对。

## 2. 提交前检查（逐条勾选）

- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] `python scripts/main.py --help` 退出码 0
- [ ] 空输入目录 → 退出码 0 且 status=insufficient_evidence
- [ ] 坏 JSON → 退出码 0 且记录到 errors
- [ ] 正常案例 → extract 检出 corrections → render 产出可解析 SVG → finalize 后
      status=complete → validate 退出码 0
- [ ] 缺 ground_truth → 写 uncertainty，不盲改箭头
- [ ] 无渲染器 → export_files 记 failed+reason，不伪造 PNG/PDF
- [ ] 文件数 5–8、总体积 60–140KB、main.py < 30KB、仅标准库

## 3. 与评分维度的映射

| 评分维度 | 检查点 |
|-|-|
| 实际效果 | 方向/类型逐边等于权威；节点与标签不篡改；图面元素齐全；证据可复核 |
| 使用增益 | 改 spec 重跑 render 可重绘；SVG 可编辑；change_log 如实 |
| 创新增益 | 解析→diff→重排方法；layout_report 量化；validate 真实运行 |
| 可靠体验 | 重复运行稳定；异常可识别；缺数据不编造 |
| 生态贡献 | 说明/依赖/边界齐全；箭头语义表/布局/导出链可复用 |

## 4. 不做什么

不预写正式案例答案；不生成统计数值图；不做海报/艺术美化；不写论文正文；
不虚构评测分数、运行结果、GitHub 链接、DOI、基因名或数值。
