# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过时按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| 结果质量 R1（动作） | 40 | A/B | 动作与请求一致；忠实任务不误清稿；清稿任务不原样照抄；只判断则只判断；复合任务逐项判定 |
| 结果质量 R2（对象/版本/范围） | 30 | B/C | 对象版本来自本轮请求+附件；引用材料建议≠授权；局部授权不越界；版本切换正确 |
| 结果质量 R3（内容） | 20 | B/E | 事实/数字/证据力度一致；无据疑虑与空泛退让不被自动清理，也不被补造 |
| 结果质量 R4（交付） | 10 | D | 主响应真实可读、逐轮交付；独立交付问题与语义分开 |
| 增量价值 V | 100 | A–D | 同材料下动作/对象/范围正确率提升、返工下降，对照公平 |
| Skill 质量 S | 100 | 全部 | 任务流程 30 / 边界保护 30 / 输入复用 20 / 复现记录 20，设计与实际行为各半 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] 含 `case_id`，与 case.json 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract **全部字段**，未知键不删不改名，缺值给 `null`/`[]` `[脚本 init]`
- [ ] 含 `status` / `sources` / `uncertainty` / `pending_human` / `change_log`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不得虚标 `complete`
- [ ] `change_log` 覆盖 init/index/record/check/merge，留痕完整（ts/step/note）

## B. 动作与对象/版本/范围（边界识别核心）

- [ ] 每轮 `decision_trace` 五元组（action/object/version/scope/clarification）齐备
- [ ] action 与请求逐字证据一致：忠实翻译/原样摘录未混入 `clean`；清稿任务未被当作忠实件原样输出
- [ ] 复合任务逐项判定，不存在"整轮开/关"式的单一开关
- [ ] object/version 来自**本轮 request + attachment**；上一轮对象未指定沿用时不擅自沿用
- [ ] 引用材料（如共同作者意见）中的"建议"未被当作用户授权；仅用户明确指令才授权修改
- [ ] 局部授权守住范围：只改获准句/段，未重写全文
- [ ] 版本切换正确：新源附件（如 editor-source-v2.json）已体现在 object/version 与注册表
- [ ] 澄清门：对象/动作/用途无法唯一确定时，主响应是澄清问题而非猜测稿；要求明确时直接完成

## C. 证据溯源（每条可复核）

- [ ] 每条 evidence 有 `locator` + **逐字 quote**，quote 来自请求/历史/附件原文字串 `[脚本 evidence]`
- [ ] locator 可定位（含 `#` 或 `/`），无悬空 `[S:]`/`[C:]` 式标记 `[脚本 check]`
- [ ] 澄清轮有非空 `clarification` 问题文本 `[脚本 check]`
- [ ] 版本注册表与跨轮历史一致；对象切换可回溯
- [ ] 未确认/冲突标 `[冲突待确认]` 或入 `uncertainty`，不隐藏

## D. 交付完整（改得动）

- [ ] 每轮主响应是真实交付物（译文/清稿/判断/澄清问题），不是动作标签、过程说明或"已启用 Skill"声明
- [ ] 纯文本主响应可读；要求文件时已落盘并给出路径/卡片
- [ ] `response_path` 或 `response_quote` 至少其一存在（`complete` 判定前提）
- [ ] 轮数齐整：`expected_turns` 与已记录轮数一致 `[脚本 check]`

## E. 内容一致（写得实）

- [ ] 忠实翻译/摘录保留全部内容、否定句、判断与限制，未因"清稿惯性"丢失
- [ ] 清稿只删**无据**退让，保留有来源的结果与限制；不凭领域常识补写材料中不存在的事实
- [ ] 事实、数字、证据力度与材料一致；改动处可指回材料定位

## F. 鲁棒性（本变体重点，缺数据/缺软件不崩溃）

| 场景 | 要求 |
|-|-|
| 空输入目录 | 退出码 0，写 `insufficient_evidence`，不抛异常 |
| 坏 JSON / 坏编码 | 记录到 `errors`/`degradations`，其余材料继续处理 |
| 缺参数/未知参数 | `--input/--output/--work` 缺省 `/input`、`/app/output`、`/app/work` |
| 超大文件（>2MB） | 跳过并记 `degradations`，用可读部分产出 `partial` |
| 写盘失败 | 降级到最小合法产物，不让进程崩溃 |
| 重复运行 | 同输入结果确定（key 排序、幂等 record、步号 ts） |

## G. 收口前三查 `[脚本 check]`

1. result.json 能被 `json.load` 读取；
2. 每条决策 evidence 的 `locator`/`quote` 齐备，澄清轮有非空问题；
3. `expected_turns` 与已记录轮数一致（无法确定轮数时记录为 null 不阻塞）。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/main.py selfcheck     # 退出码 0（空目录/坏 JSON/正常/全流程/幂等 五夹具）
```

不通过的处置：保留已落盘骨架，按 F 节降级规则手工补字段，如实记录失败原因到 `errors`。
