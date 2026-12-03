---
name: sci-repro-verify
description: 科研复现核验 Skill：材料定位、环境与参数复原、代码运行、结果对比与差异归因，输出带 locator+quote 证据溯源且同输入字节一致的确定性 result.json。当需要把论文声明与包内可运行代码对齐、按声明容差核对指标并解释差异时使用。
version: 1.0.0
---

# sci-repro-verify：论文复现核验与差异归因

## 1. 角色与何时使用

把一份科研论文与包内可运行的候选数值方法对齐，走完"材料定位 → 环境配置 → 参数复原 → 代码运行 → 结果比较 → 差异归因 → 复现结论"闭环，交付能回到原文证据、可被他人独立复核的确定性 `result.json`。四个硬问题贯穿全程：

- 找得齐：论文声明的代码、数据、参数、依赖、许可证定位到具体版本，缺失项显式登记，不默默跳过。
- 跑得对：运行环境与关键参数按论文复原，不按仓库默认值或本机习惯随手一设。
- 对得上：复现指标与论文表图可比，偏差落在事先声明的容差内。
- 讲得清：差异归因到环境、数据、实现或论文描述不足等具体原因，结论他人可按记录复核。

适用：复现题中的材料清单、环境快照、参数复原、指标验算、差异归因、复现报告生成。
不适用：无需回原文证据的泛化问答；纯聊天式改稿。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`；论文 PDF、图片、代码、日志、数据等材料也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数，代码按扩展名。
- 工作目录 `/app/work`（临时，manifest 等）；最终产物写 `/app/output/`。
- case.json 可能缺 output_contract：此时缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 脚本在 Skill 包根目录 `/skills/weekly-skill` 下用相对路径调用：

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
```

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层包含：

- `case_id`：字符串（来自 case.json；缺失时用 `case-<sha256前12>` 兜底）；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- case.json `output_contract` 的全部字段（原样键名，缺值给 `null`/`[]`，未知字段保留）；
- `sources`：数组，每项含 `locator`（页码/区块/段落/文件行，如 `p3.col2.b12`、`materials/method_a.py#L12`）与 `quote`（逐字原文），可加 `page`/`type`；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：需人工接管条目；另含 `errors` / `degradations` / `limitations`；
- `change_log`：确定性变更记录（step/action/status/digest）；
- `runtime`：引擎版本、python 版本、输入清单与 `input_digest`（无挂钟时间，保证复现）。

另产 `report.md`（人类可读摘要）与 `materials.csv`（path/kind/size/sha256 清单）。关键结论、数值、图元必须能回到材料中的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。** 骨架由 `scripts/main.py` 确定性生成，后续用 `--merge` 幂等合并增量，任何异常都不会留下空产物。

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | 运行 `scripts/main.py` 写 result.json 骨架 + report.md + materials.csv + /app/work/manifest.json |
| 1 材料清单 | 3–7 min | ≤14 | PDF + 代码 + 骨架 | pdf-text-tool 逐页提取正文/表格/公式块，ocr-tool 处理扫描页；形成材料清单与缺失登记（找得齐） |
| 2 环境与参数 | 7–11 min | ≤18 | 正文/附录/代码 | 提取依赖、版本、随机种子、关键超参；标注参数三类来源（论文明确/代码推断/自行设定），解决冲突（跑得对） |
| 3 运行与比较 | 11–14 min | ≤20 | 代码 + 参数 | scientific-python 运行两份候选数值方法，记录命令、日志、指标；与论文表图按声明容差对比，归因差异（对得上、讲得清） |
| 4 定稿 | 14–15 min | ≤6 | result.json | 写复现结论，`verify.py` 自检，`--merge` 最终合并落盘 |

- 阶段 0：读 case.json 与 task.md，运行 bootstrap；坏 JSON/缺输入自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：用 pdf-text-tool 提取 PDF 文本与坐标块；扫描件用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：参数冲突不静默择一：两项都记，标 `source_conflict`，给出取值依据与容差。
- 阶段 3：运行失败、依赖冲突、算力不足、评价脚本缺失分别登记到 errors/limitations，不伪造运行记录。
- 阶段 4：verify.py 退出码非 0 时修复后重跑；selftest.py 校验确定性。
- 每次落盘用 `--merge`，不直接手改 result.json，保证变更可追踪、幂等、确定性。

## 5. 自检清单（对照评分维度逐条勾选）

- [ ] result.json 存在且为合法 JSON：case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log、runtime（调用与易用）。
- [ ] 材料清单覆盖论文正文/附录/仓库代码/数据/依赖/许可证，缺失项登记到 not_reported/pending_human（找得齐）。
- [ ] 环境与关键参数按论文复原，参数三类来源标注齐全，冲突标 source_conflict（跑得对）。
- [ ] 两份候选数值方法真实运行，记录命令/环境/种子/日志/指标，不编造运行（跑得对）。
- [ ] 指标与论文表图按声明容差对比，波动与方法性差异分开（对得上）。
- [ ] 差异归因到环境/数据/实现/论文描述不足，结论分级（可复现/部分/不可复现）有依据（讲得清）。
- [ ] 每个数值/结论都有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] status 四态诚实；未报告不编造；缺软件/缺数据写 limitations（完整性、诚实性）。
- [ ] 空输入/坏 JSON/缺输入三种各降级为合法结果（异常处理）。
- [ ] 同输入两次运行 result.json 字节一致（确定性，见第 7 节）。
- [ ] 交付前 `scripts/main.py --help`、`verify.py --help`、`selftest.py` 与 verify 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略

- 缺 PDF/材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列缺口，不编造章节与数值。
- 坏 JSON/坏编码：记入 errors/degradations，继续处理其余材料；单文件 >2MB 跳过正文读取仅记清单。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（OCR、科学计算、网络不可用）：标 `missing_software`，用可用工具降级为 partial。
- 依赖冲突、算力不足、数据需申请、评价脚本缺失、结果对不上：分别登记，不强行归因。
- 写盘失败：降级写最小合法产物到 `/app/work/result.minimal.json`，不让进程崩溃。
- 任何中途异常都不留空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 确定性契约（本版重点）

- 同一输入目录、同一参数两次运行，`result.json`/`report.md`/`materials.csv` 必须字节一致。
- 实现约束：JSON 用 sort_keys 稳定序列化；文件与键遍历先排序；禁止随机数与挂钟时间戳；change_log 由最终状态确定性重算；merge 用列表整体替换保证幂等。
- Agent 侧同样遵守：sources/uncertainty/pending_human 数组按 locator 稳定排序，不含时间戳，重复字段用原文固定写法。
- 验证：`python3 -B scripts/selftest.py` 覆盖空输入、坏 JSON、缺输入、缺契约、常规输入、确定性、merge 幂等七项，全过退出码 0。

## 8. 交付前自检命令

```bash
python3 -B scripts/main.py --help
python3 -B scripts/verify.py --help
python3 -B scripts/selftest.py
```

参考 `references/checklist.md`（七环节可勾选清单与容差约定）与 `references/contract.md`（schema 与状态语义）。
