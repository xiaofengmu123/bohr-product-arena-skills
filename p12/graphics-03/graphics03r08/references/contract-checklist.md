# 输出契约与检查清单（contract-checklist）

## 1. result.json 字段语义

| 字段 | 必填 | 语义 |
|-|-|-|
| `case_id` | 是 | 案例标识；缺失填 `unknown` |
| `status` | 是 | `complete` / `partial` / `failed` / `insufficient_evidence` / `input_error` |
| `primary_outputs` | 是 | 主产物路径列表，每项 `{"path","kind"}` |
| `editable_source_files` | 是 | 可编辑源文件，SVG 需 `layers:true`、`editable_text:true` |
| `export_files` | 是 | 导出件；失败条目必须 `status:"failed"` + `reason`，不伪造 |
| `provenance` | 是 | 图元↔证据互指，含 element/kind/evidence_id/source_ref/mapping/version/confirmed |
| `evidence_map` | 是 | 逐条结论的溯源，每条必须含 `locator` + 逐字 `quote` |
| `sources` | 是 | 来源材料，含 ref/locator/used_for |
| `uncertainty` | 是 | 缺失/矛盾/降级项，含 item/reason/impact/mitigation |
| `pending_human` | 是 | 需人工决断项，空数组也可 |
| `errors` / `degradations` | 是 | 运行错误与降级，不得静默省略 |
| `change_log` | 是 | 只追加，含 time/version/action/detail |
| `runtime` | 是 | started_at、case_keys、version |
| `versions` | 是 | 每版 figure_sha256 与 diff 摘要 |

`output_contract` 中的键必须**原样回填**：未知键给 `null` 或 `[]`，不改名、不删除。核心字段之上可增补，但不得少。

## 2. evidence_map 状态五态

- `confirmed`：quote 逐字支持 claim。
- `inferred`：合理推断，notes 必须写明推理依据。
- `pending_human`：材料不足以自动判定。
- `conflict`：两来源不一致，**两条都记录**并标 conflict。
- `not_reported`：材料未记载，用于显式负向核验（如「无浓度/无时间点」）。

## 3. 自检清单（逐条勾选）

**科学内容与格式保真**
- [ ] 走通「材料→图稿→导出」，非套模板插画
- [ ] 实体/关系/方向/层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 图中无材料不存在的基因名/浓度/时间点/单位
- [ ] 图例、配色、标记与数据表分类和数值逐项一致
- [ ] provenance/evidence_map 每条可定位到来源并独立复核

**局部修改能力**
- [ ] base+patch 只改目标元素，未触碰字节逐字保留
- [ ] 改 patch/spec 后重跑 render 可复现；输出可编辑 SVG
- [ ] change_log 如实记录人工修改量与返工轮次

**版本保护与可追溯**
- [ ] merge 后 version +1；version_history 快照存在且 manifest 有 sha256
- [ ] versions 含逐版 diff 摘要；回滚路径明确
- [ ] 文字→实体关系清单的抽取方法可说明

**可靠性与诚实降级**
- [ ] 可独立复现一次出图；重复运行结果稳定
- [ ] 空输入/坏 JSON/缺字体/缺渲染器不崩溃，如实标注
- [ ] `python -B scripts/selftest.py` 退出码 0

**可复用与生态贡献**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/patch 语法/导出预设可复用
- [ ] 提交根目录含 `GITHUB_URL.txt`（公开链接，5 分提交项）

## 4. 校验硬规则（validate 强制执行）

1. result.json 存在且为合法 JSON，`case_id` 非空，`status` 在允许集合内。
2. `output_contract` 全部键出现在 result.json 中。
3. `primary_outputs` / `editable_source_files` 产物存在且可打开（SVG 含 `<svg`，PNG 有合法 IHDR，PDF 以 `%PDF-` 开头）。
4. `export_files` 非 failed 条目必须真实存在且可打开。
5. `evidence_map` 每条含 `locator` 与 `quote` 字段；`provenance` 引用的 evidence_id 已登记（否则 warning）。
