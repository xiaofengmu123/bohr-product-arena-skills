# contract-checklist.md — 输出契约字段语义与自检清单

## 1. result.json 字段语义

| 字段 | 必填 | 语义 |
|-|-|-|
| case_id | 是 | 来自 case.json 的 case_id/id/challenge_id；缺失填 unknown |
| status | 是 | complete / partial / failed；缺材料或缺导出件时如实降级 |
| primary_outputs | 是 | 主产物清单（版本化 SVG），每项 path + kind |
| editable_source_files | 是 | 可编辑源文件（figure.vN.svg），带 version |
| export_files | 是 | 仅**成功导出**的 PNG/PDF；失败尝试只进 degradations |
| version_history | 是 | v0→vN 版本链，每项 version/path/sha256/parent/touched_ids |
| provenance | 是 | 逐元素改动溯源：element/op/old/new/confirmed |
| sources | 是 | 基底图稿与所用材料，带 path 与 used_for |
| uncertainty | 是 | 缺数据/矛盾/需人工处，逐条给 reason/impact/mitigation |
| pending_human | 是 | 需人工确认的项；空则留 [] |
| errors / degradations | 是 | 异常与降级记录，不冒充完成 |
| change_log | 是 | 每次修改：time/action/version/touched_ids/detail |
| runtime | 是 | started_at + case_keys + skill 版本 |

**回填规则**：case.json 的 `output_contract` 中出现的键必须原样出现在 result.json，
未知键不得删除、改名；缺值给 null 或 []。各数组为空时在 uncertainty 或 errors 说明原因。

## 2. 早落盘规则（时间预算的硬约束）

- 总预算 900 秒、64 次模型请求。
- **前 3 分钟内必须运行 scaffold 落盘 status=partial 的 result.json**，即使材料未读；
  之后只做增量改进（inspect/apply/export/merge 每次写回相应字段，不重写整份骨架）。
- 任何中途异常都保留合法 partial 结果，不留下半成品文件。

## 3. 提交前自检清单（逐条勾选）

**结构完整性**
- [ ] SKILL.md 有 frontmatter（name/description/version）
- [ ] result.json 含 output_contract 全部字段 + status/sources/uncertainty/change_log
- [ ] scripts 只用标准库，路径相对，`python scripts/main.py --help` 退出码 0

**局部修改正确性**
- [ ] 只 patch 目标元素，未改元素 untouched_count 高、changed 收敛到目标
- [ ] 不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例/配色/标注与数据逐项一致，改动与请求一致

**版本保护**
- [ ] 原始输入未被修改，baseline sha256 与输入一致
- [ ] 每次编辑生成新版本，version_history 记录 sha256/parent/touched_ids
- [ ] 根元素带 data-version，文件内可溯源

**导出与诚实**
- [ ] 成功导出写入 export_files；失败只写 degradations，status=partial
- [ ] uncertainty/errors/change_log 如实记录 limitations，不编造

**可复现**
- [ ] 同输入重跑产出同 v1；连续修改得 v2、v3…
- [ ] `python -B scripts/selftest.py` 退出码 0

## 4. 异常处置速查

| 场景 | 处置 |
|-|-|
| 空 /input | scaffold 落 partial，case_id=unknown，uncertainty 说明 |
| 坏 JSON / 坏编码 | 容错读取，errors/degradations 记录，继续处理其余材料 |
| 缺渲染器 | SVG 保留，export_files 置空，degradations 记 reason |
| 仅栅格图 | 包 SVG 画布做叠加，sources 标“栅格叠加” |
| selector 无匹配 | 该 op 跳过 + warning，不整图重画 |
| 材料矛盾 | 双方都记 uncertainty，标 source_conflict 或 pending_human |
