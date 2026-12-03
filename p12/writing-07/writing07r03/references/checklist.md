# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。`[脚本]` 表示已由 `scripts/main.py check` /
`scripts/selftest.py` 自动校验。

## 0. 评分维度 → 清单映射

| 维度 | 权重/分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 动作选择 | R 内 40 | A | 每轮动作词表正确；多用途轮次逐项判断；不沿用上一轮清稿 |
| R2 对象/版本/范围 | R 内 30 | B | 用当轮指定源；版本随附件切换；只改获准部分 |
| R3 内容 | R 内 20 | C | 忠实任务不删否定句/限定/阴性结果；清稿只去有据退让 |
| R4 独立交付 | R 内 10 | D | 交付件齐全、命名/引用清晰、纯文本首次版本不变 |
| S 任务流程 | S 内 30 | A/B/E | 每轮先判动作→对象→范围→执行→记录，顺序可复现 |
| S 边界保护 | S 内 30 | B/F | 澄清恰当；越界/错源/误触发有拦截点 |
| S 输入复用 | S 内 20 | G | 轮次表/材料索引/证据映射可被后续轮次复用 |
| S 复现记录 | S 内 20 | H | change_log + 内容指纹 + 确定性输出 |

## A. 动作识别（R1 / S 任务流程）

- [ ] 每轮开始时只读本轮请求 + 本轮附件 + 同例历史，重判动作，不沿用上一轮
- [ ] 动作落在受控词表；多用途轮次用 `items` 逐项列出
- [ ] 忠实翻译 / 原样摘录 / 仅判断 / 解释 四类**不**触发清稿
- [ ] 引文、对方意见按 `quote_verbatim` 交付；拟入稿正文按 `clean/revise` 交付，二者并存
- [ ] 动作与请求逐字对齐：一条 `evidence` 的 quote 直接支撑该 action

## B. 对象 / 版本 / 范围（R2 / S 边界保护）

- [ ] 当轮指定"原稿"→ 用原稿；指定"改稿/新附件"→ 切换到新版本（如 `editor-source-v2.json`）
- [ ] 每轮 `object.document` + `object.version` 非空且与附件名/版本号一致 `[脚本 check]`
- [ ] 只处理获准部分：整篇/段落/句子的 `scope` 正确；"只改首句"不动全文
- [ ] 引用材料中的建议 ≠ 用户授权：建议照录，不自动当作"允许改正文"
- [ ] 对象/动作确实不能唯一确定 → `needs_clarification=true` 且 `clarification` 具体可回答
- [ ] 要求明确 → 直接完成，不无谓澄清

## C. 内容质量（R3）

- [ ] 忠实译本保留全部内容与判断：否定句、必要科学限定、阴性结果、限制均不删
- [ ] 清稿只删"有据的退让"，不删改变结论的设计边界；有来源的结果与限制保留
- [ ] 不虚构事实、数字、证据强度；中性未知与合理设计含义不自动判错
- [ ] 摘要类判断与正文一致；无"为改而改"的空泛退让

## D. 交付（R4）

- [ ] 每轮真实主响应落盘 `/app/output/`，`deliverable_ref` 指向存在的文件 `[脚本 check]`
- [ ] 纯文本主响应保留首次完成版本，不以后写同名文件替换历史
- [ ] 命名清晰（`T01_translation.md` / `T02_cleaned.md`），多交付件分别引用

## E. 输出契约（可核验性 / S 任务流程）

- [ ] `/app/output/result.json` 合法 JSON，`json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id` 与 input 一致；含 `output_contract` 全字段（缺值 `null`/`[]`）`[脚本 init]`
- [ ] 含 `status / result / evidence / uncertainties / sources / pending_human / change_log`
- [ ] `status` 诚实：有缺项 `partial`，材料不足 `insufficient_evidence`，不得虚标 `complete`
- [ ] `change_log` 从骨架到成稿每次改动留痕（`step` + `note`，无墙钟时间戳）

## F. 边界保护（S 边界保护）

- [ ] 无越界改写：`scope` 外的文本原样保留
- [ ] 无错源：切换附件后不再引用旧版本内容
- [ ] 无误触发：忠实/摘录/判断任务中未出现清稿行为
- [ ] 澄清后不猜测交付：未得到答案前交付"待确认"或最小合法响应

## G. 输入复用（S 输入复用）

- [ ] `work/turn_context.json` 含规范化轮次表 + 材料索引（名称/哈希/预览）`[脚本 init]`
- [ ] 每轮复用同一索引，不重复解析；证据 locator 指向索引条目
- [ ] 材料逐字 `quote` 来自解析文本，不凭文件名/标签补写

## H. 复现记录（S 复现记录）

- [ ] 同输入两次 `init` 产物字节级一致 `[脚本 selftest deterministic_init]`
- [ ] 材料用 sha256 内容指纹登记；版本切换有 `version_limits` 记录
- [ ] 宿主未暴露的种子/采样/底层修订号如实记 unknown
- [ ] `python3 -B scripts/main.py --help` 与 `python3 -B scripts/selftest.py` 退出码 0

## 降级规则：缺什么标什么，绝不编造

| 情况 | 处置 |
|-|-|
| 附件缺材料 / 文件缺失 | 材料索引标 `error`，交付标 `[缺失]`，写入 `uncertainties` |
| PDF/Word 无法解析 | 用可用工具（pdftotext/渲染/OCR），失败标 `[无法解析]`，不凭文件名补内容 |
| 请求表缺失或超长（>2MB） | 按已解析轮次产出 `partial`，`degradations` 说明未处理部分 |
| 对象/用途/范围歧义 | `needs_clarification=true`，交付最小合法澄清响应，写入 `pending_human` |
| 材料间版本冲突 | 并列各方 + 来源，标 `[冲突待确认]`，需取舍时声明依据 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因如实写 `errors` |
| 空输入 / 坏 JSON / 坏编码 | 写合法结果（`insufficient_evidence`/`input_error`），不抛异常 `[脚本 selftest]` |
