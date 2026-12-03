# result.json 契约与自检清单

## 1. result.json 字段语义

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string | 案例标识；缺省 `unknown`，不得为空 |
| `status` | string | `complete` / `partial` / `failed` / `insufficient_evidence` / `input_error` |
| `primary_outputs` | array | 主产物路径与 kind |
| `editable_source_files` | array | 可编辑源文件（分层 SVG） |
| `export_files` | array | PNG/PDF 导出件；失败项记 `status=failed` + `reason` |
| `figure_spec` | object | 图面规格（panel、grid、scale_bar、channel），改后重跑 render 即重绘 |
| `scale_bars` | array | 每个比例尺的 `length` / `unit` / `pixels` / `evidence_id` |
| `provenance` | array | 图元 → 证据映射，`confirmed` 布尔 |
| `evidence_map` | array | 每条结论含 `locator` + 逐字 `quote`，`status` 五态 |
| `sources` | array | 材料与 case.json/task.md 的路径与用途 |
| `uncertainty` | array | 每条含 `item` / `reason` / `impact` / `mitigation` |
| `pending_human` | array | 需人工判定项 |
| `errors` / `degradations` | array | 错误与降级记录 |
| `change_log` | array | 每步 `time` / `action` / `detail` |
| `runtime` | object | `started_at` / `case_keys` / `content_sha256` |

**契约回填规则**：读 `case.json.output_contract` 后，其全部键必须原样回填到
result.json（未知键不删除、不改名），本包标准字段作为默认骨架补齐。缺值给
`null` / `[]`，不得静默省略。

## 2. evidence_map 的 status 五态

- `confirmed`：quote 逐字支持 claim；
- `inferred`：合理推断，`notes` 写明推理；
- `pending_human`：需人工确认（如 OCR 识别或可疑元数据）；
- `conflict`：两个来源不一致，两条都记录；
- `not_reported`：材料未记载，用于显式负向核验（"无浓度/无时间点/无像素尺寸"）。

缺 `locator` 或 `quote` 任一者，`validate` 直接报错。

## 3. 自检清单（交付前逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料 → 解析 → 比例尺 → SVG → 导出」，非套模板
- [ ] 每个 panel 对应一份真实源图像，channel 与描边色/图例一致
- [ ] 比例尺长度、单位、像素长度与像素尺寸来源逐项可复核（不出现无依据的比例尺）
- [ ] 图中不出现材料中不存在的通道名/浓度/时间点/单位
- [ ] panel 字母、图例、标题、比例尺标注等必要图面元素齐全
- [ ] provenance/evidence_map 每条可定位到来源（locator + quote）

**使用增益（25）**
- [ ] 改 `figure_spec.json` 后重跑 `render` 能重绘
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] `change_log` 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 像素尺寸→比例尺的推导方法可说明（figure-grammar.md §2）
- [ ] 图例与 channel 查表同源，数据表驱动重绘
- [ ] `validate` 真实运行并拦截缺 locator/quote 的证据

**可靠体验（10）**
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 同输入两次运行，确定性内容逐字节一致（selftest.py 验证）
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 比例尺规范/配色表/布局预设/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 4. 确定性自检方法

```bash
python -B scripts/main.py extract --input /input --out /app/output --work /app/work
python -B scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg
python -B scripts/main.py merge --result /app/output/result.json \
  --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json \
  --output-dir /app/output --work /app/work
sha256sum /app/output/figure.svg /app/work/figure_spec.json   # 两次运行必须一致
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

全量自检：`python -B scripts/selftest.py`，退出码 0 为通过（覆盖正常、确定性、
空输入、坏 JSON、缺像素尺寸、缺渲染器六类场景）。
