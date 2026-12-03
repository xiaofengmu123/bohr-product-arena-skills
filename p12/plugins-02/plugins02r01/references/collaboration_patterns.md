# 协作模式与插件操作规则

`scripts/plugin_gen.py` 按关键词把案例归入三种模式之一，并生成对应操作的插件引擎。本节写清每种模式的识别词、输入/输出契约与交接方式，供复核与扩展。

## 1. 文献筛选分歧合并（`screening_disagreement` → `merge_screening`）

- 识别词：筛、文献、综述、不一致、意见不同、纳入、排除、标题和摘要、screening、disagreement、include/exclude、摘要。
- 分工：筛选者 A、筛选者 B 各自独立筛选并记录 `decision`（include/exclude/maybe）与 `reason`。
- 输入：`articles.json`（可选，`id→title/abstract`）、`review_a.json`、`review_b.json`（`[{id, decision, reason}]`）。
- 输出：`disagreements.json`：`summary`（总数/一致/分歧/仅A/仅B）+ `disagreements`（每项含双方理由、摘要、`final_decision`/`final_reason` 占位）。
- 交接：两人先看分歧项与摘要，讨论后把最终决定写回同一文献下；插件只做结构化合并，不做自动判定。

## 2. 图表裁剪位置核对（`figure_crop_verification` → `verify_crop`）

- 识别词：图、裁剪、原图、显微、OMERO、panel、crop、figure、切片、配图、批注、框。
- 分工：制图者关联原图并记录裁剪区域；合作审稿者并排核对并留批注。
- 输入：`panels.json`（`[{panel, source_image, crop:{x,y,w,h}, note}]`）、`annotations.json`（`[{panel, author, comment, status}]`）、共享图片目录。
- 输出：`verification_report.json`：`summary`（面板数/原图命中/裁剪合法/待处理批注）+ 每面板的 `source_found`、`crop_valid`、`issues`、`annotations`。
- 校验口径：`crop` 的 x/y/w/h 须为非负数值；`source_image` 相对 `base_dir` 存在；图像尺寸不在标准库内解析，不冒充"已核对像素内容"。

## 3. 材料交接与续作核对（`material_handoff` → `review_handoff`）

- 识别词：无命中时的兜底；适合"一方改数据/方法、另一方接续分析"的通用交接。
- 分工：成员 A 留下材料/证据/方法并标注来源；成员 B 按清单核对并续作。
- 输入：`handoff.json`（`[{id, artifact, claim, provenance, owner}]`）。
- 输出：`review_checklist.json`：逐项把 claim 转成"核对…"动作，`status=to_verify`，`notes` 留白。

## 4. 通用规则

- 模式识别：命中词计数最多者胜出；无命中回退到 `material_handoff`；`case.json` 若显式给 `operation`/`mode` 字段，优先采用。
- 分工：`case.json` 的 `parties`/`roles`/`members` 优先；否则用模式默认分工并标 `uncertainty`。
- 样例数据一律显式标注"脱敏示例"，只用于复测引擎，不冒充真实协作产物。
- 引擎只做确定性合并/核对，不引入随机数、不联网；相同输入产生相同输出。
