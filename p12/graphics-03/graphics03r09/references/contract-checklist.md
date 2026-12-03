# edit_spec、证据映射、版本链与交付检查（单文件合并）

本文件是 `SKILL.md` §3 输出契约的逐字段说明，也是 `validate` 与人工验收共同使用的
检查清单。目标：**输入可解析、输出可复核、失败可解释、重复运行一致**。

## 1. result.json 字段语义

| 字段 | 必填 | 语义 |
|-|-|-|
| `case_id` | 是 | 来自 case.json 的 `case_id`/`id`；缺失填 `unknown` |
| `status` | 是 | `complete`（有产物且无 errors）/ `partial`（有缺口）/ `failed`（有 errors 或无产物） |
| `primary_outputs` | 是 | 主交付物列表，每项 `{path, kind}`，路径相对 `/app/output/` |
| `editable_source_files` | 是 | 可编辑源文件，SVG 必须标 `editable_text: true`、`sha256` |
| `export_files` | 是 | 导出件，每项 `{path, format, tool, ok}`；失败也要记录 reason |
| `versions` | 是 | 版本链，每项 `{version_id, parent, role, path, sha256, diff?}`；与 manifest 同源 |
| `provenance` | 是 | 图元→证据映射，每项 `{element, kind, evidence_id, source_ref, mapping, version, confirmed}` |
| `evidence_map` | 是 | 证据清单，每条含 `id/locator/quote/status/basis/edit/maps_to` |
| `sources` | 是 | 材料来源，每项 `{ref, path, used_for}`；OCR 来源必须标注 |
| `uncertainty` | 是 | 不确定项，每项 `{item, reason, impact, mitigation}`；空数组要说明原因 |
| `pending_human` | 是 | 需人工裁决项；材料缺失/矛盾时填入，不静默 |
| `errors` / `degradations` | 是 | 错误与降级，真实记录 |
| `change_log` | 是 | 时间序改动，`{time, action, detail}`；每次编辑、返工都要追加 |
| `runtime` | 是 | `started_at`、`case_keys`、`output_contract`、`budget` |

**原样回填**：case.json 的 `output_contract` 每个键都要出现在 result.json 顶层，
值按类型给 `""`/`[]`/`{}`/`null`/`false`，不改名、不删未知键。原始契约留在
`runtime.output_contract` 供核对。

## 2. edit_spec.json（编辑规格）

```json
{
  "source": "input/fig2.svg",
  "source_ref": "fig2.svg",
  "output_name": "figure.svg",
  "edits": [
    {"op": "set_text", "element_id": "n1-label", "new": "GeneY", "evidence_id": "ev_001"},
    {"op": "replace_text", "element_id": "dose-label", "old": "50", "new": "75", "evidence_id": "ev_002"},
    {"op": "set_attr", "element_id": "n1-rect", "attr": "fill", "new": "#ff0000", "evidence_id": "ev_003"},
    {"op": "remove_element", "element_id": "stale-annotation", "evidence_id": "ev_004"}
  ]
}
```

| op | 作用 | 必填 |
|-|-|-|
| `set_text` | 整段替换元素文本内容 | `element_id`（或 `match_text`）+ `new` |
| `replace_text` | 在元素文本内替换子串 | `element_id`/`match_text` + `old` + `new` |
| `set_attr` | 改/追加元素属性（fill/stroke 等） | `element_id` + `attr` + `new` |
| `remove_element` | 删除元素（含同名嵌套） | `element_id` |

匹配规则：优先按 `element_id` 精确匹配；无 id 时按 `match_text` 匹配唯一叶子文本。
命中数 ≠1 时**报错不猜**。每条 edit 必须有 `evidence_id`，指向 evidence_map 中的
`id`，否则不写入 `data-evidence-id` 也不计入 provenance。

## 3. evidence_map.json（证据溯源，本包硬要求）

每条修改至少一条证据，结构与 `SKILL.md` §3 一致。关键点：

- `locator`：结构化定位（page/section/anchor）；`quote`：逐字原文，不得改写。
- `basis`：`text`（文本层）或 `ocr`（OCR）；后者必须在 sources 标「OCR，需人工复核」。
- `edit`（op + element_id + before/after）与 `maps_to`（被改图元 id）把结论落到具体
  图元改动，机器可复核；修改器把 `evidence_id` 写成 `data-evidence-id` 互指。
- `status` 五态：`confirmed`（quote 支持 claim）/ `inferred`（notes 写推理链）/
  `pending_human`（需人工）/ `conflict`（两来源不一致都记录）/ `not_reported`
  （材料未记载，用于显式负向核验）。
- 缺 `locator` 或 `quote` 时 `validate` 直接报错。

## 4. 连续版本保护协议

- `versions/manifest.json` 为 append-only 台账；v0 原图只写一次、永不覆盖。
- 每次 `edit` 追加 `vN`（parent=vN-1），记录 `path/sha256/diff`；result.json 的
  `versions` 与 manifest `items` 同源，不手写两份。
- 回滚：`rollback --version vN --name figure.svg` 把该版本复制回主产物并更新
  `current`；取 `versions/v0_original/<name>` 即原图。
- 漂移检测：同一输入重复 `edit` 应得同一 sha256；哈希变化说明非目标内容被改动。

## 5. 交付前检查（对照评分维度）

**实际效果（40）**
- [ ] 每个修改过的图元都能在 evidence_map 找到 locator + quote，可独立复核
- [ ] diff 只含目标改动行，未修改内容字节级保留（unified diff 人工可读）
- [ ] 改标签/数值/配色后重新解析通过，且无旧值残留
- [ ] 不出现材料外的标签/数值/时间点/单位；方向与层级不倒置

**使用增益（25）**
- [ ] 改 edit_spec 重跑 `edit` 得到一致结果（无随机布局）
- [ ] SVG 为可编辑文本源，标签可单独改不整张重画
- [ ] change_log 与 versions 覆盖全部改动与返工轮次

**创新增益（15）**
- [ ] 局部修改方法可说明：id 定位 → 跨度级最小替换 → 重新解析校验
- [ ] v0/vN + sha256 + diff 真实落盘，manifest append-only，可机器比对与回滚
- [ ] `validate` 真实运行并拦截缺 locator/quote、SVG 不可解析等硬错误

**可靠体验（10）**
- [ ] 空输入退出码 0 且写 `partial` 合法结果
- [ ] 坏 JSON/坏编码被捕获并记录到 errors/degradations，不崩溃
- [ ] 缺数据/缺字体/缺渲染器如实标注，不编造

**生态贡献（10）**
- [ ] SKILL.md 说明、依赖、路径、边界齐全；脚本相对路径可执行
- [ ] edit_spec/evidence_map/版本链规范可直接复用
- [ ] 不预写正式答案，不伪造评测分数

## 6. 最终 gate

```text
exit 0 条件（selftest 已覆盖）：
  1) scaffold 空输入写 partial 骨架；
  2) discover 清点出 SVG 图元清单；
  3) edit 只改目标图元并落盘 v0/v1 + sha256 + diff，链式追加 v2；
  4) rollback 可恢复指定版本；
  5) merge 后 result.json 顶层字段齐全、evidence 每条含 locator+quote；
  6) validate 退出码 0。
```
