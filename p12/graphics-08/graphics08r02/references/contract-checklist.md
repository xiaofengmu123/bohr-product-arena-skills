# 输出契约与自检清单（contract-checklist）

## 1. result.json 字段语义

| 字段 | 类型 | 语义 | 必填 |
|-|-|-|-|
| `case_id` | string | 案例标识，缺失填 `unknown` | 是 |
| `status` | string | `complete`/`partial`/`failed`，如实 | 是 |
| `primary_outputs` | list | 主产物路径+kind | 是 |
| `editable_source_files` | list | 可编辑源文件（SVG 分层） | 是 |
| `export_files` | list | PNG/PDF 导出记录，含 ok/tool/note | 是 |
| `provenance` | list | 图元↔证据映射 | 是 |
| `evidence_map` | list | 每条含 locator + quote | 是 |
| `sources` | list | 材料来源与用途 | 是 |
| `uncertainty` | list | 缺口、冲突、需人工项 | 是 |
| `pending_human` | list | 需人工决定项 | 是 |
| `errors` | list | 硬错误 | 是 |
| `degradations` | list | 降级/警告 | 是 |
| `change_log` | list | 时间+动作+说明 | 是 |
| `runtime` | object | started_at/case_keys/finished_at | 是 |
| `<contract 键>` | any | 原样回填 output_contract 全部键 | 是 |

数组为空时必须在 `uncertainty` 说明原因，不得静默省略；未知契约键不改名、
不删除，缺值给 `null`/`[]`。

## 2. evidence_map 规范

每条必须含：`id`、`claim_kind`、`claim`、`source_ref`、`locator`
（结构化定位：table/row/columns）、`quote`（逐字源单元格，逗号拼接）、
`status`、`basis`、`maps_to`（指向图元 id）、`notes`。

`status` 五态：`confirmed` / `inferred` / `pending_human` / `conflict` /
`not_reported`。`quote` 保留源单元格原文，不做数值重格式化。

## 3. 产物可打开性检查（validate 逐项执行）

1. result.json 可解析且含 case_id/status；
2. `editable_source_files`、`export_files` 指向的文件存在；
3. figure.svg 能被 XML 解析；
4. figure.png 前 8 字节为 `\x89PNG\r\n\x1a\n`；
5. evidence_map 每条都有 locator 与 quote；
6. status 与产物/错误一致（有图无错→complete，有图有错→partial，
   无图→failed）。

## 4. 时间预算与早落盘检查

- [ ] 前 3 分钟已调用 scaffold/run 写出 `status=partial` 的 result.json；
- [ ] 后续阶段只增量修改，不在最后一次性重写；
- [ ] 总预算 900 秒 / 64 次请求，阶段拆分 8/20/20/16 有据可查；
- [ ] 超时或请求超限时保留合法 partial 产物并如实置 status。

## 5. 降级检查（对应评分维度「可靠体验」）

| 场景 | 要求 |
|-|-|
| 空输入目录 | 退出码 0，写合法结果（unknown/partial），不抛异常 |
| 坏 JSON / 坏编码 | 记录 errors/degradations，继续处理其余材料 |
| 缺 PDF 文本层 | sources 标「解析失败/需人工复核」 |
| 缺渲染器 | PNG 纯 Python 兜底；PDF 记 `ok=false`+reason，不伪造 |
| 缺误差或 n | uncertainty 记 not_reported，不脑补 |
| 重复运行 | 固定种子/确定性抖动，两次运行结果一致 |

## 6. 提交前最终自检

```bash
python -B scripts/main.py --help                 # 退出码 0
python -B scripts/selftest.py                    # 退出码 0
python -B scripts/main.py run --input /input --out /app/output --work /app/work
```

- 空目录、坏 JSON、正常宽表、内嵌长表各跑一次（selftest.py 已覆盖）。
- 主产物存在、SVG 可解析、PNG 魔数正确、result.json 字段完整。
- 不预写正式答案；GitHub 链接经未登录浏览器验证后放 `GITHUB_URL.txt`
  提交目录根（评审项，不属于 Skill 包本体）。
