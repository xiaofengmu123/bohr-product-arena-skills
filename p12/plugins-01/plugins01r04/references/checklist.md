# 交付前自检清单

按顺序逐条勾选；任何一条不通过都要回到对应步骤修正，而不是删除该项。

## A. 骨架与契约

- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] 前 3 分钟内已落盘 `result.json`，中途中断也有合法产物
- [ ] `result.json` 是合法 JSON，含 `case_id` 与 `status`
- [ ] `case.json` 中的 `output_contract` 全部键已回填，未改名/删除，缺值用 `null`/`[]`
- [ ] 未知键被保留，未误删

## B. 证据溯源

- [ ] `evidence_map.json` 存在，每项证据含 `locator` 与逐字 `quote`
- [ ] 每个关键结论/数值都能从 `evidence_map.json` 找到对应项
- [ ] 冲突信息未隐藏：同指标不一致的条目都在 `reliability.source_conflicts` 或 `candidate_conflicts`
- [ ] 无虚构 DOI/数值/引用；缺的填 `not_reported` 或 `pending_human`

## C. 分析与状态诚实

- [ ] `status` 与证据匹配：材料不足是 `insufficient_evidence`，未编造
- [ ] `research_problem`、`plugin_design`、`capability`、`reliability`、`real_use` 均已填或明确 `not_reported`
- [ ] `real_use` 无法证明时填 `not_reported` 并写入 `pending_human`，未虚构使用证据或评测分数
- [ ] `uncertainty` 列出所有推断性结论与无法判定的点

## D. 产物可打开、可复现

- [ ] `plugin/SKILL.md` 存在且有 YAML frontmatter
- [ ] `plugin/scripts/run.py` 仅用标准库，`python3 -B plugin/scripts/run.py --help` 可运行
- [ ] 文本类产物为 `.md`/`.json`，可编辑、可复核
- [ ] 重复运行同一输入，分析结果一致（确定性）

## E. 降级路径

- [ ] 空输入目录：退出码 0，写 `insufficient_evidence`，不抛异常
- [ ] 坏 JSON/坏编码：记入 `errors`/`degradations`，继续处理其余材料
- [ ] 缺参数：`--input`/`--output`/`--work` 缺省指向 `/input`、`/app/output`、`/app/work`
- [ ] 缺软件：`limitations` 如实标注，不假装成功
- [ ] 时间或请求耗尽：立即收尾并把未完成项写入 `uncertainty`/`pending_human`
