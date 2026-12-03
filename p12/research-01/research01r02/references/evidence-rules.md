# 证据规则与字段规范（可复用）

本文件是 `SKILL.md` 第 3、6、7 节的展开规范，供 Agent 在 P1–P3 阶段逐条对照执行。所有字段名与 `core_impl.py` 的校验逻辑一一对应，改字段前须同步改脚本。

## 1. 证据卡（evidence_cards.jsonl，每行一个 JSON 对象）

```json
{"id": "E1", "subquestion": "SQ1", "source": "materials/a.pdf",
 "locator": {"unit_type": "page|section|table|para", "unit_id": "p3 §2.2"},
 "quote": "逐字引用", "claim": "支持的论断",
 "judgment": "supports|partial|unsupported|conflicts|extraction_failed",
 "reason": "理由", "conclusion_ids": ["C1"]}
```

- `id`：全案例唯一、稳定（`E1`、`E2`……），重复运行不变。
- `quote`：**逐字**取自材料；PDF 换行/断字用 `scripts/main.py` 的空白归一化后仍能匹配。
- `locator.unit_type` 必须来自 `page|section|table|para|figure` 五类；`unit_id` 写具体页码/节号/表号/段落号。
- `source`：相对 `/input` 的路径；读过的文本缓存到 `/app/work/materials_cache/<原名>.txt`，使 `selfcheck` 能逐字回源。
- `judgment`：只判定"材料内是否支持该 claim"，不判定 claim 的科学真伪。

## 2. 结论（research_product.conclusions）

每条结论 `id` 唯一，`evidence_ids` 必须命中证据矩阵；`strength` 三档：
- `established`：多份材料一致支持或单份直接逐字支持，无冲突。
- `inferred`：由材料合理推断，或仅单份间接支持。
- `conjectural`：证据不足、需显式说明的猜想；quote 回源失败时至少降到此档。

## 3. 冲突证据（uncertainty.conflicts）

不静默择一，逐条并列：

```json
{"source_a": "materials/a.pdf p4", "source_b": "materials/b.pdf p2",
 "issue": "同一指标的两个数值不一致", "resolution": "二者并列，未裁定",
 "status": "resolved|undetermined"}
```

`resolution` 写"并列、未裁定"不是套话，而是明确记录无法裁定的状态。

## 4. 研究空白（uncertainty.gaps / pending_human）

空白必须是**基于检索缺口的可操作描述**，形如"缺少对照组/缺少 2020 年前数据/该子问题 0 条证据"，禁止写"需要进一步研究"这类套话。`pending_human` 写"需要人工补什么"，如"该 PDF 无文本层，需 OCR 后人工复核 p7 表格"。

## 5. 停止条件（search_plan.md 必须写明）

- 每个子问题至少 1 条 `supports/partial` 证据，或已明确判定为空白。
- 已覆盖所有纳入材料的证据字段，无新增字段可提取。
- 新增检索不再改变任何结论（边际收益为 0）即停止，不重复查同一批文献。
