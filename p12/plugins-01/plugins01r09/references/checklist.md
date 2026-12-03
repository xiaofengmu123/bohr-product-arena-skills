# 检查清单与降级策略

交付前逐条勾选；每条对应评分的可靠性要求。

## 自检清单

- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] 空输入目录：退出码 0，result.json `status=insufficient_evidence`，不抛异常
- [ ] 坏 JSON / 坏编码：记入 `errors`/`degradations`，其余材料继续处理
- [ ] result.json 含 `case_id` + output_contract 全部字段 + `status`/`sources`/`uncertainty`/`change_log`
- [ ] `evidence_map.json` 每条证据含 `locator` + 逐字 `quote`，无编造数值/DOI/引用
- [ ] 冲突指标双侧记录并标 `source_conflict` / `conflict=true`
- [ ] 同一输入重复运行结果一致（时间戳除外）
- [ ] `python3 -B scripts/validate.py --output /app/output` 输出 `ok`
- [ ] 产物可打开、可编辑：`.md`/`.json` 均为 UTF-8 文本

## 对照评分维度的映射

| 评分维度 | Skill 落点 | 核对方式 |
|---|---|---|
| 真实困难 | 定位"取数值/论断要回原文翻找"这一高人工环节 | task.md 说明原做法卡点 |
| 开发理由 | 选择"证据溯源工作台"形式，逐字 quote + locator | SKILL.md 角色段 |
| 新增能力 | 自动生成 corpus/evidence_map/comparison | 换一份材料重跑可复现 |
| 结果可靠 | 每条结论可指回原材料逐字片段 | validate.py + 回原文 |
| 真实使用 | 产物可直接并入综述/史料整理 | research_note.md 引用证据 ID |

## 降级策略（禁止编造）

1. **缺材料**：`status=insufficient_evidence`，`pending_human` 列出缺口，
   不填充示例结论。
2. **缺软件**：脚本仅用标准库；若标准库仍不可用，写最小合法 result.json
   并写 `limitations`，不得伪造结果。
3. **单文件超限/不可解析**：跳过该文件，记入 `degradations`，继续处理其余。
4. **冲突数据**：双侧原文都保留，标 `source_conflict`，交人工裁决。
5. **无法确认的数值/引用/DOI**：写 `not_reported` 或 `pending_human`，
   绝不补全。
6. **不确定状态**：宁可 `partial`/`insufficient_evidence`，不标 `ok`。

## 常见失败与处理

| 现象 | 处理 |
|---|---|
| `--input` 目录不存在 | `input_error`，写最小 result.json，退出码 0 |
| case.json 缺 `output_contract` | 用默认契约字段回填 |
| 材料是图片/PDF 无法抽文字 | 记为 `degradations`，提示人工转文本 |
| 同一指标两来源数值不一致 | 均保留 + `source_conflict`，不擅自选一个 |
