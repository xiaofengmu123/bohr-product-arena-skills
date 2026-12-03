# 自检清单（交付前逐条核对）

## A. 可运行性

- [ ] `python3 -B scripts/main.py --help` 退出码为 0
- [ ] `python3 -B scripts/main.py run --input <样例> --output <out>` 正常返回
- [ ] 空输入目录返回 `insufficient_evidence` 且退出码为 0
- [ ] 坏 JSON / 坏编码被记录到 `errors`/`degradations`，不崩溃
- [ ] 缺 `--input/--output/--work` 时缺省指向 `/input`、`/app/output`、`/app/work`

## B. 产物完整性

- [ ] `/app/output/result.json` 存在且 JSON 合法
- [ ] `result.json` 含 `case_id` 与 `status`（四值之一）
- [ ] 题目 `output_contract` 的每个字段都在 result.json 顶层，缺值给 `null`/`[]`
- [ ] 含 `sources` / `uncertainty` / `change_log`
- [ ] `plugin_design.md`、`evidence_map.json` 已生成

## C. 评分维度对应

| 评分维度 | 分值 | 检查点 |
| --- | --- | --- |
| 科研问题与插件价值 | 30 | 设计中有真实困难（15）+ 开发理由（15），并回指材料 |
| 插件解决问题的能力 | 30 | 设计中有新增能力（15）+ 结果可靠（15），证据可回到原文核对 |
| 真实使用与科研收益 | 40 | 设计中有实际使用（20）+ 实际改善（20）；无使用证据须如实降级 |

## D. 证据与诚实性

- [ ] 每个关键结论有 `locator` + 逐字 `quote`
- [ ] 冲突信息并列记录并标 `source_conflict`
- [ ] 无虚构引用 / DOI / 数值；缺失写 `pending_human` 或 `not_reported`
- [ ] 材料不足时 `status=insufficient_evidence`，不编造章节

## E. 时间与增量改进

- [ ] 前 3 分钟内已落盘一版 `result.json` 骨架（`bootstrap`）
- [ ] 之后只做增量改进，每次改动记入 `change_log`
- [ ] 总请求数 ≤64，总时长 ≤900s

## F. 终检命令

```bash
python3 -B scripts/main.py check --output /app/output
python3 -B scripts/main.py finalize --output /app/output
```

两条命令都应退出码 0；`finalize` 输出的 status 与产物实际内容一致。
