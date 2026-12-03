# result.json 契约与自检清单

## 1. 契约字段语义

| 字段 | 语义 | 缺失/空时的要求 |
|---|---|---|
| `case_id` | 案例标识；来自 case.json 的 case_id/id/challenge_id，否则 `unknown` | 不得为空字符串 |
| `status` | `complete`/`partial`/`failed`/`insufficient_evidence`/`input_error` | 诚实反映完成度 |
| `primary_outputs` | 主产物清单（path + kind） | 空数组须在 uncertainty 说明 |
| `editable_source_files` | 可编辑源文件（SVG，含 layers/editable_text 能力标记） | 空则须说明 |
| `export_files` | 导出件（PNG/PDF，含尺寸/dpi/工具/status） | 导出失败记 `not_exported`+reason |
| `provenance` | 图元 → 证据的映射（element/kind/evidence_id/mapping/version/confirmed） | 与 evidence_map 互指 |
| `evidence_map` | 证据清单（locator + 逐字 quote + status + maps_to） | 每项缺 locator/quote 记警告 |
| `sources` | 使用过的材料（ref/path/used_for） | OCR/重建来源须标注 |
| `uncertainty` | 不确定项（item/reason/impact/mitigation） | 有缺口就必须写，不许静默 |
| `pending_human` | 需人工裁决项 | 不确定的实体/结论列入 |
| `errors` / `degradations` | 错误与降级 | 如实记录，不隐藏 |
| `change_log` | 带时间戳的动作流水 | 每次 scaffold/patch/rollback/finalize 记一条 |
| `version_history` | 版本摘要（version/parent/message/sha256） | 至少含 v000 |
| `current_version` / `rollback_available` | 当前版本与可否回滚 | 与版本链一致 |

## 2. 必查项（validate 命令等价检查）

- result.json 可解析、`case_id` 非空、`status` 合法。
- `editable_source_files` 指向的 SVG 存在且为良构 XML。
- `export_files` 中 `status=exported` 的文件存在，PNG 以 `\x89PNG` 开头、PDF 以 `%PDF-` 开头。
- `status=complete` 时，evidence_map 每项都有 locator 与逐字 quote。

## 3. 交付前自检（逐条勾选）

**实际效果（40）**
- [ ] 走通「材料→局部修改→导出」，不是套模板整图重画
- [ ] 每处改动与材料指令逐字一致（旧值前置校验 + 不变量核对都通过）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖标签、箭头、配色、层级、单位、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都有 locator + 逐字 quote

**使用增益（25）**
- [ ] 改要求后能增量重放（改 edit_plan 重跑 plan+patch）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录每次 patch、回滚与人工修改量

**创新增益（15）**
- [ ] 局部修改方法可说明（原子操作 + 旧值校验 + 不变量核对）
- [ ] 版本链真实运行（快照、diff、rollback 可用）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 原子操作语法与版本保护规范可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

## 4. 常见缺陷与处置

| 缺陷 | 处置 |
|---|---|
| 无 SVG 源文件 | 忠实重建或降级重绘，sources 标「重建」 |
| OCR 材料 | sources 标「OCR 识别，需人工复核」 |
| 无转换器 | export_files 记 not_exported，status 不冒充 complete |
| 改错方向/颜色/标签 | 旧值前置校验或回滚父版本后重做 |
| collateral 改动 | status 降 partial，degradations/uncertainty 记录详情 |
