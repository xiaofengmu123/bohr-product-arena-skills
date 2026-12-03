# 输出契约与自检清单

## 1. result.json 字段语义

必须产出 `/app/output/result.json`。基础字段如下，同时**原样回填** case.json 中
`output_contract` 声明的全部字段（未知字段给 `null`，不改名、不删除）。

```json
{
  "case_id": "case 标识，缺失填 unknown",
  "status": "complete | partial | failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "status": "ok|failed",
     "width_px": 1600, "height_px": 1000, "dpi": 300, "color_space": "RGB",
     "font_check": "rasterized", "tool": "rsvg-convert", "note": ""}
  ],
  "provenance": [{"element": "e003", "kind": "relation", "evidence_id": "ev_005",
                  "source_ref": "material.md", "mapping": "...", "confirmed": true}],
  "evidence_map": [{"id": "ev_005", "claim_kind": "relation", "claim": "...",
                    "source_ref": "material.md", "locator": {"anchor": "para 1"},
                    "quote": "逐字原文", "status": "confirmed", "basis": "text",
                    "maps_to": ["e003"]}],
  "sources": [{"ref": "material.md", "path": "/input/material.md",
               "used_for": ["relation"]}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "contract_fields": []}
}
```

- `status` 诚实：有图元且无致命错误 → `complete`；仅缺导出工具 → `partial` 并在
  `export_files` 记 `failed`+原因；材料不足以成图 → `failed`（或 `partial` 加说明）。
- 空数组不允许静默省略：必须在对应字段或 `uncertainty` 说明原因。
- 证据五态：`confirmed` / `inferred` / `pending_human` / `conflict` /
  `not_reported`。

## 2. 逐条可勾选自检（对应评分维度）

### 实际效果
- [ ] 走通「材料 → 图 → 校正 → 重排 → 导出」，非套模板插画
- [ ] 每个实体、关系、箭头方向/类型与来源一致（抑制≠激活、方向不倒置）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与关系类型逐项一致
- [ ] 覆盖实体、关系、图例、标注、溯源属性等必要图面元素
- [ ] provenance/evidence_map 每条可独立定位复核（locator + 逐字 quote）

### 使用增益
- [ ] 改 spec 重跑 `render` 能重绘（数据/标签驱动）
- [ ] 输出可编辑 SVG，标签为 text、改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

### 创新增益
- [ ] 文字→实体关系清单的抽取方法可说明（启发式 + basis 标注）
- [ ] 图例与关系类型同源（legend 由 graph 类型驱动）
- [ ] `validate` 真实运行并拦截缺字段/缺产物

### 可靠体验
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定、结果可复现（确定性布局 + 稳定排序 + 冻结时间）
- [ ] 缺数据/缺字体/导出失败如实标注，不编造

### 生态贡献
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 图面语法/箭头规范/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 3. 交付前命令

```bash
python -B scripts/selftest.py          # 退出码 0 为通过
python -B scripts/main.py --help       # 退出码 0
```
