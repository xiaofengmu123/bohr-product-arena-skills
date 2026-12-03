# 输出契约与交付清单（contract-checklist）

本文件给出 result.json 的字段语义与交付前逐条勾选清单，对应评分维度。所有数组为空
时必须在对应字段或 `uncertainty` 说明原因，不得静默省略；`status` 必须诚实。

## 1. result.json 结构

必须产出 `/app/output/result.json`，**原样回填** case.json `output_contract` 的全部
字段（dict 用其键、list 用每项的字符串或 `{name}`、缺值给 `null`，不改名、不删未知
键），并增补本包统一字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete | partial | insufficient_evidence | input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "tool": "rsvg-convert", "ok": true, "note": ""}
  ],
  "corrections": [
    {"id": "e1", "action": "flip", "before": {"from": "n1", "to": "n2", "kind": "inhibits"},
     "after": {"from": "n2", "to": "n1", "kind": "inhibits"},
     "evidence_id": "ev_001", "gate": "confirmed"}
  ],
  "layout_report": {"summary": {"kept": 1, "flipped": 1}, "crossings": 0},
  "content_fingerprint": {"before": {"node_id_hash": "...", "node_label_hash": "..."}},
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "arrow_direction", "claim": "...",
     "source_ref": "paper.pdf", "locator": "p.3 Table 1", "quote": "逐字原文",
     "status": "confirmed", "basis": "text", "maps_to": ["e1"], "notes": ""}
  ],
  "provenance": [
    {"element": "e1", "kind": "edge", "evidence_id": "ev_001",
     "source_ref": "paper.pdf", "mapping": "edge from=n2 to=n1 kind=inhibits",
     "version": "v1", "confirmed": true}
  ],
  "verification_report": {"pass": 6, "fail": 0, "warn": 0, "detail": []},
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "locator": "p3",
               "used_for": "箭头方向语义"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

- `status=complete` 的条件：契约字段已填、verify 无 fail、无 pending_human、无导出
  失败；否则 `partial`；材料缺失/无 case_id 时 `insufficient_evidence`。
- `export_files` 每一项必须含 `ok` 布尔与失败 `reason`，导出失败如实记录，不伪造
  PNG/PDF。

## 2. 交付前自检（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料 → 图模型 → 校正 → 图稿 → 导出」，不是套模板插画
- [ ] 每条边方向与箭头类型与来源语义一致（激活≠抑制、上下游不倒置、包含≠并列）
- [ ] 版面重排后层级不颠倒、交叉与重叠减少（layout_report 可量化）
- [ ] 图中不出现材料中不存在的实体名/浓度/时间点/单位
- [ ] 图例项、箭头端点语义、子图编号等必要图面元素齐全
- [ ] provenance/evidence_map 每条都有 locator + 逐字 quote，可独立复核

**使用增益（25）**
- [ ] 改 graph_model/ground_truth 重跑 audit/render 可重绘（SVG/PNG 同步更新）
- [ ] 输出可编辑 SVG，改标签/箭头不整张重画
- [ ] change_log 如实记录校正数、返工轮次与人工修改量

**创新增益（15）**
- [ ] 「守恒 → 审计 → 重排 → 回读」方法可说明（见 SKILL.md §4）
- [ ] 内容指纹 + 证据门控 + 几何回读三重校验真实运行
- [ ] validate（verify 子命令）真实运行并捕获缺 locator/quote、缺产物、契约缺字段

**可靠体验（10）**
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON/缺 ground_truth 均退出码 0 且诚实记录，重复运行字节一致
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] SKILL.md + 两个 references + 三个脚本说明、依赖、路径、边界齐全
- [ ] 箭头语义表、分层布局、导出链、契约镜像逻辑可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 3. 脚本自检命令

```bash
python -B scripts/selftest.py          # 退出码 0 为通过
python -B scripts/main.py --help       # 退出码 0
```

selftest 覆盖：三个脚本 py_compile、dict/list 契约镜像、合成夹具全链路（fingerprint
→ audit → render → export → verify → finalize）、两次 render 字节一致（确定性）、
空输入、坏 JSON。
