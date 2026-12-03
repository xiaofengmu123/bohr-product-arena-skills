# result.json 契约字段语义与交付前检查清单

本文件是 `SKILL.md` §3 输出契约的逐字段说明，以及 `validate` 与人工验收共同使用的
检查清单。目标：**输入可解析、输出可复核、失败可解释、重复运行一致**。

## 1. 字段语义

| 字段 | 必填 | 语义 |
|-|-|-|
| `case_id` | 是 | 来自 case.json 的 `case_id`/`id`；缺失填 `unknown` |
| `status` | 是 | `complete`（有产物且无 errors）/ `partial`（有缺口）/ `failed`（有 errors 或无产物） |
| `primary_outputs` | 是 | 主交付物列表，每项 `{path, kind}`，路径相对 `/app/output/` |
| `editable_source_files` | 是 | 可编辑源文件，SVG 必须标 `editable_text: true`、`sha256`、修改说明 |
| `export_files` | 是 | 导出件，每项 `{path, format, tool, ok}`；失败也要记录 + reason |
| `versions` | 是 | 版本链，每项 `{version_id, parent, role, path, sha256, diff?}`；v0 永不覆盖 |
| `provenance` | 是 | 图元→证据映射，每项 `{element, kind, evidence_id, source_ref, mapping, version, confirmed}` |
| `evidence_map` | 是 | 证据清单，每条含 `id/locator/quote/status/basis/edit/maps_to` |
| `sources` | 是 | 材料来源，每项 `{ref, path, used_for}`；OCR 来源必须标注 |
| `uncertainty` | 是 | 不确定项，每项 `{item, reason, impact, mitigation}`；空数组要说明原因 |
| `pending_human` | 是 | 需人工裁决项；材料缺失/矛盾时填入，不静默 |
| `errors` / `degradations` | 是 | 错误与降级，真实记录 |
| `change_log` | 是 | 时间序改动，`{time, action, detail}`；每次编辑、返工都要追加 |
| `runtime` | 是 | `started_at`、`case_keys`、`budget` |

**原样回填**：case.json 的 `output_contract` 里的每个键都要出现在 result.json 顶层，
值按类型给 `""`/`[]`/`{}`/`null`/`false`，不改名、不删未知键。

## 2. evidence_map 五态

- `confirmed`：quote 逐字支持 claim，可直接改图。
- `inferred`：合理推断，notes 写推理链，图元建议标「推测」。
- `pending_human`：需人工裁决，暂停该处修改并写入 pending_human。
- `conflict`：两来源不一致，两个都记录，不隐藏。
- `not_reported`：材料未记载，用于显式负向核验「无浓度/无时间点」。

## 3. 交付前检查清单（对照评分维度）

**实际效果（40）**
- [ ] 每个修改过的图元都能在 evidence_map 找到 locator + quote，可独立复核
- [ ] diff 只含目标改动行，未修改部分字节级保留（unified diff 人工可读）
- [ ] 改标签/数值/配色后重新 `ET.parse` 通过，且无旧值残留
- [ ] 不出现材料外的基因名/浓度/时间点/单位；方向与层级不倒置

**使用增益（25）**
- [ ] 改 edit_spec 重跑 `edit` 得到一致结果（固定输入、无随机布局）
- [ ] SVG 为可编辑文本源，标签可单独改不重画
- [ ] change_log 与 versions 覆盖全部改动与返工轮次

**创新增益（15）**
- [ ] 局部修改方法可说明：id/文本定位 → 字节级最小替换 → 重新解析校验
- [ ] v0/v1 双份 + sha256 + diff 真实落盘，可机器比对
- [ ] `validate` 真实运行并拦截缺 locator/quote、SVG 不可解析等硬错误

**可靠体验（10）**
- [ ] 空输入退出码 0 且写 `partial/failed` 合法结果
- [ ] 坏 JSON/坏编码被捕获并记录到 errors/degradations，不崩溃
- [ ] 缺数据/缺字体/缺渲染器如实标注，不编造

**生态贡献（10）**
- [ ] SKILL.md 说明、依赖、路径、边界齐全；脚本相对路径可执行
- [ ] edit_spec/evidence_map/版本链规范可直接复用
- [ ] 不预写正式答案，不伪造评测分数

## 4. 最终 gate

```text
exit 0 条件（selftest 已覆盖）：
  1) scaffold 空输入写 partial 骨架；
  2) discover 清点出 SVG 图元清单；
  3) edit 只改目标图元并落盘 v0/v1 + sha256 + diff；
  4) merge 后 result.json 顶层字段齐全、evidence 每条含 locator+quote；
  5) validate 退出码 0。
```
