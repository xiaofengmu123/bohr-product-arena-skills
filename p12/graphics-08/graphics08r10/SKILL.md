---
name: bio-count-errorbar
description: 从生物实验材料（CSV/TSV/JSON/文本/论文 PDF）抽取分组、样本计数、均值/计数与误差（SD/SEM/95%CI），确定性计算统计量并渲染带误差线与 n 标注的分层可编辑 SVG，随后用纯标准库导出矢量 PDF 与 PNG（优先探测 rsvg-convert/inkscape/magick 等外部渲染器，缺失时用内置光栅化兜底），完成证据溯源（locator + 逐字 quote）与 result.json 输出契约自检。适用：菌落/细胞/样本计数、均值±误差柱状图与散点图；不用于机制通路图、显微组图、统计假设检验设计或海报美化。
version: 2.1.0
---

# 生物实验样本计数与误差线（bio-count-errorbar）

## 1. 角色与何时使用

负责「材料 → 测量台账 → 统计量 → 图模型 → 可编辑 SVG → PNG/PDF → result.json」的
完整链路。适用：生物实验的样本计数、菌落/细胞计数、重复测量的均值±误差线柱状图或
散点图。不适用：统计方法选择与假设检验设计、机制通路图、荧光显微组图、海报排版、
论文正文写作。

判定成功只看三条可检验标准，不看美观：① 每个分组、数值、误差与 n 都能追溯到材料
逐字片段（locator + quote）；② 误差类型（SD/SEM/95%CI）与 n 在图面明确标注且与来源
一致，基线从零开始，小 n 时个体数据点可见；③ 同输入两次运行 SVG 字节一致，交付物
同时含可编辑 SVG、真实 PDF 与可打开的 PNG，缺数据/缺软件时如实写入 uncertainty。

## 2. 输入契约

运行时原始输入固定为 `/input/case.json` 与 `/input/task.md`。`case.json` 给出案例标识、
任务说明、材料文件路径与 `output_contract`（dict 或 list 两种形态均可）。材料文件
（CSV/TSV/JSON/文本/论文 PDF）由 case.json 指定或直接放在 `/input/` 下。**必须先读
实际文件内容，禁止凭文件名或领域标签脑补组名、计数、误差、n 或单位。** PDF 用
`pdftotext -layout` 抽文本层，无文本层时标 `ocr_needed`。工作目录 `/app/work/`，最终
产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填 case.json `output_contract` 的全部字段**
（缺失给 `null`/`[]`/`{}`，不改名、不删未知键），并增补标准字段：

```json
{
  "case_id": "unknown",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "editable_source": {"path": "figure.svg", "format": "svg", "editable": true,
                      "layers": ["background","grid","axes","bars","errorbars","annotations","xlabels","legend","title"],
                      "text_count": 0, "sha256": ""},
  "export_artifact": {"png": {"path": "figure.png", "width": 960, "height": 640,
                              "dpi": 96, "engine": "rsvg-convert|stdlib-zlib"},
                      "pdf": {"path": "figure.pdf", "pages": 1, "vector": true,
                              "engine": "stdlib-base14"}},
  "content_map": [{"kind": "group|error_bar|sample_count|data_point",
                    "id": "bar-s1-Control", "label": "Control", "value": 12.5,
                    "error_low": 1.8, "error_high": 1.8, "n": 6, "source": {}}],
  "compliance_checks": [{"id": "", "required": "", "measured": "", "verdict": "pass|fail"}],
  "exceptions": [],
  "evidence_map": [{"id": "ev_001", "claim_kind": "group", "claim": "",
                    "source_ref": "data.csv", "locator": {"file": "data.csv", "row": 2},
                    "quote": "逐字原文", "status": "confirmed", "basis": "text",
                    "maps_to": ["bar-s1-Control"], "notes": ""}],
  "provenance": [{"element": "bar-s1-Control", "kind": "bar", "evidence_id": "ev_001",
                  "source_ref": "data.csv", "mapping": "", "version": "v1", "confirmed": true}],
  "sources": [], "uncertainty": [], "pending_human": [], "errors": [],
  "degradations": [], "change_log": [], "runtime": {}
}
```

字段语义见 `references/figure-grammar.md`；检查清单见 `references/checklist.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → measurements.json + evidence_map.json + figure_model.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_model.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本均从 Skill 根目录用相对路径调用，只用 Python 标准库）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   解析 output_contract 并写回契约键齐全的 partial 骨架；读取失败也先落盘。
2. **抽取**：`python -B scripts/main.py extract ...` 发现材料、解析表格、计算
   n/mean/SD/SEM/95%CI（纯标准库 t 分位数），写 `/app/work/measurements.json`、
   `/app/work/evidence_map.json`、`/app/work/schema_notes.json` 与保守的
   `/app/work/figure_model.json`。随后 Agent 读材料，逐条核对并修正 model。
3. **机械校验**：`python -B scripts/main.py check ...` 校验 model 结构、误差语义、
   quote 是否在材料语料中逐字命中。
4. **渲染**：`python -B scripts/main.py render --model /app/work/figure_model.json --svg /app/output/figure.svg`。
5. **导出与自检**：`python -B scripts/main.py export --svg /app/output/figure.svg ...`；
   再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python -B scripts/main.py merge --result ... --evidence /app/work/evidence_map.json --model /app/work/figure_model.json --work /app/work`，
   回填 content_map/provenance/compliance_checks，置 status。

