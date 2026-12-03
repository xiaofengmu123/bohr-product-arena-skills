# 自检清单（提交 / 交付前逐条勾选）

本清单与官方评分维度一一对应。交付前在干净环境（不同机器或不同 Python 版本）逐条核验。

## A. 科研问题与插件价值（30 分）

- [ ] A1 材料能说明"原做法卡在哪里"：输入材料里能读到具体困难（漏证据 / 引错数值 / 大量人工翻原文）。
- [ ] A2 SKILL.md「角色与何时使用」写明了这一步为什么值得自动化，而不是泛泛而谈。
- [ ] A3 选用的 Skill 形式（确定性脚本 + 模型综合）与该任务匹配：确定性负责不漏、不编造，模型负责可读综合。

## B. 插件解决问题的能力（30 分）

- [ ] B1 换一份适用材料仍能跑通：`python3 -B scripts/main.py` 在新输入上退出码为 0。
- [ ] B2 每条关键结论/数值都能回到原材料：`result.json` 的 `fact_table` 每项都有 `locator` + 逐字 `quote`。
- [ ] B3 主产物可打开、可编辑：`analysis.md` 存在且为合法 Markdown，`result.json` 可被 `json.load` 解析。
- [ ] B4 冲突或缺失不隐藏：冲突/缺失写入 `uncertainty` 或 `pending_human`，状态如实为 `partial` / `insufficient_evidence`。

## C. 真实使用与科研收益（40 分）

- [ ] C1 有脱敏样例和实际产物随插件交付（`README` 说明从哪启动、怎么用样例跑完并核对）。
- [ ] C2 复核成本已计入：核对一次证据只需打开 `analysis.md` 的 locator，不用重翻全文。
- [ ] C3 收益可量化或可演示：用样例说明与原做法相比减少的错误/人工步骤。

## D. 健壮性（三组异常各跑一次）

- [ ] D1 空输入目录：退出码 0，`status=insufficient_evidence`，不抛异常。
- [ ] D2 坏 JSON / 坏编码：错误记入 `errors` / `degradations`，其余材料继续处理。
- [ ] D3 缺参数：`--input/--output/--work` 缺省指向 `/input`、`/app/output`、`/app/work`。
- [ ] D4 重复运行一致：同一输入两次运行 `result.json` 的关键字段一致（无随机数、无时间依赖的排序）。

## E. 格式与契约

- [ ] E1 `result.json` 含 `case_id`、`status`，并原样回填题目 `output_contract` 的全部字段。
- [ ] E2 额外字段齐全：`sources`、`uncertainty`、`change_log`、`runtime`、`errors`、`degradations`、`pending_human`。
- [ ] E3 前 3 分钟已落盘一版骨架（`change_log` 里可见 `skeleton` 步骤），之后只做增量改进。
- [ ] E4 总文件数 ≤ 14，总体积 ≤ 1.2 MB，脚本仅用标准库。

## 快速验证命令

```bash
python3 -B scripts/main.py --help                      # 退出码 0
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json', encoding='utf-8'))
assert r.get('case_id') and r.get('status') in {'ok','partial','insufficient_evidence','input_error'}
assert isinstance(r.get('fact_table'), list)
print('ok', r['status'], r['case_id'])
PY
```
