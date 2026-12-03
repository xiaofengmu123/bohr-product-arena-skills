---
name: figure-series-harmonizer
description: 以场景图 IR（figure-ir/v1）为单一事实来源，把系列科研插图的对象、关系、计数与保留不变量结构化，据此展开逐字一致的风格块与随图变化的内容块，调用生图模型统一生成或替换图稿；产出可编辑 SVG、asset_mapping、style_config 与满足 case.json output_contract 的 result.json，支持增量替换与可复核的证据溯源。适用于多图一致性编排；不用于统计数值计算、文献综述或单张海报美化。
version: 1.0.0
---

# 系列科研图素材与风格统一（figure-series-harmonizer）

## 1. 角色与何时使用

把「一组图稿 + 可用素材 + 参考样式」整理成可复用的风格系统，再据此统一生成/
替换系列图。核心不是追求美观，而是四点可检验标准：① 案例指定对象、素材及数量
准确落实；② 全系列画法、图标、配色、字体一致；③ 原有科学内容、关系方向、版式
方向与对象数量完整保留；④ 交付真实图稿 + 可复用配置 + 满足契约的 result.json。
**不自行创造科学内容**，不把「顶刊风格/去 AI 味」当作目标。

## 2. 输入契约

运行时固定输入：`/input/case.json`（案例标识、任务说明、材料路径、`output_contract`）
与 `/input/task.md`。材料（图稿、对象说明、可用素材、参考图、样式要求）由
case.json 指定路径，通常在 `/input/` 下。

**必须先读实际文件内容再抽取**，禁止凭文件名或领域标签脑补对象名、数量、关系、
浓度、时间点、单位。图像材料用视觉识读（vision）或 OCR 读取并如实标 `basis`；
PDF 无文本层时用 OCR 并标注。工作目录 `/app/work/`，产物写 `/app/output/`
（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填** case.json `output_contract` 的
全部字段（缺值给 `null`/`[]`，不改名、不删未知键），另含统一字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error|ok",
  "primary_outputs": [{"path": "fig1.svg", "kind": "svg"}],
  "figures": [{"figure_id": "fig1", "source_ref": "/input/fig1.png"}],
  "asset_mapping": {"path": "asset_mapping.json", "schema": "asset-mapping/v1",
                    "assets": [], "stage_mapping": []},
  "style_config": {"path": "style_config.json", "schema": "style-config/v1"},
  "evidence_map": [{"id": "ev_1", "locator": {"page": 1}, "quote": "逐字原文",
                    "status": "confirmed", "basis": "vision", "maps_to": ["n1"]}],
  "sources": [], "uncertainty": [], "pending_human": [],
  "errors": [], "degradations": [], "change_log": [],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "contract_keys": []}
}
```

字段语义与图面语法见 `references/ir-spec.md`，交付清单见
`references/checklist.md`。数组为空必须在对应字段或 `uncertainty` 说明原因，不得
静默省略。`status` 诚实：产物齐全且 `verify` 无 errors 才可 `complete`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，单次响应含推理不超过 16384 tokens。任何阶段
不等收尾才写文件。**前 3 分钟内必须先落盘一版 result.json（status=partial），
之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial)+目录 |
| 1 抽取登记 | 3–7 min | ≤20 | 实际材料 → evidence_map + ir.json + style_config/asset_mapping |
| 2 计划生成 | 7–12 min | ≤20 | ir+tokens → prompts.json → 生图出 PNG → SVG → 自检 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json |

步骤（脚本从 Skill 根目录用相对路径调用，只依赖标准库）：

1. **落骨架**：`python scripts/main.py scaffold`。读取失败也要先写
   `status=partial/insufficient_evidence` 骨架。
2. **发现材料**：`python scripts/main.py discover`，写 `/app/work/inventory.json`
   与 `/app/work/ir.json` 模板。
3. **抽取登记**：读实际材料（图像用视觉/OCR），按 `references/ir-spec.md` 写
   `/app/work/ir.json`、`/app/work/evidence_map.json`、`/app/work/style_config.json`、
   `/app/work/asset_mapping.json`，来源写回 result.json 的 sources/evidence_map。
4. **计划**：`python scripts/main.py plan --ir /app/work/ir.json --style
   /app/work/style_config.json --assets /app/work/asset_mapping.json`，产出
   prompts.json 与 `prompt_<figure_id>.txt`；风格块全系列字节一致。
5. **生成**：按 prompts 调用生图模型产出 PNG；`python scripts/main.py render
   --ir /app/work/ir.json --style /app/work/style_config.json` 产出可编辑 SVG
   （改 IR 可重绘）。
6. **校验**：`python scripts/main.py verify --result /app/output/result.json
   --ir /app/work/ir.json --evidence /app/work/evidence_map.json --assets
   /app/work/asset_mapping.json --style /app/work/style_config.json
   --output-dir /app/output`。
7. **合并收尾**：`python scripts/main.py finalize --result /app/output/result.json
   --ir /app/work/ir.json --evidence /app/work/evidence_map.json --assets
   /app/work/asset_mapping.json --style /app/work/style_config.json`，逐条过
   `references/checklist.md`，修复不一致后置 status。

## 5. 自检清单（逐条勾选，对应评分维度）

**指定对象与素材用对**
- [ ] 已读实际材料，未脑补对象名/数量/关系
- [ ] 指定对象全部进 IR，counts 与来源逐项相等
- [ ] 每个素材登记 asset_id + locator + 逐字 quote，stage_mapping 覆盖要求图稿

**系列图风格统一**
- [ ] 每个 object class 只有一套画法/图标/配色/字体
- [ ] 所有图共享同一 style_config；单图差异已写 change_log
- [ ] prompts.json 的 style_block 字节一致（style_block_hash 唯一）

**内容保留完整准确**
- [ ] 生成前后核对 preserve：对象/标签/方向/版式方向/数量不变
- [ ] 未新增/删除/改名材料不存在的对象、浓度、时间点、单位
- [ ] 关键图元带 evidence_id，可指回 evidence_map

**图稿与配置符合交付**
- [ ] 实际出图（SVG+PNG），result.json 合法且含 case_id
- [ ] output_contract 全部字段回填；status 诚实
- [ ] verify 退出码 0

**可靠复用**
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON 退出码 0 且记录 errors；重复运行稳定
- [ ] 改 IR 重跑 render 可重绘；替换图稿沿用既有配置

## 6. 降级策略

- 输入目录为空 → `insufficient_evidence` 并列出缺口。
- case.json 坏 JSON/坏编码 → 容错解析、记录到 errors/degradations，继续处理其余材料。
- 缺图文本层 → 用 OCR/视觉识读，sources 标「OCR/视觉识别，需人工复核」。
- 缺字体 → 用系统无衬线替代并记录；无法嵌入则 font_check="none" 并写 uncertainty。
- 生图失败 → 保留已产出 SVG，primary_outputs 记 failed+reason，status=partial，
  不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定对象不画或标「推测」，绝不编造。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 7. 脚本与目录

- `scripts/main.py`：scaffold / discover / plan / render / verify / finalize。
- `scripts/core_impl.py`：确定性实现（发现、契约回填、IR、提示词计划、SVG 兜底、
  校验、合并）。
- `scripts/selftest.py`：交付前自检（空输入/坏 JSON/全链路），退出码 0 为通过。
- `references/ir-spec.md`、`references/checklist.md`：规则与清单。

边界：一个 Skill 只解决「系列图一致性」一类任务；没有真实材料时输出
`insufficient_evidence` 与缺口，不填充示例。
