# 文献翻译规则与核验口径

本文件是 `SKILL.md` 的补充规范，供 Agent 在翻译、回填与人工复核时对照使用。所有约定都以"能回到原文、可重复运行、可被他人复用"为目标。

## 1. 术语表格式（terminology.json）

```json
{
  "source_language": "en",
  "target_language": "zh",
  "entries": [
    {
      "source_term": "operando spectroscopy",
      "target_term": "原位光谱",
      "note": "全文统一；图注/结论同样译名",
      "first_occurrence": "seg-0003",
      "verified_in": ["title", "abstract", "fig1-caption", "conclusion"]
    }
  ]
}
```

规则：
- 一个 `source_term` 只允许一个 `target_term`；确有多义时拆成两条并注明出现位置，不允许一段一个译名。
- 译名一旦锁定即为强约束，标题、摘要、正文、图注、表头、结论必须一致。
- `verified_in` 记录已核对的部位；没核对到的部位不要写进去。
- 数字、单位、公式、文献编号**不进术语表**，它们按保形规则处理（见第 4 节）。

## 2. 段号与对齐约定

- 段号 `seg-NNNN` 按原文顺序连续编号，与 `segment_plan.json` 一一对应，不允许跳号、重号。
- `locator` 形式：`<材料名>#p<页码>#para<段号>`（如 `paper.pdf#p3#para2`）；没有页码时用 `para<段号>`。
- 跨页/跨栏/跨章节接续的段落，只给一个 `seg_id`，`locator` 写清起止（如 `paper.pdf#p5-p6#para8`），不得拆成两段重复译。
- 原文与译文必须段落级对齐：一段原文对应一段译文，句子边界尽量保留，方便逐段修改与引用核对。

## 3. 未译/存疑标注规则

- 译文正文中拿不准的地方用「**〔译注：…〕**」就地标注，`evidence_map.json` 里 `status` 写 `uncertain`。
- 完全无法翻译或材料残缺处，`translation.md` 写「**〔未译：原因〕**」，并在 `untranslated` 清单里登记。
- 禁止用含糊的"大概/可能"代替判断：要么给出译法依据，要么明确标注存疑。
- 参考文献条目无法解析时，原文标记（`[12]`、作者-年份）原样保留，`uncertainty` 注明"未解析，仅保形"。

## 4. 核验口径（translation.md 自检对象）

| 对象 | 保形/转写规则 |
|-|-|
| 数字 | 数值逐字保留；千分位、小数点、科学计数法、正负号不丢不改；换算需写依据 |
| 单位 | 单位与数值一致；`µm`/`μmol`/`kV` 等原样或按学科惯例等价转写 |
| 公式 | 优先 LaTeX/编号保形；改排版需保持数学等价，并写译法依据 |
| 图表编号 | `Figure 3`/`Table 2` 编号与指代不改；跨页图注与图内文字一并覆盖 |
| 文献引用 | `[12]`、`[3,5,8]`、作者-年份标记原样保留；参考文献列表逐条对照 |
| 否定与限定 | not/no/without/only/unless/if/within/at least 等逐处核对，不得漏译、不得反义 |
| 指代/因果/让步 | 代词先行词、because/although/whereas 等关系与原文一致，不凭空指代 |

脚本 `scripts/main.py --verify` 会自动检查：契约字段齐全、术语表译名是否出现在译文、证据映射是否存在。数字/否定/引用/公式的逐项核验以 `lit_utils.py` 的粗检为提示，最终由人工确认。

## 5. 降级与诚实口径

- `status` 取值与含义：`ok`（覆盖任务要求且核验通过）、`partial`（部分完成，明确列局限）、`insufficient_evidence`（材料不足/无法读取）、`input_error`（输入解析失败）。
- 材料缺失、无法判断、运行失败三者分别写清，不混为一谈。
- 不依据错误的领域标签补造数据；原文没有的信息写 `not_reported`，不猜测。
- 缺软件/缺 OCR/缺字体等如实写 `limitations`，绝不虚构运行结果或评测分数。

## 6. 复用与维护

- 换一篇新论文时：替换 `/input` 材料 → `--discover` 生成新骨架 → `--dump-text/--segment/--terms` 重建计划与候选 → 人工锁定术语 → 逐段翻译 → `--verify/--finalize`。
- 术语表可跨论文复用：同领域新论文把上一篇 `terminology.json` 作为起点，只增补、不覆盖已定译名。
- 所有脚本无随机数、固定排序，同一输入重复运行产出相同的 `segment_plan.json` 与检查结果。
