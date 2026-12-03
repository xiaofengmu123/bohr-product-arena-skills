# 输入 / 输出契约与回填规则

## 运行时路径

- 输入目录：`/input/`，至少含 `case.json` 与 `task.md`；其余材料可能位于 `materials/` 或根目录。
- 输出目录：`/app/output/`，所有产物写在此处。
- 工作目录：`/app/work/`，仅用于临时文件。

## result.json 结构

顶层字段：

- `case_id`：取自 `case.json` 的 `case_id / id / challenge_id / armiId / task_id`，找不到时为 `"unknown"`。
- `output_contract` 的全部键：若 `case.json` 存在 `output_contract`，逐键原样回填，缺值填 `null`；未知键不删、不改名。若不存在，写 `"output_contract": null`。
- `status`：`ok | partial | insufficient_evidence | input_error`。
- `artifacts`：`{"primary": 主产物路径, "extra": [...]}`，路径为 `/app/output/` 下的相对文件名。
- `evidence_map`：`[{"claim", "locator", "quote"}]`，每项指向材料中的逐字片段。
- `sources`：`[{"path", "bytes", "role"}]`，role 为 `case_meta / task / materials / input`。
- `uncertainty`：字符串数组，如实记录不确定项与局限。
- `pending_human`：`[{"item", "why"}]`，需人工补充或确认的事项。
- `errors` / `degradations`：解析错误与降级记录。
- `change_log`：`[{"step", "time", "note"}]`，含 `skeleton → discover → parse → detect → finalize`。
- `runtime`：秒。

## 证据映射规则

- 关键结论（分歧、一致、待补、配图关联）都要有 `locator`（`文件相对路径::rowN`）与 `quote`（解析出的原始单元格内容，截断至 240 字符）。
- 同一指标两个来源不一致：全部保留并标 `source_conflict`，不得只取其一。
- 无材料支撑的结论一律不写；缺失写 `not_reported` 或放入 `pending_human`。

## 场景字段别名（脚本内置）

- id：`id / article_id / paper_id / ref_id / panel_id / figure_id / 编号 / 文献编号 …`
- 决策：`decision / verdict / screen_result / 筛选结果 / 结论 / 决定 / 判定 …`
- 理由：`reason / note / comment / 理由 / 说明 / 备注 / 批注 / 意见 …`
- 配图：`source / source_image / original / image_path / 原图 / 源图 …`
- 裁剪：`crop / crop_box / region / bbox / 裁剪区域 / 框选 …`

新增材料若使用其他命名，扩展 `CANONICAL` 即可，不改变其余流程。
