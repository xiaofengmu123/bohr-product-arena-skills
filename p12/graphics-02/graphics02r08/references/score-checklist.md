# 评分维度 → 流程 → 自检项 映射表（score-checklist）

本表把五个评分维度逐条落到可执行的流程步骤与可勾选的自检项，是 SKILL.md §自检清单
的展开版。每行自检项都可由 `python -B scripts/selftest.py` 或 `main.py validate` 机械复核。

## 1. 实际效果（40）

| 流程步骤 | 自检项（可勾选） | 验证方式 |
|-|-|-|
| extract → analyze | [ ] 材料→图结构→校正→成图全链路走通，不是套模板 | `main.py run` 退出码 0 |
| analyze | [ ] 每个实体/关系/方向与来源一致（激活≠抑制、上游不倒置） | 看 `arrow_audit` 的 `corrected` 项 |
| analyze | [ ] 图中不出现材料中不存在的实体/关系 | 看 `evidence_map` 每条有 locator+quote |
| analyze | [ ] 图例项、配色与边关系类型逐项一致 | SVG `layer-legend` 与 `RELATION_ZH` 同源 |
| render | [ ] 覆盖实体、关系、方向、图例、标注等图面元素 | SVG 含 node/edge/legend 层 |
| merge | [ ] provenance/evidence_map 每条可定位到来源 | 每条含 locator + quote |

## 2. 使用增益（25）

| 流程步骤 | 自检项 | 验证方式 |
|-|-|-|
| analyze | [ ] 改 `figure_spec.json` 后重跑 `render` 可重绘 | spec 驱动渲染，无硬编码坐标 |
| render | [ ] 输出可编辑 SVG，改标签不整张重画 | SVG 文本为 `<text>`，节点/边分组 |
| 全流程 | [ ] `change_log` 如实记录动作与返工轮次 | result.json `change_log` 非空 |

## 3. 创新增益（15）

| 流程步骤 | 自检项 | 验证方式 |
|-|-|-|
| extract | [ ] 文字→实体/关系清单的抽取方法可说明 | `references/arrow-semantics.md` + `core.py` 的 `VERB_PATTERNS` |
| render | [ ] 图例与边关系同源（改关系即改图例） | legend 由 edges 派生 |
| export→validate | [ ] 导出前合规检查真实运行 | `main.py validate` 有 exit code 与 issues |

## 4. 可靠体验（10）

| 场景 | 自检项 | 验证方式 |
|-|-|-|
| 空输入 | [ ] 不崩溃，产出 `insufficient_evidence`/`partial` 语义 | `selftest.py` 场景 2 |
| 坏 JSON/坏编码 | [ ] 捕获并记录到 `errors`/`degradations`，继续处理 | `selftest.py` 场景 3 |
| 缺渲染器 | [ ] 降级到纯标准库光栅，`export_files` 如实标 tool/font_check | `selftest.py` 场景 1（本机无 rsvg/inkscape） |
| 重复运行 | [ ] 同一输入两次运行结果一致（确定性布局、固定种子） | `core.py` 分层布局确定性排序 + 固定 RNG |
| 缺数据/缺字体 | [ ] 如实标注，不编造基因名/浓度/时间点 | `uncertainty`/`degradations` 显式记录 |

## 5. 生态贡献（10）

| 自检项 | 验证方式 |
|-|-|
| [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全 | SKILL.md 全文 |
| [ ] 箭头语义规范 / 配色预设 / 导出预设可复用 | `references/arrow-semantics.md`、`RELATION_COLOR` |
| [ ] 沉淀可分享的案例与经验，不预写正式答案 | 本包不包含任何正式测试产物 |

## 交付前必跑

```bash
python -B scripts/selftest.py     # 退出码 0 为通过
python -B scripts/main.py --help  # 退出码 0
```
