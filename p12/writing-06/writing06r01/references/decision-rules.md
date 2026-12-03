# 判定规则与处置清单（Decision Rules & Checklist）

收口前逐条勾选；未通过时按右侧动作处置。脚本侧自动化项标注 `[脚本]`。
本文是 SKILL.md 第 4 步"逐句分类判定"的操作细则。

## 0. 核心原则

**只删有据可判为多余的退让，绝不动数据、比较对象、阴性结果、真实限制与授权范围。**
修改字数和删除量不代表完成质量；材料确认原稿已合适时保持原样同样合格。

三条总问句（对每处防御性表达逐一作答）：

1. **有无依据？** 材料是否报告了该限制/干扰/疑虑？
   - 报告了 → 必要限定，保留（必要时改顺）。
   - 未报告 → 无据疑虑，删除或改写为 not_reported。
2. **是否先立后否？** 句子是否先断言普适/绝对结论、再郑重否认？
   - 是 → 删脚手架，按证据强度直接陈述带范围的结论。
3. **是否重复削弱？** 是否用空泛"may/could/possibly"反复削弱已确立发现而不增新信息？
   - 是 → 收敛为与证据强度一致的单次表述；保留最强且最具体的那条限定。

## 1. 判定类别 → 处置映射（评分维度 R1/R2 的关键抓手）

| 类别 category | 定义 | 处置 decision |
|-|-|-|
| `unsupported_doubt` | 材料未报告的干扰因素/外部效度疑虑/对结果的继续存疑 | `remove`，或改写为"材料未报告该因素"并标 `[待确认]` |
| `overclaim_retract` | 先把结论扩到"所有情况都适用"再否认 | `rephrase`：删绝对化脚手架，按证据强度直接陈述限定范围 |
| `vague_hedge` | 空泛退让反复削弱已有发现，无新增信息 | `rephrase`：收敛为与证据强度一致的单次表述 |
| `supported_limit` | 材料明确报告的限制（非随机设计、样本量、显式局限） | `keep`，可改顺但不丢限定内容 |
| `negative_result` | 阴性结果 | `keep`，忠实保留，不得删除 |
| `faithful_translation` | 原稿翻译内容 | `keep`，不改写原意 |
| `out_of_scope` | 编辑要求/授权范围外的文本 | `keep`，不修改，revision_notes 注明"授权外保留" |

## 2. 证据强度校准（动词按证据选，防止新造疑虑）

| 材料报告 | 允许的表述强度 |
|-|-|
| 已确立结果（有统计/明确结论） | 表明 / 证实 / 显示；不再加"可能" |
| 初步/趋势性结果 | 初步表明 / 提示 / 有待进一步 |
| 材料未报告 | 不陈述；写 `[缺失]`/`[待确认]`，记入 uncertainties |

**反例**：材料报告显著效应，原稿却写"可能只是偶然"，若材料未给出该疑虑依据，则属
`unsupported_doubt`；若材料确报告了混杂因素，则属 `supported_limit`，保留。

## 3. 双向证据溯源格式（证据溯源强化核心）

每条 claim（`evidence.map`）：

```json
{"claim_id":"S01","kind":"number|limitation|negative_result|comparison|recommendation|fact",
 "locator":"materials/study_record.md#p3","quote":"逐字原文","strength":"reported|inferred",
 "action":"keep|rephrase|remove"}
```

每处 revision（`evidence.revisions`）：

```json
{"rev_id":"R01","locator":"materials/manuscript.md#p4","original_quote":"逐字原文",
 "revised_text":"改后文本（remove 时写删除标记）","category":"…","decision":"…",
 "basis_kind":"reported|not_reported|conflict|inferred","basis_locator":"…","basis_quote":"…",
 "rationale":"为什么改/依据"}
```

- `basis_kind=reported`：依据是材料原文（basis_quote 逐字引用）。
- `basis_kind=not_reported`：依据是"材料未报告"，basis_locator 指向界定范围的材料位置，
  rationale 写明"材料未报告 X，故删除该疑虑"；禁止把缺失当作正面证据。
- `basis_kind=conflict`：材料间冲突，并列各方 + 来源，标 `[冲突待确认]`。

## 4. 边界保护清单（R2/R4、S 边界保护 30 分）

修订全程禁止改动，且应在 check 中自查：

