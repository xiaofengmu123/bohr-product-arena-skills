# 交付清单与字段语义（contract-checklist）

交付前逐条核对；`scripts/main.py validate` 只做机器可判部分，本清单补人/Agent 复核。

## 1. result.json 顶层字段

| 字段 | 语义 | 缺失/为空时的要求 |
|-|-|-|
| case_id | 案例标识，缺失填 `unknown` | 必须存在 |
| status | `complete / partial / failed / insufficient_evidence / ok` | 诚实：只有产物齐全且 validate 通过才 `complete` |
| primary_outputs | 实际交付图稿路径（相对 /app/output） | 无产物给 `[]` 并在 uncertainty 说明 |
| figures | 每图 figure_id / source_ref / counts / preserve | 无图给 `[]` |
| asset_mapping | 可复用素材对应关系（path + schema） | 初版可为模板，收尾必须真实 |
| style_config | 可复用风格令牌（path + schema） | 同上 |
| figure_spec | 可重绘规格（path + schema） | 便于改 spec 重跑 render |
| evidence_map | 关键结论/图元的溯源条目 | 空则在 uncertainty 说明无证据来源 |
| sources | 输入来源清单与读取方式 | 含 OCR/视觉识别标注 |
| uncertainty | 所有不确定与 limitations | 不得静默省略 |
| pending_human | 需人工确认项 | 有则列出 |
| errors / degradations | 运行错误与降级记录 | 脚本写入，勿手改语义 |
| change_log | 关键动作的时间/动作/详情 | 至少含 scaffold 与 finalize |
| runtime | started_at / case_keys（output_contract 键） | 记录契约键便于核对回填 |

**契约回填**：case.json 的 `output_contract` 若是对象，其每个键都要出现在 result.json
顶层；缺值给 `null`/`[]`（按 spec 类型），不改名、不删未知键、不覆盖已有值。

## 2. evidence_map 条目硬约束

每项必须含 `locator`（结构化定位）与 `quote`（逐字原文），否则 validate 报错；
`status` 取 `confirmed / inferred / pending_human / conflict / not_reported`；
图像来源标 `basis=vision` 或 `basis=ocr`；冲突信息两条都记录，不隐藏。

## 3. 产物文件核对

- SVG：XML 可解析（`xml.etree.ElementTree.parse` 通过），含 `data-object-id` /
  `data-evidence-id`；可编辑分层。
- PNG：实际存在；若生图模型失败，不伪造，`primary_outputs` 记 failed+reason，
  status 降为 partial。
- style_config.json / asset_mapping.json / figure_spec.json：真实落盘于 /app/output，
  且能被 validate 打开。

## 4. 鲁棒性验收（本版重点）

| 场景 | 预期 |
|-|-|
| 空输入目录 | scaffold 写 insufficient_evidence，退出码 0 |
| 坏 JSON case.json | 记录 error，case_id=unknown，退出码 0 |
| 坏编码文本 | utf-8-sig→utf-8→gb18030→latin-1 回退，不崩溃 |
| 缺参数 | --input/--out/--work 缺省 /input /app/output /app/work |
| 超大文本文件（>2MB） | 读取拒绝并记录，不 OOM |
| 写盘失败 | 降级为最小合法产物并记录 error |
| 重复运行 | 同一输入结果确定（时间戳除外） |

自检入口：`python -B scripts/selftest.py`（退出码 0 为通过）；单命令帮助：
`python -B scripts/main.py --help`。

## 5. 收尾动作清单

1. scaffold 已在前 3 分钟落盘 partial 骨架。
2. inspect + init 已产出 inventory 与三份模板。
3. evidence_map / figure_spec / style_config / asset_mapping 已按实际材料填写。
4. PNG（生图模型）+ SVG（render）已实际产出且同风格。
5. finalize 已合并并写回 result.json。
6. validate 退出码 0；status 诚实；selftest 退出码 0。
