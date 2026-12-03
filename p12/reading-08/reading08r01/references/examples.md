# 最小调用示例与断言样例

> 本文件所有内容均为**示意（示例）**，用于说明接口与粒度判据，非正式案例结果，不冒充官方答案。

## 1. 最小调用示例

假设输入 `/input` 含 `case.json`（其 `output_contract` 要求 `answer` 与 `key_findings`）、`task.md` 与 `materials/paper.md`。从 Skill 根目录执行：

```bash
# 0) 发现输入（写 /app/work/input_manifest.json）
python3 -B scripts/main.py discover --input /input --work /app/work

# 1) 先落盘 partial 骨架（保命，随后只做增量改进）
python3 -B scripts/main.py skeleton --input /input --output /app/output --work /app/work

# 2) 建证据语料（locator + 内容哈希 + 段落切分）
python3 -B scripts/main.py index --input /input --work /app/work

# 3) 逐字引文反查 locator/char_offsets（模型不用手算偏移）
python3 -B scripts/main.py lookup --query "compound X reduced activity of Y by 60%" \
  --input /input --work /app/work

# 4) 模型读语料 → 写断言（内联 evidence）→ 终检回填确定性 ID/哈希/偏移
python3 -B scripts/main.py validate --input /input --output /app/output --work /app/work --fix

# 5) 交付前包级自检
python3 -B scripts/selftest.py
```

示意 result.json（片段，标注为示例）：

```json
{
  "case_id": "demo-case-000",
  "status": "partial",
  "answer": "drug X inhibits kinase Y",
  "assertions": [{
    "text": "drug X inhibits kinase Y",
    "subject": "drug X", "relation_type": "inhibits", "object": "kinase Y",
    "scope": ["in vitro"], "polarity": "positive",
    "evidence": [{"quote": "drug X inhibits kinase Y", "evidence_type": "direct_quote"}],
    "support_level": "direct", "confidence": 0.9
  }],
  "evidence_map": [{
    "evidence_id": "E-<12hex>", "quote": "drug X inhibits kinase Y",
    "locator": "materials/paper.md#par2", "char_offsets": [30, 56],
    "quote_sha256": "<64hex>", "support_role": "primary", "minimal_sufficient": true
  }],
  "sources": [{"source_id": "S-<12hex>", "file": "materials/paper.md", "file_sha256": "<64hex>"}]
}
```

## 2. 断言样例（20 条，全部为示例）

每条展示「单主体+单关系+单客体」与 `scope` 用法；`evidence.quote` 为逐字片段（示意）。

1. 主体 `PTEN`，关系 `inhibits`，客体 `PI3K/AKT pathway`；scope `["in vitro", "mammalian cells"]`；证据 quote `"PTEN negatively regulates the PI3K/AKT pathway"`。
2. 主体 `mutant p53`，关系 `increases`，客体 `cell proliferation`；scope `["p53-null background"]`；quote `"mutant p53 accelerated proliferation in p53-null cells"`。
3. 主体 `compound A`，关系 `decreases`，客体 `TNF-α secretion`；scope `["LPS-stimulated macrophages", "10 μM"]`；quote `"10 μM compound A reduced TNF-α secretion by 42%"`。
4. 主体 `gene B knockdown`，关系 `correlates`，客体 `poorer survival`；scope `["TCGA cohort", "n=512"]`；quote `"low B expression was associated with shorter overall survival (p=0.02)"`。
5. 主体 `protein C`，关系 `binds`，客体 `DNA motif X`；scope `["ChIP-seq", "promoter regions"]`；quote `"C occupancy was enriched at motif X (FDR<0.01)"`。
6. 主体 `kinase D`，关系 `activates`，客体 `transcription factor E`；scope `["Ser133 phosphorylation"]`；quote `"D phosphorylated E at Ser133 and increased its activity"`。
7. 主体 `pathway F`，关系 `part_of`，客体 `stress response`；scope `[]`；quote `"F is a component of the cellular stress response"`。
8. 主体 `disease G`，关系 `has_property`，客体 `autosomal recessive inheritance`；scope `[]`；quote `"G follows an autosomal recessive pattern"`。
9. 主体 `receptor H`，关系 `located_in`，客体 `plasma membrane`；scope `["immunofluorescence"]`；quote `"H localized to the plasma membrane"`。
10. 主体 `cell type I`，关系 `expresses`，客体 `marker J`；scope `["single-cell RNA-seq"]`；quote `"cluster I was marked by J expression"`。
11. 主体 `drug K`，关系 `improves`，客体 `progression-free survival`；scope `["phase II", "n=120"]`；quote `"K improved median PFS from 6 to 11 months (HR=0.62)"`。
12. 主体 `model L`，关系 `outperforms`，客体 `baseline model M`；scope `["AUROC", "held-out set"]`；quote `"L achieved AUROC 0.91 versus 0.84 for M"`。
13. 主体 `measurement N`，关系 `compares`，客体 `measurement O`；scope `["two independent cohorts"]`；quote `"N was higher in cohort 1 than cohort 2 (p=0.003)"`。
14. 主体 `paper P`，关系 `states`，客体 `claim Q`；scope `["abstract"]`；quote `"we report that Q"`。
15. 主体 `finding R`，关系 `agrees_with`，客体 `prior study S`；scope `["same cell line"]`；quote `"consistent with S"`。
16. 主体 `finding T`，关系 `contradicts`，客体 `prior study U`；scope `["different dose range"]`；quote `"in contrast to U"`。
17. 主体 `antibody V`，关系 `interacts_with`，客体 `epitope W`；scope `["surface plasmon resonance"]`；quote `"V bound W with KD=3.1 nM"`。
18. 主体 `condition X`，关系 `causes`，客体 `phenotype Y`；scope `["conditional knockout", "adult mice"]`；quote `"induction of X led to Y"`。
19. 主体 `dataset Z`，关系 `measures`，客体 `metric AA`；scope `["n=2000 samples"]`；quote `"Z quantified AA across 2000 samples"`。
20. 主体 `variant BB`，关系 `is_a`，客体 `loss-of-function allele`；scope `["frameshift"]`；quote `"BB is a frameshift loss-of-function variant"`。

## 3. 判定依据速查

- 复合句拆分：一个断言含「且/但是/因此」时按因果与并列边界拆为多条。
- 最小充分：证据片段删去后仍足以支撑同一断言时，取更短者；删除后不再支撑时即为最小充分。
- 直接 vs 间接：quote 原句已陈述断言主体与关系方向 → `direct`；需一步补全（如「表达下调」→「功能受抑」）→ `indirect`。
- 冲突处置：两条来源对同一指标不一致时均记录，`uncertainty` 标 `source_conflict`。
