# 鲁棒性规范（robustness-spec）

本文件定义本包的故障处理契约：错误分类、资源上限、退出码、原子写盘与故障矩阵。
核心原则：**任何异常都转化为可读记录，而不是进程崩溃或 traceback。**

## 1. 错误分类（二分类）

| 字段 | 语义 | 例子 | 对 status 的影响 |
|---|---|---|---|
| `errors[]` | 阻塞主产物的硬错误 | case.json 不可解析且无法识别案例、result.json 不可写 | 无图元时置 `failed` |
| `degradations[]` | 已恢复/已绕过的软降级 | 超大文件跳过、坏编码替换、缺渲染器 | 不阻断，写入后继续 |

额外维度：`uncertainty[]`（科学不确定性：材料矛盾/缺数据）、`pending_human[]`
（必须人工决策项）。四者不混用：工程故障进 errors/degradations，科学缺口进
uncertainty/pending_human。

## 2. 资源上限（防内存失控）

| 对象 | 上限 | 超限处理 |
|---|---|---|
| 普通文本 / JSON | 2 MB | 跳过并记录「超大文件跳过」 |
| SVG / GraphML | 8 MB | 跳过并记录 |
| PDF / 位图 | 16 MB | 跳过并记录 |
| 材料文件数 | 200 | 超出部分跳过 |
| PDF 抽取页数 | 200 | 只取前 200 页并标注 |
| 图节点 / 边 | 600 / 3000 | 截断归一 |
| 外部工具超时 | 180 s | 判定失败并降级 |

任何读取都**先看大小再读**，绝不把超大文件整体载入内存；文本读取设置 `limit`
参数，读到上限即截断并标记 `truncated`。

## 3. 退出码

| 退出码 | 含义 | 触发 |
|---|---|---|
| 0 | 成功或优雅降级（错误已记录） | 绝大多数情况 |
| 1 | validate 发现契约错误 | result.json 缺字段/缺产物/缺 locator/quote |
| 2 | 用法/输入错误 | 缺 `--spec`/`--svg`/`--result`、spec 不可解析、SVG 不存在 |

`main.py` 顶层捕获 `SystemExit`（argparse 缺参数）与一切 `Exception`，打印
`{"ok":false,"error":...}` 后返回对应退出码，**绝不抛 traceback**。

## 4. 原子写盘

`save_json` 流程：序列化（`ensure_ascii=False, indent=2, sort_keys=True`）→ 写
`<path>.tmp` → `os.replace` 原子替换。`os.replace` 失败时回退直接写并返回错误串；
两次都失败则记录 degradation，但主流程不中断。这保证任何时刻落盘的 result.json
都是完整合法 JSON，不会出现半截文件。

## 5. 故障矩阵

| 场景 | 期望行为 | 结果 status |
|---|---|---|
| 空输入目录 | scaffold 写 partial 骨架，case_id=unknown，列出缺口 | partial |
| case.json 坏 JSON / 顶层非对象 | 降级 case_id=unknown，errors 记录解析原因 | partial |
| 缺 case.json / task.md | warnings 记录，不假设固定文件名，尽力发现替代文件 | partial |
| 超大文件 | 跳过并写 degradations，其余材料照常处理 | 视其余材料 |
| 错类型 JSON 图（nodes 是字符串等） | `_as_list` 归一为空，不崩溃，uncertainty 记录图结构 | insufficient_evidence |
| 来源图格式未知 / 解析失败 | 空图 + warnings，不崩溃 | insufficient_evidence |
| PDF 无文本层 / 缺 pdftotext | 标注 OCR 需复核，继续处理其他材料 | partial/complete |
| 位图来源图 | 标注需视觉/OCR 识读，不自动编造节点 | 视其余材料 |
| 缺渲染器（rsvg/inkscape/cairosvg/magick） | export_files 记 failed+reason，保留 SVG | partial |
| 无图元 | 渲染合法空 SVG（带「材料不足」标注），status 诚实 | insufficient_evidence |
| 两次运行 | 科学产物字节一致；时间字段由 SKILL_FROZEN_TIME 冻结 | 同 status |

## 6. 参数契约

- 所有子命令都有缺省 `--input /input`、`--out /app/output`、`--work /app/work`。
- `render` 必须 `--spec`、`--svg`；`export` 必须 `--svg`；`validate` 必须 `--result`；
  缺参数由 argparse 捕获为退出码 2。
- 未知/多余参数同样由 argparse 处理，不会静默忽略后继续。

## 7. 诚实标注（禁止事项）

- 不伪造 PNG/PDF：渲染器缺失时 `status="failed"` 且给出工具与原因。
- 不编造 case_id、实体名、关系、方向、数值、单位、DOI、评测分数。
- 所有 limitations 写入 uncertainty/change_log；`status=complete` 仅当图元存在、
  导出无失败且 validate 通过时才成立。
- 自检必须覆盖九类故障（正常/确定性/空输入/坏 JSON/缺参数/超大文件/错类型 JSON 图/
  导出降级/pipeline），交付前 `python -B scripts/selftest.py` 退出码 0。
