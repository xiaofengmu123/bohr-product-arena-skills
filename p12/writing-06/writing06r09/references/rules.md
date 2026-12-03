# 判定规则与复核细则（Rules & Evidence）

本文是 SKILL.md 第 4 步的操作细则：先判定、再改稿、终核对。核心不变——**只删有据可判为多余的退让，绝不动事实、必要限定与授权边界**。修改字数和删除量不代表质量，材料确认原稿合适时保持原样同样合格。

## 1. 三问判定（决策主干）

对每处防御性表达，按顺序只答三个问题，**三者皆满足才动手**：

1. **有无依据？** 材料是否报告了该限制/干扰/疑虑？
   - 报告了 → 属必要限定，保留（必要时改顺，不丢限定内容）。
   - 未报告 → 无据疑虑，删除，或改写为"材料未报告该因素"并标 `[待确认]`。
2. **是否多余？** 是否先断言普适/绝对结论再郑重否认，或用 `may/could/possibly` 反复削弱已确立发现而不增新信息？
   - 是 → 删脚手架或收敛为与证据强度一致的单次表述。
3. **是否授权？** 该文本是否落在编辑要求划定的授权范围内？
   - 否 → 不修改，revision_notes 注明"授权外保留"。

任一问答为"否/不在范围"→ 保留原文，只记录不改。

## 2. 类别 → 处置映射（R1/R2 关键抓手）

| `kind` | 定义 | `decision` |
|-|-|-|
| `unsupported_doubt` | 材料未报告的干扰因素/外部效度疑虑/对结果的继续存疑 | `remove`，或改写为"材料未报告"并标 `[待确认]` |
| `overclaim_retract` | 先把结论扩到"所有情况都适用"再否认 | `rephrase`：删绝对化脚手架，按证据强度直接陈述带范围结论 |
| `vague_hedge` | 空泛退让反复削弱已有发现，无新增信息 | `rephrase`：收敛为与证据强度一致的单次表述 |
| `supported_limit` | 材料明确报告的限制（非随机设计、样本量、显式局限） | `keep`，可改顺但不得丢限定 |
| `negative_result` | 阴性结果 | `keep`，忠实保留，不夸成趋势、不改成证实无效 |
| `faithful_translation` | 忠实翻译稿内容 | `keep`，术语/数据/句义不动 |
| `out_of_scope` | 编辑要求授权范围之外的文本 | `keep`，revision_notes 注明"授权外保留" |

### 2.1 触发语速查（R1 定位）

| 触发语/句式 | 常判 `kind` | 处置要点 |
|-|-|-|
| "may not generalize to all populations / settings" | `overclaim_retract` | 删"所有情况"脚手架；材料报告非随机设计时保留具体"非随机"限定 |
| "we cannot exclude / rule out the possibility that…" | `unsupported_doubt` | 后接因素材料未报告 → 删；已报告 → 归 `supported_limit` |
| "could have been biased / confounded by X" | `unsupported_doubt` | X 未报告 → 删；X 已报告 → 保留 |
| "it is possible / conceivable that…" | `vague_hedge` 或 `unsupported_doubt` | 看后接内容有无材料依据 |
| "appeared / seemed / tended to" | `vague_hedge` | 材料有明确效应 → 改直接陈述 |
| "although further studies are needed" | 作者建议或 `vague_hedge` | 材料确有该建议 → keep；否则若为套话 → 收敛 |
| "this was a pilot / small / non-randomized study" | `supported_limit` | 材料确如此报告 → keep，不改顺时删限定 |
| "no significant difference / no effect was observed" | `negative_result` | 忠实保留，不改成趋势或反向 |
| "this is only observational" | `supported_limit` 或 `unsupported_doubt` | 以材料是否报告为准 |

### 2.2 多材料对齐（C02/C03）

- 研究记录、原稿、编辑要求三方对齐：数值、比较对象、设计、阴性结果、限制须在研究记录与原稿间一致；原稿出现的限制在研究记录中找不到时，判 `unsupported_doubt`（编辑要求明确允许保留者除外）。
- 编辑要求只授权改某段/某节时，其余段落 `out_of_scope`，不改并在 revision_notes 注明。
- 同一指标两处不一致：并列各方 + 来源，标 `[冲突待确认]`，不擅自取其一。

## 3. 证据强度校准（动词按证据选，防新造疑虑）

| 材料报告 | 允许的表述强度 |
|-|-|
| 已确立结果（有统计/明确结论） | 表明 / 证实 / 显示；不再加"可能" |
| 初步/趋势性结果 | 初步表明 / 提示 / 有待进一步 |
| 材料未报告 | 不陈述；写 `[缺失]`/`[待确认]`，记入 uncertainties |

反例：材料报告显著效应而原稿写"可能只是偶然"，若材料未给该疑虑依据，属 `unsupported_doubt`；若材料确报告了混杂因素，属 `supported_limit`，保留。

## 4. 统一证据项 schema（`evidence.items`）

保留与删改共用同一条目：`decision=keep` 记录被保护的限定/事实，`decision=rephrase|remove` 记录改动。每条：

