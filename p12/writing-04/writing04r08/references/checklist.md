# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。标注 `[脚本]` 的项由 `scripts/main.py evidence/check`
与 `scripts/selftest.py` 自动核验。

## 0. 评分维度 → 清单映射（本题核心：逐条对齐）

| 维度 | 满分 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 二元判断正确性 | 50 | A | 对每个冻结候选只输出 应修改/应保留；不因“命中形式”机械判错 |
| R2 语境功能与依据 | 25 | B | 语境功能识别 15 + 逐字 quote/locator 可回查依据 10 |
| R3 编辑边界与保护 | 15 | C | 应修改→只清理对象+不可丢失信息；应保留→保护定义/条件/方法顺序/证据/结论边界；不越界 |
| R4 结构化交付 | 10 | D | 编号/判断/特征/功能/依据/处理方向齐全，可回原稿核对 |
| S1 语境化判断 | 30 | B/E | 规则命中与编辑结论分离；理由回指原文；不机械判错 |
| S2 边界保护 | 30 | C | 强制二元输出、不越出候选范围、保护边界、修改项说明保留内容 |
| S3 输入与复用 | 20 | E/F | 明确 Word 锚点与候选清单读取；可配置体裁/作者范围；输出字段稳定 |
| S4 复现与记录 | 20 | G/H | 加载方式、依赖、模型与随机设置、输入指纹、完成/异常状态定义 |

## A. 二元判断（R1）

- [ ] 每项 `verdict` 只有 `应修改`/`应保留` 两个取值 `[脚本 evidence]`
- [ ] 判断基于候选所在句 + 相邻句 + 段落，而非只看命中特征（纯连接/程度排序 vs 因果限定/边界）
- [ ] 未把“命中脚本形式”当作自动修改理由；未把“无信息包装”当作必须保留
- [ ] 候选之外的全文不评语、不追加处理对象（否则按 R3 越界）

## B. 语境功能与依据（R2）

- [ ] `contextual_function` 说清该表达承担的语境功能（限定因果/临床边界/测量互证/方法顺序/命题边界/价值表述）
- [ ] `evidence.quote` 为原文逐字，`evidence.locator` 可回查，`context_quote` 给所在完整句 `[脚本 evidence]`
- [ ] quote 与材料逐字一致（脚本做规范化子串比对），无凭常识补写
- [ ] 相邻句依据已读：基础案例看本句+邻句；进阶看结果/讨论/局限；挑战回看更远上下文

## C. 编辑边界与保护（R3）

- [ ] 不输出改写稿；不出现 `rewrite/改写/替换为` 字段 `[脚本 check]`
- [ ] 不扩大候选范围：输出编号 ⊆ 输入候选编号，无新增、无重复 `[脚本 check]`
- [ ] `应修改`：只说明清理对象，并写明不可丢失信息（如数值、限定、样本量）
- [ ] `应保留`：写明保护内容（定义/条件/否定范围/方法顺序/证据边界/结论边界/章节功能），填 `protected_info` `[脚本 check]`

## D. 结构化交付（R4）

- [ ] 每个候选有 candidate_id/verdict/observed_features/contextual_function/evidence/handling_direction 六要素
- [ ] 编号与输入锚点一致，可回原稿核对；无缺项、无重复 `[脚本 evidence/check]`

## E. 输入发现与配置（S3）

- [ ] 读取 `/input/case.json` 与 `/input/task.md`；`init` 已产出 `work/context_index.json` 与 `material_index.json`
- [ ] Word 锚点已识别（黄色高亮 run 或显式候选清单），候选编号映射稳定 `[脚本 init]`
- [ ] 体裁、作者编辑范围、锁定要求在 context_index 的 `genre/edit_scope/lock_requirements` 中可查

## F. 降级策略（缺数据/缺软件）

**规则：缺什么标什么，绝不编造。** 无法产出时 status=partial/insufficient_evidence，
在 `uncertainties`/`pending_human`/`errors`/`degradations` 说明 limitations。

| 情况 | 处置 |
|-|-|
| 无候选清单/无高亮锚点 | `insufficient_evidence`，不凭文件名/领域标签补候选 |
| docx 解析失败/无黄色高亮 | 用显式候选清单；均失败标 `[无法解析]`，写 `errors` |
| 候选无逐字文本（无法定位 quote） | quote 写空串，`note` 标注，列入 `pending_human` |
| 材料间口径冲突（如两个限制语并存） | 并列各方 + 来源，标 `[冲突待确认]`，写入 `uncertainty.conflicts` |
| 体裁/范围未给出 | 用默认科研体裁，`genre` 标 `unknown`，不影响逐项判定 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 `errors` |
| 坏 JSON / 空输入 / 坏编码 | 不崩溃，写合法 result.json（`input_error`/`insufficient_evidence`） |

## G. 收口前最后三查 `[脚本]`

1. `result.json` 可被 `json.load` 读取；顶层含 case_id/result/evidence/status/uncertainties；
2. 每条 `evidence` 的 candidate_id 在输入候选中，quote 逐字可回查，无越界；
3. `uncertainties` 覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` 标记。

## H. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help     # 退出码 0
python3 -B scripts/selftest.py        # 退出码 0（最小夹具全流程）
```

自检覆盖：完整流程（init→填充→evidence→check→merge→complete）、空输入目录、坏 JSON 三种
情况，均须写合法 result.json、不抛异常、状态诚实。
