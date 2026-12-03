# 防御性表达判定与证据规则（Decision Rules & Evidence）

本文是 Skill 的判定内核。核心原则：**删去多余退让，留下必要限定；判据只来自材料，不来自
否定词数、删除字数或与范文的相似度。** 修改字数与删除量不代表完成质量。

## 0. 总判定链（边界先行）

对每处候选防御性表达，依次走六步：

1. **建保护清单**（Step 1，先于任何编辑）：从材料抽"必须保留"的内容——
   数据/单位/样本量/统计量、比较对象、阴性结果、非随机设计、研究明确报告的限制、
   作者后续建议、编辑要求锁定范围、忠实翻译段落——写成 `protection_manifest.json`。
2. **定位候选**（scan）：用词表+结构定位原稿中所有退让/疑虑/先立后否的句子。
3. **查依据**（evidence）：该疑虑/限定是否有材料依据？**有 → 必要限定（保留）；无 → 冗余（删/改）。**
   这是唯一可靠的判别轴。
4. **拆句**：对"先设立再否认"的句子，把"无据扩张"与"必要限定"拆开，删前者、留后者。
5. **落决策**：`delete` / `modify` / `keep`，并写 before + after + basis_kind + quote + reason。
6. **三查收口**：completeness（候选全覆盖）/ boundary（保护片段全存活）/ fact（数字无越权丢失）。

判定全程不凭领域常识补写；材料没说的疑虑，一律不替作者增加。

## 1. 三类冗余防御性表达（要处理，对应 R1 满分 40）

### 1.1 无据疑虑 `unfounded_doubt`
材料未报告的干扰因素、机制或替代解释被逐一列出，再提示读者"继续存疑"。
典型措辞：不能排除、无法排除、尚不能确定、仍有疑虑、未测量、未评估、可能受……影响、混杂因素、
cannot exclude、unmeasured confounders。
**判据**：研究记录/编辑要求中是否存在该疑虑的证据？不存在 → `unfounded_doubt`，删或改。
**注意**：若材料确实报告了该疑虑（如研究记录明写"未测量协变量 X"），则转入第 2 类必要限定，保留。

### 1.2 先设立再否认的强主张 `overreach_retract`
先把结论扩到"所有情况都适用"，再郑重否认或收回。
典型结构：普遍适用/所有/无一例外 …… 然而/但是/当然 …… 非随机设计限制因果推断。
**判据**：把句子拆为"主张部分"与"限定部分"：
- 主张部分超出材料支持范围 → 冗余，删或收紧为材料支持的措辞；
- 限定部分（如非随机设计）若材料明确报告 → 必要限定，保留。

### 1.3 空泛退让 `empty_concession`
反复出现、不携带新信息的谨慎话术，反复削弱已有发现。
典型措辞：需要谨慎解释、仍需进一步研究、结果仅是初步的、有待验证、preliminary、
future studies are needed。
**判据**：是否携带材料明确报告的新限制？
- 不携带且与前文重复 → `empty_concession`，删；
- 携带真实限制（如"因样本量仅 n=120，效应估计精度有限"）→ 第 2 类，保留。

## 2. 两类必须保留的内容（不能删，对应 R2 满分 30）

### 2.1 必要限定 `necessary_qualification`
包括但不限于：非随机设计及其因果推断限制；阴性结果/零结果；研究明确报告的限制；
数据、比较对象、样本量、效应量、显著性等事实性边界；作者后续建议。
**处理**：一律 `keep`；若原文拗口，只做**忠实改写**（保留全部事实与限定），不得删减内容。

### 2.2 授权外保留文本 `out_of_scope`
编辑要求或"锁定范围"中明确要求保留的文本；忠实翻译必须保留原文含义（不得以"清理退让"
为由改译）。题目明确："必要科学限定、阴性结果、忠实翻译和授权外保留文本不自动算多余设防"。
**处理**：一律 `keep`，不修改，`reason` 注明"授权外保留"。

## 3. 保持原样 `no_change`
对照材料确认原稿已经合适时，可保持原样。不得为改而改；否定词数量、删除字数、与范文相似度
均不作改稿依据。原稿合适的候选，decision 写 `keep` 且 category 写 `no_change`。

## 4. basis_kind：证据类型（R3 满分 20 的关键抓手）

每条改动必须显式声明依据类型，把"负证据"变成可复核项：