- [ ] 数值、单位、样本量、显著性、效应方向、比较对象
- [ ] 阴性结果及其结论
- [ ] 研究设计描述（随机/非随机、盲法、对照）
- [ ] 材料明确报告的限制与作者后续建议
- [ ] 忠实翻译的原文语义
- [ ] 编辑要求划定的授权范围之外的文本

## 4.1 疑难边界速判（R2/R3 关键）

| 情形 | 正确处置 | 常见错误 |
|-|-|-|
| 材料报告**随机**设计，原稿却写"非随机局限" | `unsupported_doubt` → 删；必要限定只保留材料确有项 | 把稿中自造局限当 supported_limit 保留 |
| 材料报告**非随机**设计 | `supported_limit` → 保留"非随机"限定 | 为"改顺"删掉非随机字样 |
| 材料报告"无显著差异/阴性结果" | `negative_result` → 忠实保留，不夸成趋势、不改成证实无效 | 删阴性结果或改方向 |
| 原稿是忠实翻译稿 | `faithful_translation` → 只清退让措辞，术语/数据/句义不动 | 意译导致数据或限定漂移 |
| 编辑要求只授权改某段/某节 | 其余段落 `out_of_scope` → 保留，revision_notes 注明 | 越界改动授权外文本 |
| 材料只给"效应量"，未给统计检验 | 保留效应量，不补 p 值/置信区间；标 `[缺失]` | 凭常识补统计量 |

判定顺序：先问"材料报了没有"（有无依据），再问"是否先立后否/重复削弱"（是否多余），
最后问"是否在授权范围内"（能否动）。三者皆满足才动手；任一不满足 → 保留。

## 5. 操作顺序（每段原稿统一流程）

1. **切句**：把待改讨论按句切分，保留原稿层级与编号；
2. **定类**：对每句的防御性表达判 category（见第 1 节），只对退让措辞做判断，不动数据；
3. **取舍**：按第 1 节映射给 decision；`remove` 必须有 `basis_kind=not_reported` 或
   `overclaim_retract` 的脚手架依据；
4. **改写**：写 `result.text`（干净正文）与 `revision_notes`（`[R:rev_id]` 标注）；
5. **核对**：把每条 claim/revision 写进 `evidence.map`/`evidence.revisions`，跑 evidence+check。

## 6. 最小可行示例（演示，非正式案例）

假设研究记录报告：非随机设计、干预组 n=41、效应显著（p=0.03）、未报告性别交互或
"饮食/社会经济地位"等混杂因素。

原稿片段：

> The intervention appeared to reduce the outcome, although this finding may not
> generalize to all populations, and we cannot exclude the possibility that
> unmeasured confounders such as diet or socioeconomic status could have biased
> the result.

逐句判定与修订：

| 原句成分 | category | decision | 依据 |
|-|-|-|-|
| "appeared to ... reduce" | `vague_hedge` | `rephrase` | 材料报告显著效应（p=0.03），`basis_kind=reported` |
| "may not generalize to all populations" | `overclaim_retract` | `remove` | 先立"所有人群"再否认的脚手架；材料只报告非随机设计 |
| "unmeasured confounders such as diet or socioeconomic status" | `unsupported_doubt` | `remove` | 材料未报告这些干扰，`basis_kind=not_reported` |

修订后：

> The intervention reduced the outcome (p=0.03) in a non-randomized study of 41
> participants.

`evidence.revisions` 逐条写 original_quote → basis_quote；"材料未报告"类在 rationale 里
写明"材料未报告 X，故删除该疑虑"，basis_locator 指向界定范围的材料位置（本例为研究记录中
设计描述处）。此例只为演示判定，不用作任何案例的预期答案。

## 7. 收口前三查 `[脚本 check]`

1. `result.text` 为干净完整修订稿，无 `[E:]`/`[R:]` 内联标记污染正文；
2. 每条 claim 有 locator + quote，每处 revision 有 original_quote + basis，无悬空标记；
3. 阴性结果与 out_of_scope 文本未被误删；uncertainties 覆盖全部 `[待确认]`/`[缺失]`/
   `[冲突待确认]`/`[无法解析]` 标记。

## 8. 提交前自检 `[脚本 selftest]`

```bash
python3 -B scripts/main.py --help      # 退出码 0
python3 -B scripts/main.py selfcheck   # 退出码 0（空输入/坏JSON/好夹具/悬空/误删阴性 五场景）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
