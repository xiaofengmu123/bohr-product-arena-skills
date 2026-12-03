# 自检与评分映射检查清单

按题面满分 100 分三维度逐条核对；每条只有“勾选”或“留空”，不允许“半勾”。留空项必须在 `result.json.degradations` 或 `pending_human` 里写明原因。

## 一、科研问题与插件价值（30 分）

- [ ] 真实困难(15)：`problem.shared_goal` 说明成员共同研究什么；`problem.friction_point` 定位配合在哪一步出问题；`problem.research_impact` 说明对研究的影响。三者各有一条逐字证据。
- [ ] 开发理由(15)：`rationale.existing_tools` 点名原有共享工具/脚本/Skill；`rationale.dsh_value` 说明哪一项协作操作值得接入 DSH，而非泛泛“提升效率”。
- [ ] 材料闭环：分析所用事实全部能从 `/input` 材料追溯，无“显然如此”式的未来源断言。

## 二、插件解决问题的能力（30 分）

- [ ] 新增能力(15)：`capability.handoff` 写明一位成员留下了什么材料/证据/方法；`capability.reuse` 写明另一位如何**接着使用、核对或补充**（不是重做一遍）。
- [ ] 结果可靠(15)：`reliability.attribution` 说明共同产物与各自贡献可核对；`reliability.reproducibility` 说明换一份适用材料或修订一次仍能走通。
- [ ] 确定性产物：文献合并（`merge_screen.py`）或配图核对（`verify_figure.py`）的 CSV/MD 产物存在、格式合法、可复现。

## 三、真实使用与科研收益（40 分）

- [ ] 实际使用(20)：`usage.collaborator_record` 指向至少一位实际合作者完成的记录或产物；`deliverables` 含 `collaborator` 类文件。
- [ ] 实际改善(20)：`improvement.before/after` 对照原协作过程；`improvement.measured_gain` 写明可核实的减少追问/返工/错用，并计入整理、核对、维护成本后收益仍成立。
- [ ] 诚实性：协作若全由作者模拟，`usage` 与 `improvement` 标 `not_reported`，不得虚构“实际使用”得分。

## 四、契约与健壮性（跨维度，一票影响）

- [ ] `result.json` 是合法 JSON，`json.load` 可解析，含 `case_id` 与全部契约键。
- [ ] `status` 取值合法且诚实：材料不足就 `insufficient_evidence`，不硬填。
- [ ] `evidence_map.json` 与 `result.json` 一致：每条结论对应 locator + 逐字 quote。
- [ ] 冲突不隐藏：同指标多来源不一致时全部记录并标 `source_conflict`。
- [ ] 空输入目录：退出码 0，写 `insufficient_evidence`，不抛异常。
- [ ] 坏 JSON/坏编码：捕获入 `errors`/`degradations`，其余材料继续处理。
- [ ] 可复现：同一输入重跑两次，产物内容（除 `runtime` 时间戳）一致；`scripts/*.py --help` 均退出码 0。
- [ ] 不编造：无虚构分数、DOI、引用、数值；缺失写 `pending_human`/`not_reported`。

## 五、交付前自检命令

```bash
python3 scripts/main.py --help
python3 scripts/merge_screen.py --help
python3 scripts/verify_figure.py --help
python3 scripts/main.py scaffold --input ./demo/input --output ./demo/output --work ./demo/work
python3 scripts/main.py finalize --input ./demo/input --output ./demo/output --work ./demo/work
```

验证：`result.json` 可被 `json.load` 解析；`case_id` 非空；`status` 在四个合法值内；主产物文件存在。
