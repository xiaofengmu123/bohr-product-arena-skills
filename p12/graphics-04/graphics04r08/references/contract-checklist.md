# 输出契约与自检清单

## 1. result.json 字段语义

| 字段 | 类型 | 语义与填写要求 |
|---|---|---|
| `case_id` | string | 案例标识；缺失填 `unknown` |
| `status` | string | `complete` / `partial` / `failed`（也接受 `ok` / `insufficient_evidence` / `input_error`） |
| `primary_outputs` | list | 主产物清单 `{"path","kind"}` |
| `editable_source_files` | list | 可编辑源文件 `{"path","kind","layers","editable_text","note"}` |
| `export_files` | list | 导出件 `{"path","format","status","width_px","height_px","dpi","tool","note"}`；导出失败也要记录 failed+reason |
| `provenance` | list | 图元/改动溯源 `{"element","kind","evidence_id","source_ref","mapping","version","confirmed"}` |
| `corrections` | list | 每处文字修正 before→after + rule + evidence_id |
| `bilingual_pairs` | list | 每个中英对照项 zh↔en + element + evidence_id |
| `evidence_map` | list | 证据 `{"id","claim_kind","claim","source_ref","locator","quote","status","basis","maps_to","notes"}`；**locator 与 quote 缺一即 validate 报错** |
| `checks` | list | 规则自检结果（来自 check 命令） |
| `sources` | list | 材料来源 `{"ref","path","locator","used_for"}` |
| `uncertainty` | list | 缺口/不确定性 `{"item","reason","impact","mitigation"}` |
| `pending_human` | list | 需人工复核项 |
| `errors` / `degradations` | list | 错误与降级记录 |
| `change_log` | list | `{"time","action","detail"}` 变更历史 |
| `runtime` | object | `{"started_at","contract_keys","contract_note"}` |

若 case.json 含 `output_contract`，其全部键必须原样回填：缺值给 `null` 或 `[]`，
不改名、不删未知键。`runtime.contract_keys` 记录回填的键名供 validate 核对。

## 2. 证据溯源五态

- `confirmed`：quote 直接支持 claim。
- `inferred`：合理推断，notes 写推理链。
- `pending_human`：需人工判定。
- `conflict`：两个来源不一致，两者都记录。
- `not_reported`：材料未记载，用于显式负向核验（如「无浓度」「无时间点」）。

SVG 图元建议带 `data-evidence-id` / `data-source-ref`，使图面与证据可机器复核。

## 3. 交付前自检（对应评分维度）

**实际效果**
- [ ] 走通「材料→盘点→修正→双语排版→导出」，不是套模板插画
- [ ] 每处修正 before→after 与来源一致，修正方向不反，不新增不存在的文字
- [ ] 图中无未修正错别字/错误单位/错误上下标，基因与缩写不被翻译
- [ ] 图题/图注/坐标轴中英对照齐全，中文在前、英文在后
- [ ] corrections / bilingual_pairs / evidence_map 每条可独立复核

**使用增益**
- [ ] 改 SVG 标签无需整图重画（文本层可编辑）
- [ ] 改 edit_log.json 重跑 merge 可更新溯源
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益**
- [ ] 文字盘点→规则检查脚本真实运行（`main.py extract` / `main.py check`）
- [ ] 双语规则以可复用清单沉淀（references/typesetting-rules.md）
- [ ] 导出前 check / validate 真实运行

**可靠体验**
- [ ] 按 SKILL.md 可独立完成一次出图
- [ ] 重复运行稳定（确定性盘点、确定性导出记录）
- [ ] 缺数据/缺渲染器/缺字体时如实标注，不编造

**生态贡献**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 规则清单/检查项/导出预设可复用
- [ ] 沉淀案例与经验（不预写正式答案）

## 4. 降级矩阵

| 场景 | 处置 |
|---|---|
| 栅格图无文本层 | pdftoppm/OCR，sources 标「OCR，需人工复核」 |
| 无文本层 PDF | pdftotext 失败时标 OCR 需求，不臆测 |
| 无渲染器 | 保留 SVG，export_files 记 failed+reason，status=partial |
| 缺字体 | 记录替换或 font_check="none"，写 uncertainty |
| 材料缺失/矛盾 | 写 uncertainty；不确定文字不写或标「推测」 |
| 空输入目录 | 退出 0，写合法 partial 结果，uncertainty 说明缺口 |

所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成。