一键管线（无人工介入基线，selftest 也用它）：`python -B scripts/main.py run --input /input --out /app/output --work /app/work`。

## 5. 证据溯源规范

- `evidence_map` 每条必须含 `locator`（结构化定位：file/row 或 page/anchor）与
  `quote`（逐字原文）；缺任一者 `check`/`validate` 直接报错。
- `status` 六态：`confirmed`（quote 支持）、`computed`（由原始重复测量确定性算出）、
  `inferred`（合理推断，notes 写推理）、`not_reported`（材料未记载，显式负向核验）、
  `conflict`（两来源不一致都记录）、`pending_human`（需人工）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，
  图元与证据可机器复核；`basis="ocr"` 时 sources 标「OCR 识别，需人工复核」。
- 冲突不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→统计→成图→导出」，非套模板插画
- [ ] 每个分组、数值、误差、n、单位与来源一致（SD≠SEM、误差不放大/缩小、上下界不倒置）
- [ ] 图中不出现材料中不存在的组名/计数/误差/n/单位
- [ ] 误差线类型与 n 在图面明确标注，图例与 series 同源且逐项一致
- [ ] 柱状图基线从零开始；小 n 时个体数据点可见；含必要图面元素
- [ ] evidence_map/provenance/content_map 每条可定位到来源、id 均能在 SVG 中找到

**使用增益（25）**
- [ ] 改 figure_model.json 后重跑 render 即重绘（渲染只读 model，不读原始材料）
- [ ] 输出分层可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 测量台账→统计量→图模型的三段式抽取方法可说明（§5 与 figure-grammar.md）
- [ ] 纯标准库计算 n/SD/SEM/95%CI（t 分位数），误差语义由列名判定、不由数值反推
- [ ] 纯标准库导出矢量 PDF 与 PNG 兜底；validate/check 真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 同输入两次运行 SVG/PNG/PDF 字节一致（时间只进 runtime）
- [ ] 缺数据/缺字体/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 配色/误差线/图例/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- **缺误差语义**：表头未注明 SD/SEM/CI → 记 `not_reported` + uncertainty，图中标
  「not stated」，不默认冒充 SEM/SD。
- **缺 n**：材料无样本量 → 不标注 `n=`，写 `not_reported` + uncertainty，绝不臆造 n。
- **缺 PDF 文本层**：pdftotext 失败 → sources/degradations 标「OCR 需人工复核」。
- **缺数值列/空数据**：status=`insufficient_evidence`，limitations 写缺口，不生成空图冒充。
- **缺外部渲染器**：PNG 用内置 zlib 光栅化兜底（粗 5×7 字体），PDF 用内置 base-14
  矢量兜底；records 如实写 engine 与替代原因。
- **非拉丁文本**：SVG 保留完整 Unicode；PDF base-14 字体以 '?' 替换非 Latin-1 字符并
  写 uncertainty，可编辑源 SVG 为准。
- **材料矛盾**：两来源都记录并标 `conflict`；不确定实体标「推测」或画但注明。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充 complete；
  不伪造评测分数与运行结果。

## 8. 脚本与数据模型

- `python -B scripts/main.py scaffold|extract|check|render|export|validate|merge|run ...`
- `python -B scripts/selftest.py`
- 实现：`scripts/main.py`（薄调度层）、`scripts/engine.py`（核心）、`scripts/selftest.py`。
- 中间表示：`measurements.json`（逐行原文台账）→ `figure_model.json`（渲染唯一事实来源）。
  规则见 `references/figure-grammar.md`、`references/checklist.md`。

## 9. 设计取舍（相对通用图形 Skill 的差异）

1. **验证前置**：step 0 即解析 output_contract 并落盘契约键齐全的骨架，任何中途异常
   都留有可解析 result.json；最终 validate 再复检，而非只在收尾校验一次。
2. **测量台账优先**：先落原文台账，再由台账计算统计量；统计量与逐字 quote 同源，
   避免「先画图后补证据」。
3. **零外部依赖导出**：PDF/PNG 均内置标准库实现，外部渲染器只是可选的更高保真通道。
4. **确定性**：业务字段不含墙钟时间与随机量，同输入产物字节一致。
