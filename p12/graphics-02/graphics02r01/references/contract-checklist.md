# 输出契约与自检清单（contract-checklist）

本文件定义 `/app/output/result.json` 的字段语义、model.json 形状，以及交付前
逐条勾选的自检清单。与 `evidence-grammar.md` 配套使用。

## 1. case 输入期望（/input/case.json）

先读真实文件，不按下面的形状假设。常见形状：

```json
{
  "case_id": "…",
  "materials": ["…pdf / 文本 / 已有 svg…"],
  "constraints": {"figure_format": "svg+png+pdf", "canvas": "…", "style": "…"},
  "output_contract": {"字段名": "要求描述"}
}
```

- `output_contract` 可能是 dict、list（字符串或 `{name:…}` 对象），也可能不存在。
- 存在时 result.json **逐字段镜像**；答不了的字段保留键名并显式填 `null`，在
  `uncertainty` 或字段旁写一句原因。
- 不存在时使用本文件 §3 默认契约。

## 2. model.json 形状（单一真源）

```json
{
  "case_id": "…",
  "title": "…", "figure_label": "Figure 2A",
  "canvas_width": 1000,
  "entities": [{"id": "e1", "label": "APC", "type": "protein",
                "color": "#…", "evidence_id": "ev_e1"}],
  "relations": [{"id": "r1", "from": "e1", "to": "e2", "type": "activates",
                 "direction": "A_to_B", "label": "", "direct": true,
                 "evidence_id": "ev_r1"}],
  "groups": [{"id": "g1", "label": "destruction complex",
              "members": ["e1", "e2"], "evidence_id": "ev_g1"}],
  "legend_extra": [{"key": "dashed", "meaning": "indirect/unknown"}],
  "evidence_map": [ … 见 evidence-grammar.md … ],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf",
               "used_for": "实体与关系抽取"}]
}
```

- `relations.type` 限 9 种：`activates` `inhibits` `binds` `modifies`
  `transports` `indirect` `precedes` `contains` `parallels`。
- `relations.direction` 限 `A_to_B` / `B_to_A` / `bidirectional` / `unknown`。
  `from`/`to` 编码语句语义（"A inhibits B" ⇒ from=A, to=B, type=inhibits），
  **不是布局提示**；几何由渲染器决定。
- `contains` 的目标必须是组（否则 `contains_without_group` error）；包含画成
  嵌套框，不画成边；`parallels` 画成相邻并列，不画边。
- 方向未明写 `unknown`（虚线 + `?`），绝不靠合理性猜。

## 3. result.json（默认契约 + 契约镜像）

```json
{
  "case_id": "…",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "output_contract 镜像字段": "…（存在契约时逐字段回填）",
  "editable_source_files": [{"path": "figure.svg", "kind": "svg",
                              "layers": true, "editable_text": true}],
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 2000,
                     "height_px": 1510, "backend": "…", "font_check": "rasterized"}],
  "rendered_preview": "figure.png",
  "provenance": [{"element": "edge-r1", "kind": "relation",
                   "evidence_id": "ev_r1", "mapping": "e1 activates e2",
                   "confirmed": true}],
  "evidence_map": [ … ],
  "verification_report": {"pass": 18, "fail": 0, "warn": 2,
                           "detail": "/app/work/verify.json"},
  "sources": [ … ],
  "uncertainty": [ … ], "pending_human": [ … ], "errors": [ … ],
  "degradations": [ … ], "change_log": [ … ],
  "runtime": {"started_at": "ISO8601", "case_keys": [ … ]}
}
```

默认契约字段：`editable_source_files`、`export_files`、`rendered_preview`、
`provenance`、`evidence_map`、`verification_report`、`sources`。

`status` 置 `complete` 的条件：`verify` fail=0 且导出件全部成功且存在实体；
否则 `partial` 并在 `uncertainty` 写明残留项。部分结果必须写明自己的边界。

## 4. 自检清单（交付前逐条勾选）

**箭头方向与关系语义（对错核心）**
- [ ] 每条画出的关系都能在材料找到逐字 quote + locator（无引文拒画）
- [ ] from/to 编码语句语义，箭头尖端几何上落在语义目标一侧（verify 通过）
- [ ] 激活=三角实线、抑制=钝杠实线、间接/未明=虚线+?，全图统一
- [ ] 包含=嵌套组框（contains 目标在组内），时序=precedes 带步骤标
- [ ] 图上不出现 model.json 之外的实体/数值（篡改被 verify 抓出）

**版面重排（可读性）**
- [ ] 布局确定性分层，无节点重叠、无标签溢出、画布不裁剪
- [ ] 交叉/越界如实记 warning，不靠手补 SVG 骗过检查

**证据溯源强化（本版侧重）**
- [ ] evidence_map 每条含 claim_kind 细分 + locator + 逐字 quote
- [ ] quote 是来源逐字子串（check 子串核验通过，非自律）
- [ ] 图元 data-evidence-id ↔ evidence maps_to 双向互指
- [ ] 冲突不隐藏（conflicts_with），negative/not_reported 显式留痕
- [ ] 数值/单位/浓度逐字保真，不四舍五入不编造

**交付契约**
- [ ] result.json 含 case_id + output_contract 全部字段 + status/sources/
      uncertainty/change_log
- [ ] figure.svg（可编辑主源）+ PNG 预览 + PDF 实际生成且可打开
- [ ] 缺数据/缺渲染器/导出失败如实标注，不伪造

## 5. 目录约定

- 工作区 `/app/work/`：`sources_index.json`、`model.json`、`layout.json`、
  `verify.json`、`export_records.json`。
- 产物 `/app/output/`：`result.json`、`figure.svg`、`figure.png`、`figure.pdf`。
- 脚本从 Skill 根目录相对调用：`python -B scripts/main.py …`。
