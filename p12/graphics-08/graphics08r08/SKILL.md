---
name: bio-sample-errorplot
description: 从生物实验数据表（CSV/TSV/JSON/Markdown 表格/xlsx）抽取分组与重复样本值，逐组计数 n 并计算 mean/SD/SEM/95%CI，按声明误差线类型渲染可溯源的分层 SVG 柱状图/点图，并导出 PNG/PDF 与合规 result.json。核心强化点：①样本计数与误差线语义（n≥2 才画误差线、SD/SEM/CI 必须显式声明）；②每条统计结论带 locator 与逐字 quote；③图元与证据经 data-evidence-id 互指。适用：生物重复测量、细胞计数、剂量/时间分组等"样本计数 + 误差线"图；不用于统计检验方法选择、海报美化、论文正文写作。
version: 2.1.0
---

# 生物实验样本计数与误差线（bio-sample-errorplot）

## 1. 角色与何时使用

负责「材料数据 → 分组与样本计数 → 统计量 → 可编辑图稿 → 合规导出件」的完整链路。
适用：给出生化/细胞/动物实验的重复测量数据，需要画带误差线的柱状图或点图，并报告
每组样本数 n。判定成功不看美观，只看三点可检验标准：① 每个 n、均值、误差线与单位
都能追溯到材料；② 误差线类型与图注一致、柱从 0 起、n 标注与统计量逐项一致；
③ 同时交付可编辑 SVG 与合规 result.json（含 output_contract 全部字段）。

不适用：统计检验方法选择与 p 值计算、海报封面版式、艺术插画、论文正文。通用示意图
编辑器类 Skill 已覆盖机制图；本包只做一件事：**样本计数 + 误差线**，并把统计语义做对。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`hints`（可选：
  `group_col`/`value_col`/`error_type`/`chart_type`/`x_label`/`y_label`/`y_unit`）、
  以及 `output_contract`（必须原样回填全部键）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（数据表、图）由 `case.json` 或 `/input/` 目录内文件决定。**必须先读实际
文件内容，禁止仅凭文件名或领域标签脑补组名、n、浓度、时间点或单位。** 工作目录
`/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，至少包含：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}],
  "export_files": [{"path": "figure.png", "format": "png", "status": "ok|failed", "note": ""}],
  "statistics": [{"id": "g0", "label": "", "n": 4, "mean": 0, "sd": 0, "sem": 0, "ci95_lo": 0, "ci95_hi": 0}],
  "provenance": [{"element": "g0", "kind": "group", "evidence_id": "ev_g0_values", "source_ref": "data.csv", "mapping": "group label=...", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_g0_values", "claim_kind": "values", "claim": "", "source_ref": "data.csv", "locator": {"file": "data.csv", "rows": "2-5", "format": "long-table"}, "quote": "逐字数值串", "status": "confirmed", "basis": "text", "maps_to": ["g0"]}],
  "sources": [{"ref": "data.csv", "path": "/input/data.csv", "used_for": "样本计数与误差线数据"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "case_path": "", "task_path": ""}
}
```

`case.json.output_contract` 声明的其余字段必须一并回填，缺值给 `null`/`[]`，不改名、
不删未知键。字段语义与误差线规则见 `references/errorbar-grammar.md` 与
`references/contract-checklist.md`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取统计 | 3–7 min | ≤20 | 材料表 → evidence_map + figure_spec + sources/uncertainty 增量 |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec → figure.svg → PNG/PDF → 校验 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用，仅标准库）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 partial/failed 骨架。
2. **抽取与统计**：`python scripts/main.py extract ...` 发现材料并解析数据表，
   写 `/app/work/figure_spec.json`、`/app/work/evidence_map.json`、`/app/work/extraction_report.json`，
   并把 sources/statistics/uncertainty 写回 result.json。人工复核 n 与误差类型。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json`，
   逐条过 §5 清单，修复 n/方向/图例不一致，补 limits，置 status。

一键管线（等价于上述 1–5）：`python scripts/main.py run --input /input --out /app/output --work /app/work`。

## 5. 统计与证据溯源规范（本包侧重点）

- **样本计数**：长表按分组列归并计数；宽表每数值列计一个重复；已汇总表用给定 n。
  n 缺失时由 `(sd/sem)²` 反推并在 evidence 标 `basis="computed"`。
- **误差线语义**：SD（描述样本散度）、SEM（均值标准误，=sd/√n）、CI95（=mean±t*·sem，
  df=n−1，t 表线性插值）。三者不可混用；同图统一；未指定默认 SEM 并写入 uncertainty。
- **硬规则**：n≥2 才画误差线；n=1 只画均值点并声明"无法估计离散度"；技术重复不算
  独立 n。
- **证据**：`evidence_map` 每条必须含 `locator`（file/rows/format）与 `quote`（逐字）；
  缺任一者 validate 报错。`status` 五态：`confirmed`/`inferred`/`pending_human`/
  `conflict`/`not_reported`。冲突不隐藏；不虚构引用、DOI、数值；缺失写 pending_human
  或 not_reported。
- **图元互指**：渲染器把 `data-evidence-id`/`data-source-ref` 写进每个 `<g>`。

## 6. 自检清单（逐条勾选，对应评分维度）

- [ ] 实际效果：走通材料→统计→SVG→导出；每组 n/均值/误差线与来源一致；误差线类型
  与图注一致；柱从 0 起；不出现材料外的组名/单位/浓度；图例配色与数据一致
- [ ] 使用增益：改 spec 重跑 render 可重绘；SVG 分层可编辑；change_log 如实记录
- [ ] 创新增益：抽取方法可说明；图例与 groups 同源；validate 真实运行
- [ ] 可靠体验：按本文件可独立出图；重复运行稳定；缺数据/缺工具如实标注
- [ ] 生态贡献：说明/依赖/路径/边界齐全；配色与误差线规范可复用；沉淀经验不预写答案

完整逐项映射见 `references/contract-checklist.md`。交付前运行
`python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺/坏数据表 → 该材料标 `sources.note`，写 `uncertainty`，继续处理其余材料；全部
  不可解析则 status=partial 并列出缺口，不编造组名或数值。
- xls/ods 无法用标准库读 → 记录"需转换为 csv/xlsx"，不伪造。
- 缺栅格化工具（无 cairosvg/rsvg-convert/inkscape/ImageMagick）→ 保留 SVG 源文件，
  export_files 记 `status="failed"` + reason，status=partial，不伪造 PNG/PDF。
- 图片/PDF 材料需视觉计数时 → 由 Agent 读图逐点计数，把点数与截图定位写入
  evidence（basis 标 "visual"），不确定的 n 标 pending_human。
- 材料矛盾 → 两来源都记录并标 conflict；不隐藏、不冒充完成、不伪造评测分数。
