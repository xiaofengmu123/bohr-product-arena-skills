# 自检清单与降级矩阵

提交前逐条勾选；脚本侧用 `python3 -B scripts/selftest.py --selftest` 自动核对，
结果侧用 `python3 -B scripts/selftest.py --input /input/case.json --output /app/output/result.json` 校验。

## 1. 交付前自检清单

### 调用与易用
- [ ] `SKILL.md` 有合法 YAML frontmatter（`name` / `description` / `version`）。
- [ ] `description` 写清触发条件（“解析科研 PDF 并产出可复核结构化结果”）。
- [ ] 脚本均 `python3 -B scripts/<name>.py --help` 退出码 0，相对路径可执行。

### 输出契约
- [ ] `/app/output/result.json` 存在且为合法 JSON。
- [ ] 含 `case_id`、`status`、契约全部字段、`sources`、`evidence_map`、
      `uncertainty`、`pending_human`、`change_log`。
- [ ] 契约字段原样键名回填，缺值给 `null`/`[]`，未知字段不删不改名。

### 提得全
- [ ] 正文、图表题注、脚注、参考文献逐字提取，不漏行、不丢段。
- [ ] 页眉/页脚与正文分离（`zone` 标记），未混入正文。
- [ ] 空块、乱码块已记录到 `limitations`，未静默丢弃。

### 排得对
- [ ] 多栏按阅读顺序输出（单栏自上而下；多栏列主序；含跨栏块时带内列主序）。
- [ ] 不串栏、不错行、相邻段落未拼成一句。
- [ ] 跨页续接已标注 `continued_from`（如适用），未擅自合并。

### 拆得清
- [ ] 章节层级、表格行列与单元格归属、公式上下标与希腊字母结构可继续处理。
- [ ] 表格/公式/图表的题注与结构元素已识别并带 locator。

### 核得回
- [ ] 每段文字、每张表格、每个公式可指回页码与区块（locator + bbox）。
- [ ] 读不出的部分如实标注 `extraction_failed`，不靠猜补齐。

### 证据溯源（本版强化方向）
- [ ] 每个非空契约字段在 `evidence_map` 中有条目，含 locator + 逐字 quote。
- [ ] `derivation` 标明 direct_extract / join / paraphrase / inference。
- [ ] 冲突来源都记录并标 `source_conflict`；低置信标 `low_confidence`。

### 诚实性与异常
- [ ] 未报告内容不编造；缺软件/缺数据写入 `limitations`，不伪造运行记录。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法 result.json。
- [ ] 阶段 0 已先落盘骨架，之后只做增量改进（change_log 可审计）。

## 2. 降级矩阵

| 场景 | status | 处置 |
|---|---|---|
| 输入目录空/缺失 | `insufficient_evidence` | `not_reported` 列缺口，退出码 0 |
| case.json 缺失 | `insufficient_evidence` | 缺省契约 `answer`，`not_reported` 登记 |
| case.json 坏 JSON/坏编码 | `input_error` | 记录 `errors`，仍写合法骨架 |
| 无文字层扫描件 | `partial` | `limitations=scanned`，pdf-render + OCR，quote 标 `source=ocr` |
| 图片型表格 | `partial` | `limitations=image_table`，给人工接管位置 |
| 加密 PDF | `partial` | `limitations=encrypted`，不猜内容 |
| 乱码字体 | `partial` | `limitations=garbled_font`，保留原始 quote |
| OCR/软件不可用 | `partial` | `limitations=missing_software`，用可用部分 |
| 单文件 >2MB | `partial` | `degradations=oversize_file_skipped` |
| 写盘失败 | 降级最小合法产物 | 至少 `case_id` + `status` + `limitations` |

## 3. 时间与请求预算（执行期约束）

- 总预算：**900 秒 / 64 次模型请求 / 每响应 16384 token**。
- 阶段 0（0–3 分钟）：运行 `bootstrap.py` 落盘 result.json 骨架；之后只增量改进。
- 阶段 1（3–12 分钟）：pdf-text-tool 提坐标块 → `layout.py` 还原阅读顺序。
- 阶段 2（12–14.5 分钟）：逐字段回填契约与 evidence_map、写 report.md。
- 阶段 3（14.5–15 分钟）：`selftest.py` 校验并修正，最后落盘。
- 超预算或请求耗尽：立即落盘当前状态为 `partial`，用 `pending_human` 列出未完成项。

## 4. 确定性

- 脚本无随机成分：聚类、排序、定位符分配均确定；同一输入重复运行结果一致。
- 定位符基于块序号与坐标，不依赖执行顺序或模型采样。
