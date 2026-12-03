# 自检与降级检查清单

提交/交付前逐条核对；括号内标注对应的评分维度。

## 产物完整性

- [ ] `result.json` 含 `case_id`、`status`、题目 `output_contract` 的全部字段（缺值 `null`/`[]`，不改名不删键），并含 `sources`/`uncertainty`/`change_log`。（结果可靠）
- [ ] `plugin/SKILL.md` frontmatter 有 kebab-case `name` 与 `description`，可被 DSH 发现加载。（开发理由）
- [ ] `artifact.md`、`evidence_map.json`、`plugin/README.md` 存在且可打开、可编辑。（新增能力）

## 证据溯源

- [ ] 每条关键结论/数值都能指回材料的逐字片段（`locator` + `quote`），写入 `evidence_map.json`。（结果可靠）
- [ ] 冲突信息不隐藏：双方不一致处全部列出并标 `disagreement`。（新增能力）
- [ ] 无虚构 DOI、引用、数值、评测分数；缺失写 `pending_human`/`not_reported`。（结果可靠）

## 真实困难与价值

- [ ] 能说清成员共同研究什么、配合在哪一步出问题、对研究有何影响。（真实困难）
- [ ] 能说明哪项协作操作值得接入 DSH，而非一次性脚本。（开发理由）

## 健壮性（三种情况各跑一次）

- [ ] 空输入目录：退出码 0，写 `insufficient_evidence`，不抛异常。
- [ ] 坏 JSON / 坏编码：记录到 `errors`/`degradations`，继续处理其余材料。
- [ ] 缺参数：`--input/--output/--work` 缺省指向 `/input`、`/app/output`、`/app/work`。

## 确定性

- [ ] 同一输入两次运行，`result.json` 与 `artifact.md` 内容一致（无随机因素）。

## 降级策略（缺数据/缺软件时）

- [ ] 缺材料：`status` 用 `partial`/`insufficient_evidence`，`uncertainty` 说明缺什么，禁止编造。
- [ ] 缺 Python 标准库以外依赖：脚本只 import 标准库，不安装第三方包。
- [ ] 写盘失败：降级为最小合法 `result.json`（`case_id`+`status`+空数组），进程退出码 0。
- [ ] 契约缺字段：回填 `null`/`[]`，不猜值。

## 提交前自检命令

```bash
python3 -B scripts/main.py --help                          # 退出码 0
python3 -B scripts/main.py --input /input --output /app/output --skeleton-only
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json'))
assert r.get('case_id') is not None or r.get('status') == 'insufficient_evidence'
assert r.get('status') in {'ok','partial','insufficient_evidence','input_error'}
assert isinstance(r.get('sources'), list) and isinstance(r.get('uncertainty'), list)
print('ok', r['status'])
PY
```
