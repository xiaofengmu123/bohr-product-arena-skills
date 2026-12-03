# 交付契约与自检清单

本清单对应本题评分维度，收尾阶段逐条勾选；未达标项必须修复或在 `uncertainty` 说明，不得静默放过。

## A. 指定对象与素材（对错）

- [ ] 每个案例指定对象的科学含义在图稿中准确体现，数量与案例一致（无增无减）
- [ ] 每个对象↔素材对应与案例给定一致，无错配/漏配/多配
- [ ] 逐图使用的素材与 `asset_mapping.used_in` 一致，缺失素材已标 pending_human

## B. 风格统一（画法/配色/字体）

- [ ] 同类对象画法、图标在所有图稿中一致
- [ ] 全部图稿使用同一 `style.palette` 与 `style.font`
- [ ] 新增/替换图稿沿用已确认的 `objects` 与 `asset_mapping`，未新建重复对象

## C. 内容保留（完整准确）

- [ ] 原有科学内容、信号/流程方向、层级、节点数、布局方向未被篡改
- [ ] 案例指定保留部分逐项存在；图稿不出现材料中不存在的对象/标签/数值/单位

## D. 交付要求

- [ ] `/app/output/result.json` 存在且可解析，含 `case_id` 与 `status`
- [ ] `output_contract` 全部字段原样回填（缺值 null/[]，不改名不删除）
- [ ] 图稿文件实际生成且可打开（PNG 预览；案例要求时附可编辑 SVG）
- [ ] `style_spec.json` 与 `asset_mapping` 实际生成，可被 `prompt` 复用重绘
- [ ] `evidence_map` 每条含 locator + 逐字 quote，`claim_kind` 在枚举内

## E. 可靠与诚实

- [ ] 按 SKILL.md 步骤可独立完成一次出图；重复运行结果稳定（确定性 spec）
- [ ] 缺数据/缺参考图/生图失败时在 sources、uncertainty、degradations 如实标注
- [ ] `change_log` 如实记录人工修改量与返工轮次；不伪造评测分数与运行结果

## result.json 回填规则

1. 从 `/input/case.json` 查找 `output_contract`（支持 dict 或 list 形式），推导必需字段名。
2. 每个必需字段写入 result.json：值未知填 `null`，集合未知填 `[]`；已从材料取得的如实填。
3. 标准字段始终追加：`case_id`、`status`、`figures`、`asset_mapping`、`style_config`、`primary_outputs`、`provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`。
4. `status` 取值：`complete`（全部交付且校验通过）、`partial`（部分交付或有限制）、`failed`（关键步骤失败）、`insufficient_evidence`（材料不足无法出图）、`input_error`（输入不可解析）。
5. 空数组必须在对应字段或 `uncertainty` 中说明原因，不静默省略。

## 校验命令

```bash
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
python -B scripts/selftest.py
```

两者退出码均为 0 方视为交付前自检通过。
