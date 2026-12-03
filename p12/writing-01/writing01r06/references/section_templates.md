# 章节模板与学科规范（Section Templates）

正文写作前，先从 case.json 的 output_contract / 题目要求判定体裁，再按下表把必备章节逐条
登记进 `plan.json` 的 `sections[]`（`required=true`）。这是「全得起来」的可复用资源，Agent 可
直接摘取，不必临场重写。

## 1. 体裁 → 必备章节速查

| 体裁 | 必备章节（required） | 常备可选章节 |
|-|-|-|
| 研究论文 (research article) | 标题、摘要、引言、方法、结果、讨论、结论、参考文献、数据可得性 | 致谢、补充材料 |
| 综述 (review) | 标题、摘要、引言、主体分节（≥2）、结论与展望、参考文献 | 方法（检索式/纳入排除） |
| 病例报告 (case report) | 标题、摘要、引言、病例描述、讨论、结论、参考文献、知情同意声明 | — |
| 会议摘要 (abstract) | 背景、目的、方法、结果、结论 | 资助声明 |
| 结构化写作/改稿/校对 | 以 output_contract 指定字段为准，未知字段原样回填 null | — |

判定不清时：把 output_contract 中所有字段登记为 required，并在 `plan.json.constraints` 注明
「体裁未明确，按契约字段铺陈」，不凭空增删章节。

## 2. 声明字段（Declaration fields，缺则显式标 `[缺失]`）

- 利益冲突声明（Competing interests）
- 数据可得性声明（Data availability）
- 资助声明（Funding）
- 作者贡献声明（Author contributions，CRediT 或文字描述）
- 伦理/知情同意（Ethics & consent，涉及人/动物研究时必需）
- 致谢（Acknowledgements，可选）

处理规则：材料中有内容 → 转写并挂 `[S:claim_id]`；材料没有 → 保留小节标题并写 `[缺失]`，
计入 `uncertainty`，不编造作者、资助号或伦理批件号。

## 3. 图/表与图注最小要求

- 图注必须回答「这是什么 + 关键条件 + 关键数值/误差 + 样本量 + 显著性标记」；缺项标 `[缺失]`。
- 图内每个关键数值先在 `figure_model.json` 登记（name/value/unit/source_claim），再进入正文，
  禁止正文数字与图面不一致。
- 表头单位、样本量、显著性说明放在表注，与图注同标准。
- 相关性不得写成因果；趋势描述保留原文语气（如 "was associated with" 不写成 "caused"）。

## 4. 引用最小可核格式

```
[C:key] 作者. 题目. 期刊 年份;卷(期):页. DOI
```

- DOI 缺失写 `DOI: unknown` 或省略 DOI 字段，禁止杜撰；卷期页码缺失写 `null`。
- 引用格式不认识的条目统一转成上列格式，保证逐字段可核对。

## 5. 术语与缩写

- 首现给出全称 + 缩写（如 "人工智能（AI）"），统一记入 `plan.json.glossary`。
- 同一概念全文只用 canonical 形式；材料中多写法并存时，正文取其一，其余记入 `variants`，
  冲突时并列并标 `[冲突待确认]`。