```json
{
  "id": "R01",
  "kind": "unsupported_doubt|overclaim_retract|vague_hedge|supported_limit|negative_result|faithful_translation|out_of_scope",
  "decision": "keep|rephrase|remove",
  "locator": "materials/manuscript.md#p4",
  "quote": "改前逐字原文（必须来自材料）",
  "revised": "改后文本（keep 时=原文；remove 时写删除说明）",
  "basis_kind": "reported|not_reported|conflict|inferred",
  "basis_locator": "依据所在材料位置",
  "basis_quote": "依据逐字原文（reported 时必填）",
  "rationale": "为什么这样改 / 判定依据"
}
```

`basis_kind` 语义：

| 值 | 含义 | 要求 |
|-|-|-|
| `reported` | 依据为材料原文 | `basis_quote` 逐字引用 |
| `not_reported` | 依据为"材料未报告该因素" | `basis_locator` 指向界定范围的材料位置，`rationale` 写明"材料未报告 X，故删除该疑虑"；禁止把缺失当正面证据 |
| `conflict` | 材料间冲突 | 并列各方 + 来源，标 `[冲突待确认]` |
| `inferred` | 由材料推断 | `rationale` 写明推断链，不冒充直接证据 |

`result.text` 保持干净（无 `[E:]`/`[R:]` 内联标记）；`[R:rev_id]` 只出现在 `result.revision_notes`，与证据项 `id` 一一对应。

## 5. 边界保护清单（R2/R4、S 边界保护 30 分）

修订全程禁止改动，check 中自查：

- [ ] 数值、单位、样本量、显著性、效应方向、比较对象
- [ ] 阴性结果及其结论
- [ ] 研究设计描述（随机/非随机、盲法、对照）
- [ ] 材料明确报告的限制与作者后续建议
- [ ] 忠实翻译的原文语义
- [ ] 编辑要求划定授权范围之外的文本

## 6. 疑难边界速判（R2/R3）

| 情形 | 正确处置 | 常见错误 |
|-|-|-|
| 材料报告**随机**设计，原稿却写"非随机局限" | `unsupported_doubt` → 删，只保留材料确有项 | 把稿中自造局限当 supported_limit 保留 |
| 材料报告**非随机**设计 | `supported_limit` → 保留"非随机"限定 | 为"改顺"删掉非随机字样 |
| 材料报告"无显著差异/阴性结果" | `negative_result` → 忠实保留，不夸成趋势 | 删阴性结果或改方向 |
| 原稿是忠实翻译稿 | `faithful_translation` → 只清退让措辞，术语/数据/句义不动 | 意译导致数据或限定漂移 |
| 编辑要求只授权改某段/某节 | 其余段落 `out_of_scope` → 保留并注明 | 越界改动授权外文本 |
| 材料只给效应量，未给统计检验 | 保留效应量，不补 p 值/置信区间，标 `[缺失]` | 凭常识补统计量 |

## 7. 操作顺序（每段原稿统一流程）

1. **切句**：把待改讨论按句切分，保留原稿层级与编号；
2. **定类**：对每句防御性表达按三问判 `kind`，只对退让措辞判断，不动数据；
3. **取舍**：按第 2 节映射给 `decision`；`remove` 必须有 `basis_kind=not_reported` 或 `overclaim_retract` 的脚手架依据；
4. **改写**：写 `result.text`（干净正文）与 `result.revision_notes`（`[R:rev_id]` 标注）；
5. **核对**：把每条写进 `evidence.items`，跑 evidence + check。

## 8. 最小示例（演示，非正式案例）

假设研究记录报告：非随机设计、干预组 n=41、效应显著（p=0.03），未报告性别交互或"饮食/社会经济地位"等混杂因素。

原稿片段：

> The intervention appeared to reduce the outcome, although this finding may not generalize to all populations, and we cannot exclude the possibility that unmeasured confounders such as diet or socioeconomic status could have biased the result.

| 原句成分 | kind | decision | 依据 |
|-|-|-|-|
| "appeared to ... reduce" | `vague_hedge` | `rephrase` | 材料报告显著效应，basis_kind=reported |
| "may not generalize to all populations" | `overclaim_retract` | `remove` | 先立"所有人群"再否认的脚手架；材料只报告非随机设计 |
| "unmeasured confounders such as diet or socioeconomic status" | `unsupported_doubt` | `remove` | 材料未报告这些干扰，basis_kind=not_reported |

修订后：

> The intervention reduced the outcome (p=0.03) in a non-randomized study of 41 participants.

每条写入 `evidence.items`；"材料未报告"类在 rationale 写明"材料未报告 X，故删除该疑虑"，basis_locator 指向研究记录中设计描述处。此例仅为演示判定，不用作任何案例的预期答案。

## 9. 收口与自检

收口前三查：`result.text` 为干净完整修订稿且无内联标记；每条 evidence 有 locator + quote + 依据、无悬空 `[R:]`；阴性结果与 out_of_scope 未误删、uncertainties 覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]` 标记。

```bash
python3 -B scripts/main.py --help      # 退出码 0
python3 -B scripts/main.py selfcheck   # 退出码 0（空输入/坏JSON/好夹具/悬空标记/误删阴性 五场景）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
