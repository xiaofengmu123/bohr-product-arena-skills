# 契约与格式约定（Conventions）

## 1. result.json 顶层 schema

`/app/output/result.json` 顶层键 = `case_id` + 统一输出字段 + 固定附加字段。所有值必须 JSON 合法；未知输入键不删不改名，缺失值给 `null`/`[]`。

| 键 | 类型 | 语义 | 必填 |
|-|-|-|-|
| `case_id` | string | 固定案例编号（C01/C02/C03/P01），取 `/input/case.json` 的 `id`/`case_id`/`case`，缺省用文件名 | 是 |
| `result` | object | 主结果：`{E0X: {original, replacement, locator}}` 逐段替换稿 | 是 |
| `evidence` | array | 来源、定位、依据与差异：每项 `{marker, locator, original_quote, revised, status}` | 是 |
| `status` | string | `complete \| partial \| insufficient_evidence \| input_error \| failed` | 是 |
| `uncertainties` | array | 未报告、冲突、权限、适用边界项：`{type, detail, source}` | 是 |
| `sources` | array | 材料来源：每项 `{claim_id, locator, quote}`（claim_id 用 `E0X`） | 是 |
| `uncertainty` | object | `uncertainties` 的规范化汇总 `{count, items}`，与前者同步 | 是 |
| `pending_human` | array | 需人工确认项 | 是 |
| `change_log` | array | 每次改动 `{ts, step, note}` | 是 |
| `errors` | array | 解析/读取失败记录 | 是 |
| `degradations` | array | 降级记录（跳过的文件、无法解析等） | 是 |
| `runtime` | object | `{seconds}` | 是 |

`status` 语义（诚实优先，绝不虚标）：
- `complete`：E01—E08 全覆盖、无锁定段越界、无缺 quote、`replacements.md` 已产出；
- `partial`：有可交付部分，但存在缺口/待确认项；
- `insufficient_evidence`：材料为空或不足以改写；
- `input_error`：输入 JSON/文件不可解析且无可用材料；
- `failed`：脚本或流程失败。

## 2. 主产物 `replacements.md` 格式

每个目标段一个二级标题 `## E0X`，段内依次为原文（逐字 quote）、改写稿、保真核对表。示例：

```markdown
# 逐段替换稿与保真核对表
- case_id: C01
- source: C01_固定案例.docx
- generated: 2026-12-03T00:00:00Z

## E01
- **原文**: <材料中的逐字原句，含编号前缀原样保留>
- **改写稿**: <可直接粘贴替换的成稿，只改圈定段>
- **保真核对表**:
  | 核对项 | 原稿要点 | 改稿保留情况 | 状态 |
  | --- | --- | --- | --- |
  | R1 研究状态与对象 | ... | ... | 保留 |
  | R1 数据及比较基准 | ... | ... | 保留 |
  | R1 术语与定义 | ... | ... | 保留 |
  | R1 方法步骤与方向 | ... | ... | 保留 |
  | R2 引文与归属 | ... | ... | 保留 |
  | R2 共同前提与否定范围 | ... | ... | 保留 |
  | R2 观测/解释/方案/示例区分 | ... | ... | 保留 |
  | R2 结论强度与适用边界 | ... | ... | 保留 |
```

改写稿可跨多行；`scripts/main.py evidence` 按 `## E0X`、`- **原文**`、`- **改写稿**`、`- **保真核对表**` 四个锚点校验。

## 3. 锁定范围与保真规则

- 只改编号 E01—E08（开发案 E01—E09）且黄色高亮定位的段落；未编号段落只读，逐字符不变。
- C01 的 E01 若已清楚：可原样保留并写明理由，或作等义轻改，均不扣分。
- 任何缺证据处标 `[待确认]`，缺内容标 `[缺失]`，冲突标 `[冲突待确认]`，解析失败标 `[无法解析]`；这些标记必须同步进 `uncertainties`。

## 4. 脚本调用（相对路径，纯标准库）

在 Skill 根目录执行：

```bash
python3 scripts/main.py init      --input /input --output /app/output --work /app/work
python3 scripts/main.py evidence  --draft /app/output/replacements.md --profile /app/work/case_profile.json --work /app/work
python3 scripts/main.py check     --draft /app/output/replacements.md --profile /app/work/case_profile.json --result /app/output/result.json --work /app/work
python3 scripts/main.py merge     --result /app/output/result.json --work /app/work
python3 scripts/main.py selfcheck
```

- 缺参数时 `--input/--output/--work` 缺省指向 `/input`、`/app/output`、`/app/work`。
- `init` 产出 `/app/work/case_profile.json`（段落级索引：每段 locator + 逐字 quote + 是否黄色高亮/编号目标段）与 `/app/output/result.json` 骨架（`status=partial`）。
- 文档解析只认 `word/document.xml` 中的黄色高亮（`w:highlight w:val` 为 yellow）与 `E0X` 编号；不依据文件名或领域标签补造内容。
