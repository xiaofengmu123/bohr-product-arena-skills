# 契约与定义（conventions）

本文件定义 result.json schema、保真核对维度、诊断分类与证据溯源规范，供脚本与 SKILL.md
共同引用。

## 1. result.json schema

```text
{
  case_id: str                      # 固定案例编号（C01/C02/C03）
  status: str                       # complete | partial | insufficient_evidence | input_error | failed
  status_reason: str                # 状态原因（含“失败及原因”）
  result: {
    language: str                   # zh | en
    targets_total: int              # 题目要求的目标段数（固定案例 8，公开开发案例 9）
    targets_delivered: int          # 已有可粘贴替换稿的目标段数
    passages: [ {                   # 逐段交付
      target_id: str                # E01–E08 / E01–E09
      locator: str                  # 材料位置，如 C01_固定案例.docx#p3
      original: str                 # 原文段落（核对基准）
      highlighted: str              # 黄色高亮定位的具体表达
      diagnosis: { problem: str, reason: str, necessary_reiteration: bool }
      replacement: str              # 可直接替换的成稿，无 [S:]/[C:] 标记
      fidelity_checklist: [ ... ]   # 保真核对表，见 §3
      unchanged: bool               # 是否原样保留（如 C01E01 保留例外）
      unchanged_reason: str         # 原样保留的理由
    } ],
    out_of_scope_note: str          # 未编号段落只读说明
  },
  evidence: [ { claim_id, target_id, locator, quote, kind, note } ]
  sources: [ ... ]
  uncertainties: [ ... ]            # 未报告、冲突、权限、适用边界
  pending_human: [ ... ]            # 需人工确认项
  change_log: [ { ts, step, note } ]
  degradations: [ ... ]
  errors: [ ... ]
  runtime: { started_at, model, seed, requests_used }
}
```

约束：output_contract 的全部键必须存在（缺值 `null`/`[]`），未知键不删不改名；
`replacement` 保持“可直接粘贴”，不得混入溯源标记或写作建议。

## 2. 诊断分类（去 AI 特征的问题类型）

| 类型 | 判定 | 处置 |
|-|-|-|
| 套话/空表态 | 无信息量的表态句（如“具有重要意义”“不可忽视”） | 落到具体命题或删除 |
| 无效重复 | 同一信息在目标段内重复表述 | 压缩；保留必要的承前/复现 |
| 必要复现 | 跨段维持术语、比较基准或限定所需的重现 | 保留并说明理由 |
| 机械结构 | 整齐排比/模板句式与科研语气不符 | 重组为信息密度更高的句式 |
| 拔高/夸大 | 把描述写成普遍结论或已完成事实 | 收回至原论断力度 |
| 抽象模糊 | “相关”“一定”“某种”等不落实处 | 以原文事实替代为具体命题 |

## 3. 保真核对表（fidelity_checklist）维度

每项必填 `dimension`、`anchor`（核对锚点名）、`original`（原文字串 quote）、`replacement`
（改稿对应字串）、`status`、`note`。

| dimension | 对应评分 | 必须核对的锚点 |
|-|-|-|
| fact | R1（30） | 数值/单位/样本量/比较基准/术语定义/方法步骤与方向 |
| evidence | R2（25） | 引文与归属、共同前提、否定范围、观测/解释/方案/示例层级、结论强度与适用边界 |
| expression | R3（35） | 指定问题是否解决、具体顺畅、术语与语气适配 |
| boundary | R3/R4 | 只改圈定段、锁定文本逐字符保留、未编号段未改动 |
| delivery | R4（10） | 替换稿完整、可直接粘贴、状态准确 |

`status` 取值：`preserved`（原样保留）、`adjusted`（等义改写）、`locked`（锁定文本不动）、
`needs_review`（缺证据/冲突/待确认，须同步写入 uncertainties/pending_human）、`added`/
`removed`（仅限套话删除与无事实新增的连接性调整，须在 note 说明依据）。

## 4. 证据溯源规范

- 每个关键事实/数值/引文/结论强度判断，须在 `evidence` 中给出 `locator`（材料位置）与
  `quote`（材料逐字原文）；取不到原文标 `[无法解析]`，不得凭文件名或领域常识补写。
- 冲突信息并列各方+来源，标 needs_review；不隐藏、不择一。
- 缺失字段写 `unknown`；不虚构 DOI、引文、数值。
- 同一指标两处来源不一致时记 `source_conflict`，并写入 uncertainties。
