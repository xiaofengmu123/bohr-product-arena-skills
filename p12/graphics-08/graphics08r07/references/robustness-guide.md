# 鲁棒性设计规范（本版定向强化）

本文件说明「空输入、坏 JSON、缺参数、超大文件」等故障如何被检测、降级与记录，
是 `core_impl.py` 中 GUARDRAILS、降级阶梯与 Outcome I/O 的书面依据。

## 1. 设计原则

1. **任何单点故障都不允许崩溃**：读文件、解 JSON、解析表、渲染、导出、写盘，
   每一环都返回结构化 Outcome，绝不把异常抛到主流程之外。
2. **故障必须可见**：发生了什么、降级到哪一级、做了什么恢复，写入
   `result.json` 的 `degradations` / `errors` / `uncertainty` / `robustness`。
3. **诚实降级优于伪造**：缺误差列就不画误差线，缺 n 就不标注 n，缺渲染器就
   不产出 PNG/PDF，并在对应字段写明原因。
4. **确定性**：无随机数，固定调色板，稳定排序，同一输入两次运行结果一致。

## 2. Outcome I/O 约定

| 函数 | 返回 | 关键字段 |
|-|-|-|
| `read_bytes_safe` | dict | ok, data, size, truncated, error, recovery |
| `decode_bytes_safe` | dict | ok, text, encoding, error, recovery |
| `read_text_safe` | dict | ok, text, encoding, size, truncated, error, recovery |
| `read_json_safe` | dict | ok, data, parse_error, encoding, size, truncated |
| `write_text_atomic` / `write_json_atomic` | dict | ok, path, error |
| `write_json_failsafe` | dict | ok, path, error, fallback_from/attempt |

坏 JSON 不再静默返回 `None`：`read_json_safe` 保留 `parse_error`（含行号/列号），
供 `degradations` 回填。坏编码按 `utf-8-sig → utf-8 → gb18030 → big5 → latin-1`
顺序回退，最后用 utf-8 替换解码兜底，并记录 `recovery`。

## 3. 资源护栏（GUARDRAILS）

| 键 | 默认 | 触发行为 |
|-|-|-|
| `max_file_bytes` | 2MB | 读取前缀，记录 truncated；CSV 末行不完整时丢弃短尾行 |
| `max_materials` | 64 | 超出只处理前 64 个并记录 |
| `max_rows` | 5000 | 截断保留前 5000 行并记录 |
| `max_cells_per_row` | 200 | 截断列并记录 |
| `max_cell_chars` | 2000 | 截断单元格字符并记录 |
| `max_text_preview` | 240 | 不可解析文本保存前 240 字预览 |
| `subprocess_timeout` | 180s | 外部渲染器超时按失败处理 |
| `max_json_depth` | 24 | 内嵌 JSON 递归深度上限 |

每次触发都记录「实际值 vs 上限」，写入 `degradations` 与 `robustness.violations`。

## 4. 降级阶梯（degradation_level）

| 级别 | 名称 | 判定 | 典型 status |
|-|-|-|-|
| 0 | full | 数据、误差、n 齐全且导出成功 | complete（导出失败则 partial） |
| 1 | minor | 数据齐全但误差类型未标明 | complete + uncertainty |
| 2 | partial | 有数据但缺误差列或 n 列 | partial |
| 3 | minimal | 有输入但未解析出可用数据表 | partial（空数据占位 SVG） |
| 4 | blocked | 无输入或输入目录不可读 | insufficient_evidence / input_error |

`classify_degradation()` 只依据输入事实（有无输入、有无数据、有无误差/n、
误差是否未标明、导出是否成功）计算等级，`decide_status()` 再把等级映射为 status。

## 5. 各故障场景的落盘承诺

| 场景 | 不崩溃 | 产物 | 记录位置 |
|-|-|-|-|
| 空输入目录 | 是 | result.json（骨架） | uncertainty + degradation_level=4 |
| 坏 case.json | 是 | result.json + 可能出图 | degradations |
| 坏材料 JSON | 是 | result.json | degradations |
| 坏编码文件 | 是 | result.json + 出图（回退解码） | degradations/recovery |
| 超大文件 | 是 | result.json + 前缀解析出图 | degradations + truncated |
| 缺误差/n 列 | 是 | result.json + SVG（无误差线/n） | uncertainty + level=2 |
| 缺参数 | 是 | 帮助文本，退出码 0 | — |
| 缺渲染器 | 是 | result.json + SVG | export_files=failed + note |
| 写盘失败 | 是 | 回退到 work_dir 写 result.json | robustness.violations |
| 未预期异常 | 是 | result.json（status=failed） | errors |

## 6. 与参考实现的取舍差异

- 参考实现倾向「一次性读全文件、坏 JSON 返回 None、超大文件整体跳过」；本版改为
  「前缀解析 + Outcome 携带错误细节 + 形式化降级阶梯」，在信息损失更小的前提下
  保证不崩溃。
- 本版把 `robustness` 作为 `result.json` 的一等字段（护栏快照、等级、恢复、违规），
  使审阅者无需读代码即可判断降级是否诚实。
- 本版 selftest 覆盖九类故障，而非仅三类正常/空/坏 JSON。
