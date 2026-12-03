---
name: figure-series-unifier
description: 为系列科研插图建立可复用的素材对应关系与风格配置（design tokens），据此调用生图模型统一生成或替换图稿，保持对象画法、图标、配色、字体一致，同时保留原图科学内容、方向与对象数量；输出可编辑 SVG、PNG 预览、asset_mapping、style_config，并生成满足 case.json output_contract 的 result.json。适用于多图一致性编排与增量替换；不用于统计数值计算、文献综述或单张海报美化。
version: 2.1.0
---

# 系列科研图素材与风格统一

## 1. 角色与适用场景

把「一组图稿 + 可用素材 + 参考样式」整理成一套可复用的风格系统，再调用生图模型
统一产出系列图，并在新增/替换图稿时继续沿用已确认的素材与样式规则。

成功标准不看美观，只看四点可检验项：① 案例指定对象、素材及数量准确落实；② 全系列
画法、图标、配色、字体一致；③ 原有科学内容、关系方向、版式方向与对象数量完整保留；
④ 实际交付图稿 + 可复用配置 + 满足 output_contract 的 result.json。**不自行创造科学
内容**，不把「顶刊风格/去 AI 味」当目标。

## 2. 输入契约

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。
- 材料（图稿、对象说明、可用素材、参考图、样式要求）由 case.json 指定路径，通常在
  `/input/` 下。**必须先读实际文件内容再抽取**，禁止凭文件名或领域标签脑补对象名、
  数量、关系、浓度、时间点或单位。图片材料用视觉识读（vision）或 OCR，并标 `basis`。
- 工作目录 `/app/work/`，产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填** case.json `output_contract` 的全部字段
（缺值给 `null`/`[]`，不改名、不删未知键），并含统一字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|insufficient_evidence|failed|ok",
  "primary_outputs": [{"path": "fig1.svg", "kind": "svg"}],
  "figures": [{"figure_id": "fig1", "source_ref": "/input/fig1.png", "outputs": []}],
  "asset_mapping": {"path": "asset_mapping.json", "schema": "asset-mapping/v1",
                    "assets": [], "stage_mapping": []},
  "style_config": {"path": "style_config.json", "schema": "style-config/v1"},
  "evidence_map": [{"id": "ev_1", "claim_kind": "object", "claim": "...",
                    "source_ref": "/input/fig1.png",
                    "locator": {"page": 1, "anchor": "node n1"}, "quote": "逐字原文",
                    "status": "confirmed", "basis": "vision", "maps_to": ["n1"]}],
  "sources": [], "uncertainty": [], "pending_human": [],
  "errors": [], "degradations": [], "change_log": [],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "phase": ""}
}
```

字段语义与图面语法见 `references/contract-checklist.md`。数组为空必须在对应字段或
`uncertainty` 说明原因。`status` 诚实：产物齐全且校验通过才可 `complete`。

## 4. 核心方法：风格只定义一次，图稿各自引用

- `style_config.json`：单一事实来源，规定调色板、字体、线宽、箭头、每个 object class
  的唯一画法/图标/配色。
- `asset_mapping.json`：登记素材（`asset_id + locator/quote + 视觉说明`），记录
  图稿→素材的 `stage_mapping`，供复用与替换回收。
- `figure_spec.json`：每张图的对象、关系、标签、`counts`、`preserve`（内容不变量）与
  `evidence_id`，内容由此程序化展开。
- 生图提示词 = **逐字相同的风格块**（style_config 展开）+ **随图变化的内容块**
  （figure_spec 展开），素材一律引用 `asset_id`。

新增/替换图稿：只改该图 figure_spec 内容块，复用既有 style_config 与 asset_mapping。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**；分四阶段，任何阶段不等收尾才写文件。**前 3 分钟内
必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + 目录 |
| 1 抽取登记 | 3–7 min | ≤20 | 实际材料 → evidence_map + figure_spec + style/asset 初版 |
| 2 生成导出 | 7–12 min | ≤20 | spec+tokens → 生图模型出图 → SVG+PNG → 自检 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json(status) |

步骤（脚本从 Skill 根目录用相对路径调用，均只依赖标准库）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output
   --work /app/work`。读取失败也要先写 `status=partial/insufficient_evidence` 骨架。
2. **发现材料**：`python -B scripts/main.py inspect ...` 写 `/app/work/inventory.json`；
   再 `python -B scripts/main.py init --work /app/work` 落 style/asset/spec 模板。
3. **抽取与登记**：读实际材料（图像用视觉/OCR），写 `/app/work/evidence_map.json`
   （locator + 逐字 quote）、`figure_spec.json`、`style_config.json`、
   `asset_mapping.json`，来源写回 result.json 的 sources/evidence_map。
4. **生成**：按 §4 组合提示词调用生图模型产出各图 PNG；`python -B scripts/main.py
   render --spec ... --style ... --out /app/output` 产出可编辑 SVG（改 spec 可重绘）。
5. **校验**：`python -B scripts/main.py validate --input /input --result
   /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python -B scripts/main.py finalize --result ... --evidence ...
   --assets ... --style ... --spec ...`，逐条过 §6 清单，修复不一致，置 status。

## 6. 自检清单（逐条勾选，对应评分维度）

**指定对象与素材用对**
- [ ] 已读实际材料，未脑补对象名/数量/关系
- [ ] 指定对象全部入 spec，counts 与来源逐项相等
- [ ] 每个素材登记 asset_id + locator/quote，applies_to 覆盖要求图稿

**系列图风格统一**
- [ ] 每个 object class 只有一套画法/图标/配色
- [ ] 所有图共享同一 style_config，无单图私改（如需差异已写 change_log）
- [ ] 提示词风格块逐字相同，内容块仅随图变

**内容保留完整准确**
- [ ] 生成前后核对 preserve：对象/标签/方向/版式方向/数量不变
- [ ] 未新增/删除/改名材料不存在的对象、浓度、时间点、单位
- [ ] 关键结论/图元带 evidence_id，可指回 evidence_map

**图稿与配置符合交付**
- [ ] 实际出图（SVG+PNG），result.json 合法且含 case_id
- [ ] 回填 output_contract 全部字段；status 诚实
- [ ] validate 退出码 0

**可靠复用**
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON 退出码 0 且记录 errors；重复运行稳定
- [ ] 改 spec 重跑 render 可重绘；替换图稿沿用既有配置

## 7. 降级与诚实标注

- 缺图文本层 → 用 OCR/视觉识读，sources 标「OCR/视觉识别，需人工复核」。
- 缺字体 → 用系统无衬线替代并记录替换；无法嵌入则写 uncertainty。
- 生图失败 → 保留已产出 SVG，`primary_outputs` 记 failed+reason，status=partial，
  不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定对象不画或标「推测」，绝不编造对象名、
  浓度、时间点、单位。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；不伪造
  评测分数与运行结果。

## 8. 脚本与目录

- `scripts/main.py`：scaffold / inspect / init / render / validate / finalize。
- `scripts/core.py`：确定性实现（发现、契约回填、SVG 渲染、校验、合并）。
- `scripts/selftest.py`：交付前自检（空输入/坏 JSON/全链路），退出码 0 为通过。
- `references/contract-checklist.md`：字段语义与交付清单。

边界：一个 Skill 只解决「系列图一致性」一类任务；没有真实材料时输出
`insufficient_evidence` 与缺口。
