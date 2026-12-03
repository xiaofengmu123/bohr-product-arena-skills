# 契约与数据规范（contract-spec）

## 1. result.json 顶层布局

result.json 顶层 = 核心字段 + output_contract 回填字段 + 本包统一字段，全部平铺：

- 核心字段：`case_id`、`status`、`runtime`（先落值）。
- 契约字段：case.json `output_contract` 声明的每个字段名，逐字段对齐、原样回填。
- 统一字段：`primary_outputs`、`figures`、`asset_mapping`、`style_config`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`。
- 私有对照表：`_contract = {fields, shape, notes, added, missing_filled}`。

合并顺序：先核心字段，再契约字段（契约模板值原样保留），最后统一字段。若同名，契约定义优先、统一字段不覆盖，冲突记入 `_contract.notes` 与 change_log。

## 2. output_contract 归一化（core_impl.normalize_contract）

五种形态 → `(field_names, template, shape, notes)`：

| 契约形态 | 示例 | shape | 说明 |
|-|-|-|-|
| 字段名数组 | `["a","b"]` | list | 缺失字段给 `null` |
| 单字符串 | `"figures"` | string | 缺失给 `null` |
| 模板对象 | `{"a":[],"b":null}` | template | 模板值原样保留 |
| schema | `{"properties":{...},"required":[...]}` | schema | 取 properties 键，default 作种子 |
| 规格对象 | `{"a":{"type":"array"}}` | spec | 按 type 给 `null/[]/{}` |

缺失默认值规则：`array/list → []`、`object/dict/map → {}`、其余（string/number/boolean 或无声明）→ `null`。未知键不删、不改名。

## 3. status 语义

| 值 | 何时使用 |
|-|-|
| `complete` | 契约字段齐全、所有主产物存在、validate 无 error |
| `partial` | 已产出部分产物或骨架，仍有缺口/失败项 |
| `failed` | 关键步骤失败且无法产出有效图稿 |
| `insufficient_evidence` | 输入材料不足，无法抽取任何可靠对象/关系 |
| `ok` | 兼容值，非图稿类轻量任务 |
| `input_error` | case.json 不可读/不可解析 |

status 只写事实，不写预期；未完成的软件检查不得标记完成。

## 4. change_log 条目

每次改写 result.json 追加一条 `{time, action, detail, target?, status_before?, status_after?}`。`action` 至少覆盖七类：

`scaffold`（落骨架）、`contract_backfill`（契约回填）、`extract`（材料抽取登记）、`generate`（生图模型调用）、`render`（SVG 渲染）、`validate`（校验结果）、`finalize`（合并收尾）；修复/降级用 `fix`/`degrade`。detail 写清改动范围与数量，不写空话。

## 5. 三类配置与证据

- `style_config.json`：`{schema:"style-config/v1", palette, font, stroke, object_classes, prompt_style_block}`。object_classes 中同类唯一画法；prompt_style_block 是所有图共享的逐字风格块。
- `asset_mapping.json`：`{schema:"asset-mapping/v1", assets:[{asset_id, locator, quote, basis, description}], stage_mapping:[{figure_id, asset_ids}]}`。asset_id 是跨图引用素材的唯一键。
- `figure_spec.json`：`{schema:"figure-spec/v1", figures:[{figure_id, source_ref, objects, relations, labels, counts, preserve}]}`。objects 每项含 `id/class/label/x/y/w/h/evidence_id`。
- `evidence_map.json`：`{schema:"evidence-map/v1", evidence:[{id, claim_kind, claim, source_ref, locator, quote, status, basis, maps_to}]}`。`locator` 为结构化定位，`quote` 为逐字原文，两者缺一即校验失败；SVG 图元写 `data-object-id`/`data-evidence-id` 回指。

## 6. 确定性约束

- 布局、配色、提示词均为确定性展开（不依赖随机种子）；同一输入重复运行产物结构一致。
- 所有脚本只依赖标准库；路径相对 Skill 根目录；文本按 `utf-8-sig` 读取并容错 BOM/坏编码/坏 JSON。
- 单文本文件读取上限 2 MB，超限跳过并记录，避免内存失控。
