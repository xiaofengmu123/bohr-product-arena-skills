# 箭头语义、输出契约与自检清单（单一规范源）

本文收敛「关系图箭头校正与版面重排」的全部规则。脚本与图稿以此为准；改规则需
同步改 `scripts/core.py` 的常量与函数。

## 1. 关系类型 → 端点标记（校正铁律）

| 关系类型 | 语义 | 端点标记 | 颜色 |
|---|---|---|---|
| `activation` | 激活/促进/诱导/磷酸化 | 实心三角箭头（→） | `#1f7a63` |
| `inhibition` | 抑制/阻断/下调/拮抗 | T 形平头（⊣） | `#c0392b` |
| `binding` | 结合/互作/形成复合体 | 无箭头（—） | `#2f5d94` |
| `contains` | 包含/组成/隶属 | 源端空心菱形（◇—） | `#b0811a` |
| `undefined` | 未判定（缺证据） | 无箭头 + 虚线 | `#6b7280` |

**铁律**：激活≠抑制；方向（source→target）不可倒置；包含≠并列；结合不画单向箭头。
「抑制」画成实心三角、「A 激活 B」画成 B→A 均属必改错误，须在 change_log 与
provenance 记录原值/新值。

## 2. 版面算法（确定性）

| 模式 | 触发 | 规则 |
|---|---|---|
| `layered`（默认） | 任务含「重排/版面/布局/re-layout」 | 最长路径分层；层内按标签字典序稳定排序 |
| `preserve` | 仅箭头校正、原坐标可用 | 保留坐标，确定性去重叠（右移→换行下移） |

固定常量：`NODE_W=150`、`NODE_H=56`、`LAYER_DX=230`、`LAYER_DY=104`、`MARGIN=60`；
画布 1600×1000。所有排序用显式稳定键，禁用 `hash()`/集合遍历顺序影响布局。

## 3. SVG 分层与溯源

图层自下而上：`layer-edges` → `layer-nodes` → `layer-labels` → `layer-legend`
→ `layer-meta`。标签一律用 `<text>`（改标签不整张重画）。图元携带
`data-evidence-id` / `data-source-ref`；被校正边加 `data-corrected="true"`；
`<metadata>` 内嵌 `{"deterministic": true}`。

## 4. result.json 输出契约

必须产出 `/app/output/result.json`。**原样回填** case.json `output_contract` 的
全部字段（缺失给 `null`，不改名、不删除），并增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg",
                             "layers": true, "editable_text": true}],
  "export_files": [{"path": "figure.png", "format": "png", "status": "ok|failed",
                    "width_px": 1600, "height_px": 1000, "dpi": 300,
                    "color_space": "RGB", "font_check": "rasterized",
                    "tool": "rsvg-convert", "note": ""}],
  "provenance": [{"element": "e003", "kind": "relation", "evidence_id": "ev_005",
                  "source_ref": "material.md", "mapping": "...", "confirmed": true}],
  "evidence_map": [{"id": "ev_005", "claim_kind": "relation", "claim": "...",
                    "source_ref": "material.md", "locator": {"anchor": "para 1"},
                    "quote": "逐字原文", "status": "confirmed", "basis": "text",
                    "maps_to": ["e003"], "notes": ""}],
  "sources": [{"ref": "material.md", "path": "/input/material.md",
               "locator": "", "used_for": ["relation"]}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "contract_fields": []}
}
```

- `status` 诚实：有图元且导出无失败 → `complete`；仅缺导出工具 → `partial`；
  无图元 → `failed`。空数组不得静默省略，需在对应字段或 `uncertainty` 说明。
- 证据五态：`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported`。
- `evidence_map` 每条必含 `locator`（结构化定位）与 `quote`（逐字原文），缺一
  `validate` 报错。

## 5. 逐条可勾选自检（对应评分维度）

**实际效果**
- [ ] 走通「材料→图→校正→重排→导出」，非套模板插画
- [ ] 每个实体、关系、箭头方向/类型与来源一致（抑制≠激活、方向不倒置）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与关系类型逐项一致
- [ ] 覆盖实体、关系、图例、标注、溯源属性等必要图面元素
- [ ] provenance/evidence_map 每条能定位到来源（locator + 逐字 quote）

**使用增益**
- [ ] 改 spec 重跑 `render` 能重绘（数据/标签驱动）
- [ ] 输出可编辑 SVG，标签为 text、改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益**
- [ ] 文字→实体关系清单的抽取方法可说明（显式箭头优先 + 动词启发式 + basis 标注）
- [ ] 图例与关系类型同源（legend 由 graph 类型驱动）
- [ ] `validate` 真实运行并拦截缺字段/缺产物

**可靠体验**
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定、同输入两次产物一致（确定性布局 + 稳定排序 + 冻结时间）
- [ ] 缺数据/缺字体/导出失败如实标注，不编造

**生态贡献**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 箭头规范/版面规则/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 6. 交付前命令

```bash
python -B scripts/selftest.py      # 退出码 0 为通过
python -B scripts/main.py --help   # 退出码 0
```