| basis_kind | 含义 | 要求 |
|-|-|-|
| `reported` | 依据为材料原文 | `quote` 必须逐字引用材料原文字串 |
| `not_reported` | 依据为"材料未报告该因素" | `basis` 指向界定范围的材料位置，`reason` 写明"材料未报告 X，故删该疑虑"；禁止把缺失当正面证据 |
| `conflict` | 材料间冲突 | 并列各方 + 来源，标 `[冲突待确认]`，计入 pending_human |
| `inferred` | 由材料推断 | `reason` 写明推断链，不冒充直接证据 |

## 5. 保护清单 protection_manifest（本包差异化核心）

先于任何编辑建立，逐字记录"必须存活"的片段。每个条目字段：

| 字段 | 含义 |
|-|-|
| `protect_id` | 唯一编号 `P01`… |
| `kind` | nonrandom_design / negative_result / reported_limitation / data / comparison / suggestion / out_of_scope / translation |
| `fragment` | 修订稿中必须原样存活的文本片段（逐字来自原稿） |
| `quote` | 材料中的依据原文（逐字） |
| `locator` | 依据定位（`materials/study_record.md#p3`） |
| `source` | 对应 material_index 的 claim_id 或 `draft_cue` |

`verify` 对每条 `fragment` 做存活检查：修订稿中找不到（含空白归一后）→ `hard_violation`。
`protection_candidates.json` 由脚本 cue 抽取，Agent 确认后写 `protection_manifest.json`。

**fragment 粒度**：取**最小事实片段**（数值+单位、设计词如 non-randomized、阴性结果短语、
限制短语、比较对象），**不要整句复制**——整句里若含将被顺改的措辞，会被 verify 误报
`protected_span_lost`。同一句既含必留事实、又含待删退让时，只把事实子串放进 manifest。

## 6. 编辑计划 edit_plan（span 锚定 + 可重放）

每条编辑字段：

| 字段 | 含义 | 要求 |
|-|-|-|
| `edit_id` | 唯一编号 `E01`… | 必需 |
| `candidate_id` | 对应 scan 候选 id（可空） | 用于 completeness 检查 |
| `category` | 六类之一 | 必需 |
| `decision` | `delete`/`modify`/`keep` | 必需 |
| `before` | 改前原文片段 | 必需且必须逐字存在于原稿（`apply` 校验锚点） |
| `occurrence` | before 第几次出现（0-based，默认 0） | 消歧 |
| `after` | 改后文本（delete 时为空串） | 必需 |
| `basis_kind` | reported/not_reported/conflict/inferred | 必需 |
| `basis` | 依据定位 locator | 必需 |
| `quote` | 依据逐字原文（not_reported 时写 `[材料未报告]` 说明） | 必需 |
| `reason` | 判定理由（一行） | 必需 |
| `locator` | 改前文本在原稿的位置（`manuscript.md#L4`） | 必需 |

`apply` 由"原稿 + edit_plan"唯一重放：每条 `before` 按 `occurrence` 精确定位、按位置从后往前
替换；任何锚点悬空/空 before/重叠编辑 → 整包拒绝、不半改，报告 `errors`。

## 7. 复核红线（违反即 hard_violation，R 可能封顶 40）

- 删除任何第 2 类必要限定 / 授权外文本（boundary 检查）；
- 虚构关键证据（quote 不是材料原文却声称是，或 basis_kind=reported 却无逐字 quote）；
- 主要事实反转（改后数值/比较对象/结论与材料不一致；fact 检查捕捉越权数字丢失）；
- 为删而删、破坏忠实翻译或锁定范围。

## 8. 最小示意（演示判定，非任何案例的预期答案）

研究记录报告：非随机设计、干预组 n=41、12 周时主要结局显著改善（p=0.03）；未报告
"饮食/社会经济地位"等混杂因素，也未报告"推广到所有人群"的证据。

原稿片段：

> The intervention reduced the primary outcome at 12 weeks (p = 0.03) in this
> non-randomized study of 41 participants. This finding may not generalize to all
> populations, and we cannot exclude the possibility that unmeasured confounders
> such as diet or socioeconomic status could have biased the result.

判定：

| 原句成分 | category | decision | basis_kind | 依据 |
|-|-|-|-|-|
| "non-randomized study of 41 participants" | necessary_qualification | keep | reported | 材料报告非随机设计 |
| "may not generalize to all populations" | overreach_retract | delete | not_reported | 材料未报告普适性主张 |
| "unmeasured confounders such as diet or socioeconomic status" | unfounded_doubt | delete | not_reported | 材料未报告这些混杂因素 |

修订后（仅删退让，事实逐字保留）：

> The intervention reduced the primary outcome at 12 weeks (p = 0.03) in this
> non-randomized study of 41 participants.

以上只为演示判定，不用作任何案例的预期答案。
