# 输出契约与自检清单

## 1. 输出契约（result.json）

`case.json` 中的 `output_contract`（也可能是 `outputContract` / `contract` /
`result_schema` / `output` 等键）是本题结果的唯一字段来源。铁律：**原样回填全部
契约键，缺值给 `null` / `[]` / `{}`，不改名、不删除未知键**；再叠加下列标准键。

标准键（无契约时同样输出）：

| 字段 | 语义 | 要求 |
|---|---|---|
| `case_id` | 案例标识 | 缺失填 `unknown`，禁止留空 |
| `status` | `complete`/`partial`/`failed` | 前 3 分钟先写 `partial`，终态如实 |
| `primary_outputs` | 主产物路径列表 | 每个含 `path` + `kind` |
| `editable_source_files` | 可编辑源（分层 SVG、真实文字） | `path`+`kind`+`layers`+`editable_text` |
| `export_files` | 导出件（PNG 有 IHDR、PDF 有 `%PDF-`） | `path`+`format`+`status`；失败记 `reason` |
| `content_map` | 逐文字元素映射（original→corrected→translation） | 与图面逐项一致 |
| `evidence_map` | 证据链 | 每条必含 `locator` + `quote`（逐字） |
| `sources` | 材料来源 | `ref`+`path`+`used_for` |
| `uncertainty` | 不确定/缺口 | 空时写清原因，不静默省略 |
| `pending_human` | 待人工确认项 | 同上 |
| `errors` / `degradations` | 错误与降级 | 异常必须留痕 |
| `change_log` | 操作日志 | 每步追加 `time`+`action`+`detail` |
| `runtime` | `started_at`、`contract_fields` | 记录契约键供校验 |

脚本侧：`scaffold` 抽取契约并落骨架；`validate` 校验契约键不缺漏、SVG 可解析、
PNG/PDF 签名合法、evidence_map 每条含 locator+quote。`merge` 把 plan/证据合并进
result.json 并追加 change_log。

## 2. 逐条自检（对应评分维度，提交前全部勾选）

**实际效果**
- [ ] 走通「材料 → 文字清单 → 修正/双语方案 → 可编辑 SVG → 导出」，不是贴模板
- [ ] 每条文字变更（修正/翻译）都能指回来源元素 id 与逐字原文（locator+quote）
- [ ] 图面未出现材料中不存在的基因名/浓度/时间点/单位；改错、译错如实标注
- [ ] 修正项覆盖：错别字、单位符号、上下标、基因斜体/蛋白正体、标点全半角、术语一致
- [ ] 双语排版：主语言清晰、副语言字号约 0.75–0.8 倍、基线对齐、不遮挡数据
- [ ] 必要图面元素齐全：标题/轴标签/图例/标注/单位/子图编号，且逐项可复核

**使用增益**
- [ ] 改 plan.json 重跑 `apply` 能重绘，无需整张重画
- [ ] 交付分层可编辑 SVG，文字是真实 `<text>`，改标签不破坏几何
- [ ] change_log 如实记录人工修改量、返工轮次与降级原因

**创新增益**
- [ ] 文字描述→修正/双语方案的抽取方法可说明（见 bilingual-layout.md）
- [ ] 双语排版由 plan 驱动（同一份 text_changes 同时生成图面与 content_map）
- [ ] `validate` 真实运行，能识别缺契约键/坏 SVG/假 PNG/假 PDF

**可靠体验**
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行结果一致（确定性 apply/export）
- [ ] 缺数据/缺字体/缺渲染器时如实降级并写 uncertainty/change_log，不编造

**生态贡献**
- [ ] SKILL.md、脚本、参考文件路径可执行、依赖仅标准库
- [ ] plan 模板、双语排版参数、契约校验逻辑可复用
- [ ] 不预写正式答案、不伪造评测分数与运行结果
