# 评分维度核对清单（100 分）

本清单把题目 4 个评分维度拆成可逐条勾选的核对项。SKILL 执行时对照本节自检，并据此在 `result.json` 的 `scoring` 字段给出证据与状态（`supported` / `partial` / `pending`）。

## 1. 科研问题与插件价值（30 分）

- [ ] 真实困难（15）：能从原始材料中读出成员共同研究什么、配合在哪一步出问题、对研究有什么影响。
  - 检查 `result.json` 的 `friction` / `parties` / `handoff_artifact` 是否来自材料，而非凭空填写。
  - 若材料只给标题没有正文：`status=partial`，把缺口写进 `uncertainty`。
- [ ] 开发理由（15）：能说明哪项协作操作值得接入 DSH，而不是"做一个通用工具"。
  - 在材料中找原有共享工具/脚本/Skill 的线索（共享目录、Excel 对表、OMERO、脚本等），并把该句写入 `scoring.development_rationale`。
  - 找不到工具线索时如实标 `not_reported`，不硬凑。

## 2. 插件解决问题的能力（30 分）

- [ ] 新增能力（15）：一位成员留下的材料/证据/方法，另一位能通过插件接着使用、核对或补充。
  - 核对插件 `operation`（merge_screening / verify_crop / review_handoff）是否对应案例环节。
  - 产物中要有"输入→合并/核对→输出"的闭环，而不是只有说明文字。
- [ ] 结果可靠（15）：共同产物及各自贡献可以核对，换一份适用材料或修订一次仍能走通。
  - 引擎确定性、纯标准库；样例可复跑（`python plugin/scripts/main.py --config plugin/config.json` 退出码 0）。
  - 换材料：只需替换 `plugin/sample/input/` 下的 JSON，结论重新生成、互不污染。

## 3. 真实使用与科研收益（40 分）

- [ ] 实际使用（20）：有至少一位实际合作者使用插件完成自己那一步的记录或产物。
  - 无佐证时一律 `pending`，并把"需合作者批注/修订记录/共同产物"写入 `pending_human`。
  - 严禁把生成的脱敏样例当作实际使用证据。
- [ ] 实际改善（20）：对照原协作过程，能核实减少了追问、返工或错用，或共同完成了原本难以完成的任务。
  - 需要"前-后"对照证据；缺证据同样 `pending`，不估计、不虚构分数。

## 4. 结果包完整性（不单独计分，但影响可复核性）

- [ ] `result.json` 含 `case_id`、`status`、题目 `output_contract` 全部字段，以及 `sources` / `uncertainty` / `change_log`。
- [ ] `sources` 每条有 `locator` + 逐字 `quote`；冲突信息两个来源都记录并标 `source_conflict`。
- [ ] 产物文件（`plugin/`、`README.md`、`plugin_design.md`、`evidence_map.json`）真实存在且路径与 `deliverables` 一致。
- [ ] `change_log` 记录骨架落盘与每次增量改动；`runtime` 记录耗时与 Python 版本。

## 5. 判定建议（供自检，不对外输出分数）

- 材料完整且模式命中、样例自检通过 → `status=ok`；仅"实际使用/改善"待补 → 仍 `ok`，但 `scoring` 相应项 `pending`。
- 材料只够判断环节、不足以支撑全部证据 → `status=partial`。
- 材料为空或无法解读 → `status=insufficient_evidence`；输入目录不存在 → `status=input_error`。
