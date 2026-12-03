# 误差线图契约与图面规范（errorbar-sample-counter 参考）

> 平台契约字段名以题面 `case.json.output_contract` 为准；本文件给字段语义与机器可验证的写法。

## 1. result.json 字段

### 1.1 契约根键（逐键回填）

| 字段 | 类型 | 写法要求 |
|---|---|---|
| `case_id` | string | 原样回填，禁止丢失 |
| `status` | string | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `editable_source` | object | `{path, format:"svg", editable:true, layers[], text_count, sha256}` |
| `export_artifact` | object | `{png:{path,width,height,dpi,engine}, pdf:{path,pages,vector,engine}}` |
| `content_map` | array | 分组/误差线/样本计数/图例逐条 `id` 与溯源 |
| `compliance_checks` | array | 逐项 `{id, required, measured, verdict}` |
| `exceptions` | array | 每条 `{item, reason, impact}` |

统一信封（始终输出）：`sources`、`uncertainty`、`pending_human`、`errors`、
`degradations`、`change_log`、`runtime`。

### 1.2 命名别名（兼容不同题面的契约命名）

脚本同时填充语义等价键，保证换了命名约定也不为空：

| 主键 | 别名 | 说明 |
|---|---|---|
| `editable_source` | `editable_source_files`（数组） | 可编辑源 |
| `export_artifact` | `export_files`（数组） | PNG/PDF 导出件 |
| `content_map` | — | 元素级溯源 |
| `evidence_map` | `provenance` | 结论级逐字证据 |
| `uncertainty` | `uncertainties` | 不确定项（对象/字符串两种形态） |
| `change_log` | `changes` | 确定性变更记录 |

`fill_contract()` 只挑选 `output_contract` 声明的键，未知键保留 `null`/`[]`，不静默改名。

## 2. change_log 与确定性

`change_log` 每条为 `{seq, stage, action, detail}`：seq 递增，内容只由输入决定。墙钟时间
只在 `runtime.change_times`（数组，与 change_log 同长）与 `runtime.generated_at`。因此
同一输入两次运行，`result.json` 除 `runtime` 外逐字节一致，SVG/PNG/PDF 逐字节一致。

## 3. 工作稿 draft.json（误差线图主模型）

```json
{
  "title": "图标题",
  "kind": "bar",
  "x_label": "分组",
  "y_label": "测量值",
  "unit": "",
  "error_type": "SD",
  "groups": [
    {"id": "g1", "label": "Control", "mean": 12.5, "error": 1.8, "n": 6,
     "raw_mean": "12.5", "raw_error": "1.8", "raw_n": "6",
     "source": {"source_id": "S2", "locator": "line.2", "quote": "Control,12.5,1.8,6"}}
  ],
  "data_points": [],
  "nodes": []
}
```

- `error` 为对称误差；非对称用 `error_low`/`error_high`。误差线上下界 = `mean ∓ error_low / mean + error_high`。
- `n` 必须是 ≥1 的整数（样本计数）；`raw_*` 保留源表逐字形态。
- `source.quote` 逐字复制 `show` 输出，`quote_hits()` 做去空白子串命中校验。
- 兼容通用兜底：`nodes`（示意图）或 `data_points`（折线图）二选一，groups 优先。

## 4. SVG 图面规范

- 图层：`layer-background`、`layer-axes`、`layer-errorbars`、`layer-bars`（或 `layer-dots`）、`layer-labels`。
- 元素 id 命名：柱 `bar-<gid>`、点 `dot-<gid>`、误差线 `errbar-<gid>`、端帽 `errcap-<gid>-hi/lo`、
  值标注 `vlabel-<gid>`、样本计数 `nlabel-<gid>`、分组标签 `xlabel-<gid>`。
- `content_map` 中的 `id` 必须与 SVG 元素 id 完全一致（机器可核）。
- 图例项数必须等于图面编码类别数；本 Skill 用柱色编码分组，图例=分组数。

## 5. 一致性检查（check/build/selfcheck 均跑）

1. 分组 `id` 唯一；`mean` 数值；`error`/`error_low`/`error_high` ≥ 0；`n` 为正整数。
2. 每个 `source` 有 `source_id + locator + quote`，quote 在材料语料中命中。
3. `content_map` 每个 id 能在 SVG 中找到；图例项数 == 分组数。
4. `compliance_checks` 任何 `verdict=fail` 都把 `status` 降为 `partial`。
5. `export_artifact.pdf.pages` 与实际 PDF 页对象数一致；PNG IHDR 尺寸可解。

## 6. 常见错误对照

| 错误写法 | 后果 | 正确做法 |
|---|---|---|
| 只交一张 PNG，无 SVG 源 | 不可编辑，判低分 | 先建可编辑 SVG，再导出位图/PDF |
| `content_map` 有元素但 SVG 查不到 id | 溯源断裂 | 生成时共用同一套 id |
| 误差线只画一根竖线无端帽 | 误差范围不可读 | 上下端帽 + 独立 `errcap-*` 元素 |
| 漏掉 n= 标注 | 「样本计数」要求未满足 | 每个分组输出 `nlabel-<gid>` |
| `change_log` 塞墙钟时间 | 两次运行不一致 | 时间进 `runtime.change_times` |
| 纯标准库兜底当正式渲染 | 文字/矢量质量差 | 有平台工具时优先调用并落盘 |
