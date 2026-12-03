# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。标注 `[脚本]` 为可自动校验项。

## 0. 评分维度 → 清单映射

| 评分维度 | 分值 | 对应节 | 关键抓手 |
|-|-|-|-|
| S1 诊断与保真改写 | 30 | A/B | 按圈定目标定位问题；区分重复与必要复现；拆句/重排/压缩并保持段落功能 |
| S2 证据与边界保护 | 30 | C/D | 核对事实/研究状态/术语/引文与归属；不增强因果或外推；缺证据标风险不编造 |
| S3 输入与复用 | 20 | E | 明确 Word 目标段、只读上下文与核对字段；支持体裁/语言/锁定范围/作者要求配置 |
| S4 复现与记录 | 20 | F/G/H | 说明加载/依赖/模型/随机设置；关联冻结输入输出与核对；定义完成/部分/异常状态 |

## A. 输出契约（可核验性）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check]`
- [ ] `case_id` 与 case.json 的 `id`/`case_id` 或 docx 文件名（C0X/P0X）一致 `[脚本 init]`
- [ ] 含 output_contract 全部字段（默认 case_id/result/evidence/status/uncertainties）
- [ ] 含 `status`/`sources`/`uncertainty`/`uncertainties`/`pending_human`/`change_log`
- [ ] `status` 与实际完成度一致；有缺项用 `partial`，不虚标 `complete`
- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/note）

## B. 只改圈定段落（S1）

- [ ] 只处理编号目标段 E01—E08；未编号段落原样保留、不越界、不新增事实
- [ ] 每个 E0X 都有可直接粘贴的 replacement；已清楚段可 `kept` 且写明理由
- [ ] 改写针对指定编辑目标：去套话/去无效重复/抽象表态落具体命题/去机械结构与拔高
- [ ] 保留段落功能：方法段仍是方法、结果段仍是结果，不改变段落职责

## C. 保护点冻结与存活（S2，核心）

- [ ] 改写前已从每段冻结保护点（数字/单位/样本量/引文/引号术语/论断强度）
- [ ] 改写后 `evidence` 无 missing 数字/引文/引号术语 `[脚本 evidence]`
- [ ] 论断强度未升级：不把计划/构造示例/解释写成已完成研究，不把描述写成因果
- [ ] 引文落点与归属不变；术语定义与原文一致；证据关系（观测/解释/方案/示例）不混淆
- [ ] `evidence` 报出的 new_strong_claim 提示已逐条复核（保留或降回原强度）

## D. 降级与不确定性（变体侧重）

规则：**缺什么标什么，绝不编造。** 无法确认的实质风险写入 uncertainties，不补写。

| 情况 | 处置 |
|-|-|
| docx 解析失败 | 标 `[无法解析]`，记入 errors/degradations，不凭文件名补内容 |
| 找不到编号段/高亮 | 标 `[无法定位]`，原样保留该段并写理由，status=partial |
| 数字/引文无法核对 | 标 `[待确认]`，写入 uncertainties，不猜测不补 DOI |
| 材料冲突 | 并列各方 + 来源，标 `[冲突待确认]`，取舍时声明依据 |
| 无把握改写某段 | **原样保留 + 理由**，不做可能漂移的改写 |
| 缺图注/缺全文 | 标 `[缺失]`/`[待确认]`，计入 uncertainties |

## E. 输入与复用（S3）

- [ ] 明确 Word 目标段读取方式（编号 + 黄色高亮定位），上下文只读
- [ ] 支持体裁（报告/论文/语码转换研究）、语言（中/英）、锁定范围、作者要求配置
- [ ] 脚本相对路径 `scripts/main.py` 可执行，纯标准库，缺省 `/input`、`/app/output`、`/app/work`

## F. 复现与记录（S4）

- [ ] 说明加载方式（装到 `/skills/weekly-skill`）、依赖（仅 Python 标准库）、模型与随机设置
- [ ] 关联冻结输入（docx SHA/文件名）、输出（result.json/rewritten.md）与保真核对表
- [ ] 定义 complete / partial / insufficient_evidence / input_error / failed 判定
- [ ] 同一输入两次运行结果一致（除时间戳外）`[脚本 selftest]`

## G. 收口前最后三查 `[脚本 check]`

1. result.json 可被 `json.load` 读取；
2. `evidence` 的每条 claim_id/ref_id 能在 material_index 或文献条目找到；
3. `uncertainties`/`uncertainty` 覆盖全部待核标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help   # 退出码 0
python3 -B scripts/selftest.py      # 退出码 0
```

空目录、坏 JSON、完整夹具三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
