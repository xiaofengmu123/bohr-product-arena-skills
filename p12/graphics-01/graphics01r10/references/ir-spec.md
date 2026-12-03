# 中间表示与规则规范（figure-ir/v1）

本包与「spec 直接画 SVG」的写法不同：先由 Agent 从材料抽取一份**场景图 IR**，
再把提示词、可编辑 SVG、可复用配置全部从 IR 展开。IR 是唯一事实来源，校验先于
收尾，一致性可以程序化核对。

## 1. ir.json（场景图 IR）

```json
{
  "schema": "figure-ir/v1",
  "case_id": "<case.json 的 case_id>",
  "figures": [
    {
      "figure_id": "fig1",
      "source_ref": "<原图/材料相对路径>",
      "orientation": "horizontal|vertical|grid|radial|free",
      "preserve": ["逐条保留不变量：对象、标签、方向、版式方向、数量"],
      "objects": [
        {
          "object_id": "n1",
          "class": "receptor",
          "label": "受体A",
          "count": 1,
          "role": "node|edge|container|label|icon|group",
          "asset_id": "A1",
          "evidence_id": "ev_1"
        }
      ],
      "relations": [
        {"from": "n1", "to": "n2", "kind": "activates"}
      ]
    }
  ]
}
```

规则：

- 每个 figure 必须登记 `figure_id`、`source_ref`、`orientation`、`preserve`。
- 每个 object 必须登记 `object_id`、`class`、`label`、`count`（≥1 整数）；
  `asset_id` / `evidence_id` 尽量回填，缺了 verify 只告警不报错，但最终交付
  前必须补全溯源。
- 关系方向不可反：`from`/`to` 必须指向同一图内的 `object_id`。
- `count` 是**案例给定数量**，抽取时必须与材料逐项相等，不许脑补。

## 2. style_config.json（风格令牌，只定义一次）

```json
{
  "schema": "style-config/v1",
  "palette": {"background": "#ffffff", "ink": "#1a1a1a", "accent": "#2c6fbb"},
  "font": {"family": "system-ui,sans-serif", "size_px": 12, "title_size_px": 14},
  "line": {"width_px": 1.5, "arrow_style": "solid"},
  "tokens": {
    "receptor": {"shape": "circle", "color": "#dbeafe"},
    "kinase": {"shape": "rect", "color": "#dcfce7"}
  }
}
```

- `tokens` 里**每个 object class 只有一套** draw/icon/color/font；新增 class 只加
  一个 token，不整组重定义。
- 全系列共享同一份 style_config；单图确需差异时写入 result.json 的 change_log。

## 3. asset_mapping.json（素材对应关系）

```json
{
  "schema": "asset-mapping/v1",
  "assets": [
    {"asset_id": "A1", "locator": "materials/x.md#L1",
     "quote": "逐字原文", "description": "视觉说明"}
  ],
  "stage_mapping": [{"figure_id": "fig1", "asset_ids": ["A1"]}]
}
```

- 每个素材必须有 `asset_id` + `locator` + 逐字 `quote`。
- `stage_mapping` 记录「图稿 → 使用素材 id」，供增量替换时回收复用。

## 4. 提示词计划（prompts.json）

- 风格块由 style_config **确定性展开一次**，全系列字节一致，并记录
  `style_block_hash`。
- 内容块逐图展开（对象/标签/数量/关系方向/保留不变量/来源）。
- 每张图的完整提示词 = 风格块 + 内容块；`plan` 子命令把它们写进
  `prompts.json` 与 `prompt_<figure_id>.txt`，Agent 直接取用即可调用生图模型。

## 5. SVG 兜底与溯源

- `render` 由 IR 确定性产出可编辑 SVG，元素带 `data-object-id`、
  `data-class`、`data-evidence-id`、`data-instance`，可指回 evidence_map。
- SVG 是**内容安全的兜底**；PNG 由生图模型或外部光栅化产生，脚本不伪造 PNG。
- 生图失败时保留已产出 SVG，`primary_outputs` 如实记 failed+reason，不冒充完成。

## 6. 证据溯源（evidence_map）

每条必须含：

- `id`：唯一；`claim` / `claim_kind`；`source_ref`；
- `locator`：结构化定位（文件#行/页/锚点）；
- `quote`：逐字原文（缺任一者 verify 直接报错）；
- `status`：`confirmed|inferred|pending_human|conflict|not_reported`；
- `basis`：`vision|ocr|text|given|mixed`。

图片来源标 `vision` 或 `ocr`；冲突信息两个来源都记录并标 `conflict`；不虚构
引用、DOI、数值、浓度、时间点、单位。

## 7. 契约回填

- `output_contract` 用**结构保持的深拷贝**回填：dict 递归、list 置空、标量置
  null，不改名、不删未知键。
- finalize 用深合并把实际产物叠到契约骨架上：已知键填真实值，未知键保留默认，
  未填上的契约键写入 uncertainty 说明原因。
