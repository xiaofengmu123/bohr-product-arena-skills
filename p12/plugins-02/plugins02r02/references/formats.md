# 输入格式与脚本解析规则（供复核与排错）

## 1. 输入发现规则（discover.py）

- 递归扫描 `/input`，不假定文件名；`case.json`、`task.md` 之外的材料一律作为 `sources` 记录。
- 文本按 `utf-8-sig → utf-8 → gb18030 → latin-1` 顺序解码；坏编码降级为 `errors="replace"` 并写入 `degradations`。
- 单文件超 2MB 跳过并在 `warnings` 记录 `oversize`，不崩溃。
- `case_id` 提取优先级：case.json 的 `case_id`/`id`/`challenge_id`/`armiId` → task.md 的 `challenge_id:`/`case_id:` → 反引号包裹的 8–64 位标识 → 材料内容哈希 `derived-<12hex>`（绝不编造业务 id）。
- `task_type` 由关键词打分决定：`literature_screening`（筛选/文献/摘要/纳入/排除/screen/abstract/prisma…）、`figure_review`（配图/原图/裁剪/批注/审稿/figure/panel/crop/roi…），否则 `generic_handoff`。

## 2. 决策归一化规则（reconcile.py）

| 原值（不区分大小写） | 归一化 |
| --- | --- |
| include / in / yes / y / 1 / true / 纳入 / 留 / 保留 / 入选 / 录用 / related / relevant / keep / accept / 通过 | `include` |
| exclude / out / no / n / 0 / false / 排除 / 剔除 / 弃 / 不用 / 不相关 / irrelevant / remove / reject / 不通过 | `exclude` |
| maybe / uncertain / unsure / ? / 不确定 / 待议 / 待定 / 讨论 / borderline / partial / 需讨论 | `maybe` |
| 其他 / 缺失 | `unknown` |

两位及以上成员对同一 `article_id`（缺 id 时用规范化标题前 120 字符）的 `include/exclude/maybe` 取值不同，即记为分歧文章，写入 `disagreements` 并标 `pending_human=true`；`unknown` 不参与冲突判定。

## 3. 结构化记录可解析格式

- **JSON**：顶层 list；或顶层 dict 的 `records/rows/items/data/entries`；或以 `article_id` 为键的 dict。
- **CSV/TSV**：`csv.Sniffer` 自动识别 `, ; \t |` 分隔符，首行为表头。
- **Markdown 表格**：`|` 分隔行，跳过 `---` 分隔行。
- 字段别名自动识别（示例）：`article_id`（id/ref_id/编号/文献编号/pubmed_id/doi）、`title`（标题/文献/paper）、`decision`（verdict/include/exclude/判断/决定/筛选结果/是否纳入）、`reason`（理由/说明/备注/依据）、`reviewer`（coder/成员/筛选人/author/who）。

解析失败或无可结构化数据时，脚本**降级为证据装配模式**（`generic`）：提取 `key: value` / `key=value` 行做跨文件冲突检测（`source_conflict`），并如实写 `warnings`，绝不编造记录。

## 4. analysis.json（模型增量结论，可选但推荐）

模型在步骤 1–3 把推理结论写成 `/app/work/analysis.json`，`reconcile.py --finalize` 会自动合并。字段：

```json
{
  "title": "…", "summary": "…", "task_type": "…",
  "contributions": [{"name":"…","role":"…","contribution":"…","evidence":{"locator":"…","quote":"…"}}],
  "disagreements": [{"id":"…","description":"…","resolution":"…","decision":"…","evidence":[{"locator":"…","quote":"…"}]}],
  "decisions": [{"id":"…","decision":"…","basis":[{"locator":"…","quote":"…"}]}],
  "evidence_map": [{"locator":"…","quote":"…","claim":"…"}],
  "uncertainty": ["…"], "pending_human": ["…"], "limitations": ["…"],
  "warnings": ["…"], "errors": ["…"], "degradations": ["…"]
}
```

`evidence` 内的 `locator` 必须指向真实文件（如 `materials/paper.md` 或 `materials/reviewer_a.csv#3`），`quote` 必须是原文逐字片段；`finalize` 会做子串核验并写入 `verified`。

## 5. 自检三步（提交/交付前）

```bash
python -B scripts/discover.py --help                 # 退出码 0
python -B scripts/reconcile.py --help                # 退出码 0
python -B scripts/selfcheck.py --help                # 退出码 0
```

```bash
python -B scripts/discover.py --input ./demo/input --output ./demo/output --work ./demo/work
python -B scripts/reconcile.py --input ./demo/input --output ./demo/output --work ./demo/work --finalize
python -B scripts/selfcheck.py --input ./demo/input --output ./demo/output
```

三种异常各跑一次：空目录（应 `insufficient_evidence`、退出码 0）、坏 JSON（应记入 `degradations`）、缺输入目录（应 `input_error` 或 `insufficient_evidence`）。重复运行同一输入两次，`result.json` 除时间戳外应一致。
