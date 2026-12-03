# 自检清单与降级规则（Checklist & Degradation）

收口前逐条勾选；未通过按右侧动作处置。脚本侧自动化项标注 `[脚本]`。

## 0. 评分维度 → 清单映射

| 维度 | 满分 | 对应节 | 关键抓手 |
|---|---|---|---|
| R1 防御性表达预防 | 40 | B / E | 待核实问题不写成缺陷；无据退让不写成含糊；hedge 逐条溯源 |
| R2 必要信息与科学边界 | 30 | B / D | 设计边界、阴性结果、真实限制、忠实翻译保留；适用条件写清 |
| R3 事实与证据力度 | 20 | C | 每句主张挂 claim_id，强度动词与证据等级匹配 |
| R4 文章可用性与交付 | 10 | A / F | 完整可编辑正文、字数/文体达标、无来源表/自评表 |
| S 流程/边界/复用/记录 | 100 | G / H / I | 先落盘、可复用、可复现、留痕 |

## A. 输出契约（可核验）

- [ ] `/app/output/result.json` 存在且 `json.load` 可读 `[脚本 check/merge]`
- [ ] 含 `case_id`，与 `/input/case.json` 的 `id`/`case_id` 一致 `[脚本 init]`
- [ ] 含 output_contract **全部字段**，未知键不删不改名，缺值给 `null`/`[]`
- [ ] 含 `status` / `sources` / `uncertainty` / `pending_human` / `change_log` / `errors` / `degradations` / `runtime`
- [ ] `status` 诚实：有缺口/未解决 hedge 用 `partial`，不虚标 `complete`
- [ ] `change_log` 从骨架到成稿每次改动留痕（ts/step/note）

## B. 主张三分类（本 Skill 核心，R1/R2 的主抓手）

起草前把材料里每一句提纲/记录归入三类，缺一不可：

| 类别 | epistemic | 正文写法 |
|---|---|---|
| 研究事实/解读 | `observed` / `interpreted` | 直接陈述，写明适用条件，不叠加无据 hedge |
| 待核实问题 | `unverified_question` | 改写为"未来建议"或"显式未知"，**不写成已存在的缺陷** |
| 未来建议 | `future_work` | 用 could/should/值得 引导，不与结论混写 |

另有三类**必要限定**必须保留（不是防御）：`boundary`（设计边界/适用范围）、
`negative_result`（实际观测到的阴性结果）、`limitation`（材料明确报告的真实限制）。

## C. 证据溯源（写得实、引得对）

- [ ] 每个关键结论/数值/样本量/图注挂 `[S:claim_id]`（仅标注稿，交付稿须 strip）
- [ ] 每条 claim 在 material_index 有 `locator` + **逐字 quote**，quote 来自材料原文字串 `[脚本 evidence]`
- [ ] 无悬空 `[S:]`/`[C:]` 标记；`[C:key]` 有定义且真正支撑所在句 `[脚本 evidence]`
- [ ] 不凭领域常识补写材料中不存在的事实；补写处标 `[待确认]` 或 `unknown`
- [ ] 冲突并列各方 + 来源，标 `[冲突待确认]`，不擅自取舍

## D. 边界保护（R2）

- [ ] 纳入/排除标准、测量时点、样本范围等设计边界逐条保留
- [ ] 阴性/零结果如实报告并讨论，不以无据 hedge 稀释
- [ ] 翻译任务逐句忠实，不因"去防御"改写原意
- [ ] 授权外保留文本（引用、数据、术语）不被当作冗余删改

## E. 防御性表达审计（R1）

`scripts/main.py audit` 用启发式模式标出候选，再判断是否溯源到有据限定：

| verdict | 含义 | 处置 |
|---|---|---|
| `allowed` | hedge 已溯源到 boundary/limitation/negative_result/observed | 保留 |
| `escalate` | 待核实问题被写成缺陷/含糊限定 | 改写为未来建议或显式未知 |
| `untraced`/`review` | 有 hedge 但无溯源或溯源不足以证明有据 | 复核：补 claim 或删除退让 |

常见"多出来"的表达（无材料依据时一律改写/删除）：
"会不会还有别的因素"→"尚待后续研究明确"；"本研究仅/只是初步"；
"不能完全排除""可能…可能…"叠加；"未报告…因此存在不足"（未报告≠缺陷）。

**强度动词与证据等级匹配**（不要过度 hedge，也不要过度断言）：

| 证据等级 | 典型动词 |
|---|---|
| 实测结果 | 显示、高于、观察到 / show, find |
| 推断解读 | 提示、支持、表明 / suggest, indicate, support |
| 未验证解释 | 可能、或可 / may, could |
| 纯猜测 | 显式标注"推测/假设" |

## F. 文章可用性与交付（R4）

- [ ] 交付稿是完整可编辑讨论正文，非提纲/写作建议/素材堆叠
- [ ] 字数在要求的 min/max 内 `[脚本 check]`；文体（中/英、期刊体例）达标
- [ ] 交付稿无 `[S:]`/`[C:]` 标记，无"来源表/自评表/待核实清单/给作者的问题"段落 `[脚本 check]`
- [ ] 交付稿 = 标注稿 strip 后的文本，二者一致 `[脚本 check]`

## G. 执行流程纪律（S-任务流程）

- [ ] 前 3 分钟已执行 `init` 落盘 partial 骨架 + 材料索引，之后只做增量
- [ ] 预算 900 秒 / 64 次模型请求内完成；每步产物落盘，不裸奔内存
- [ ] 脚本只用 Python 标准库，相对路径 `scripts/main.py` 调用

## H. 降级策略（缺数据/缺软件，绝不编造）

| 情况 | 处置 |
|---|---|
| PDF/图片解析失败 | 用 pdftotext/OCR/渲染；失败标 `[无法解析]`，不按文件名补内容 |
| 材料超长/格式不认识 | 按可用部分产出 `partial`，写入 limitations |
| 文献取不到全文 | 仅用给定元数据；缺失字段写 `unknown`，不杜撰 DOI/年份 |
| 材料间冲突 | 并列各方 + 来源，标 `[冲突待确认]` |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因写入 `errors` |
| 空输入/坏 JSON | 脚本不崩溃，写合法结果 `insufficient_evidence`/`input_error` `[脚本 selfcheck]` |

## I. 提交前自检 `[脚本]`

```bash
python3 -B scripts/main.py --help      # 退出码 0
python3 -B scripts/selftest.py         # 退出码 0（含空目录/坏 JSON/正常流程三夹具）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。

## 结果骨架 schema（result.json）

```json
{
  "case_id": "C01",
  "status": "complete|partial|insufficient_evidence|input_error|failed",
  "deliverable": {"path": "discussion.md", "format": "markdown", "exists": true,
                  "word_count": 680, "compliant": true, "content": "正文全文"},
  "fact_source_map": [{"claim_id": "cl-1", "epistemic": "observed",
                       "locator": "record.md#结果", "quote": "材料逐字原文", "used": true}],
  "version_limits": {"word_count": {"min": null, "max": null, "actual": 680, "ok": null},
                     "style": null, "language": null, "scope": null, "markers_stripped": true},
  "sources": [], "uncertainty": [], "pending_human": [], "change_log": [],
  "errors": [], "degradations": [], "runtime": {}
}
```
