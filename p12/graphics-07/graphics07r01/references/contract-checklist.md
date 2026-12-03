# result.json 契约与自检清单（contract-checklist）

本文件定义 `/app/output/result.json` 的字段语义，以及交付前逐条核对的清单。
字段语义与 `scripts/core_impl.py` 的 `validate_result` / `merge_result` 一致。

## 1. result.json 必含字段

| 字段 | 类型 | 语义 |
|-|-|-|
| `case_id` | string | 案例标识；缺失填 `unknown` |
| `status` | string | `complete` / `partial` / `failed`，诚实判定 |
| `primary_outputs` | array | 主产物：`[{path,kind}]` |
| `editable_source_files` | array | 可编辑源：`[{path,kind,layers,editable_text,note}]` |
| `export_files` | array | 导出件：`[{path,format,width_px,height_px,dpi,color_space,font_check,tool,note}]` |
| `provenance` | array | 图元↔证据映射：`[{element,kind,evidence_id,source_ref,mapping,version,confirmed}]` |
| `evidence_map` | array | 逐条证据（见 §2） |
| `sources` | array | `[{ref,path,locator,used_for}]` |
| `uncertainty` / `pending_human` / `errors` / `degradations` | array | 缺数据、待人工、错误、降级，各为对象数组 |
| `change_log` | array | `[{time,action,detail}]`（ISO8601 时间戳） |
| `runtime` | object | `{started_at, case_keys}` |

**输出契约回填**：case.json 的 `output_contract` 全部键必须**原样**出现在
result.json 顶层，键名不改、顺序保留、未知值填 `null`/`[]`；缺契约字段时由
`scaffold` 补齐上述默认键。数组为空时须在 `uncertainty` 说明原因，不得静默省略。

## 2. evidence_map 条目结构（本包侧重点：证据溯源强化）

每条必须含：

| 字段 | 语义 |
|-|-|
| `id` | 唯一证据号（`ev_…`） |
| `claim_kind` | 结论类别：`entity` / `relation` / `calibration` / `scale_bar` / `image_header` / `channel` / `case_identity` / … |
| `claim` | 结论陈述 |
| `source_ref` | 来源文件引用名 |
| `locator` | **结构化定位**：JSON 键路径 `{file,key_path,anchor}` 或图像头 `{file,tag,anchor}` 或文本 `{file,section,anchor}`；派生量给 `{file,anchor:"formula",formula:"…"}` |
| `quote` | **逐字原文**（JSON 原始值 / 头部原始字段 / 文本原句）；缺任一者 `validate` 报错 |
| `status` | 五态：`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported` |
| `basis` | `metadata` / `image_header` / `text` / `ocr` / `calibration` |
| `maps_to` | 关联的图元/结果字段 id 列表 |
| `method` | **本包新增**：该结论的获取方式（如「递归查找标定键」「1-2-5×10ⁿ 取整」「解析 PNG IHDR」），使抽取方法可复核 |
| `notes` | 推理说明、冲突、OCR 提示等 |

状态语义：`confirmed`=quote 支持 claim；`inferred`=合理推断（notes 写推理）；
`pending_human`=需人工；`conflict`=两来源不一致（都记录）；`not_reported`=材料未记载
（用于显式负向核验「无浓度/无时间点/无标定」）。渲染器把 `evidence_id`/`source_ref`
写入 SVG 的 `data-evidence-id`/`data-source-ref`，图元与证据可机器复核。

## 3. 交付前自检（对应评分维度）

**实际效果**
- [ ] 走通「材料→组图→导出」，非套模板插画
- [ ] 每个通道、面板、合并方向、标尺与来源一致（通道不串色、标尺数值正确）
- [ ] 图中不出现材料中不存在的通道名/浓度/时间点/单位
- [ ] 图例、LUT、标尺与 case.json 标定逐项一致
- [ ] 覆盖面板字母、标尺、单位、图例等必要图面元素
- [ ] evidence_map 每条都有 locator + quote，可独立复核

**使用增益**
- [ ] 改标定/通道后能重绘（改 figure_spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录修改量与返工轮次

**创新增益**
- [ ] 图像→通道/标定的抽取方法可说明（evidence_map 的 `method`）
- [ ] 图例与面板同源（legend 与 panels 共用 LUT）
- [ ] 导出前 `validate` 真实运行

**可靠体验**
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺标定/缺字体/导出失败时如实标注，不编造

**生态贡献**
- [ ] 说明、依赖、路径、边界、维护信息齐全
- [ ] 比例尺规范/通道 LUT/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 4. 验收命令

```bash
python -B scripts/selftest.py                          # 退出码 0 为通过
python scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

`validate` 退出 0 且无 `errors`、`selftest` 退出 0，才可交付。
