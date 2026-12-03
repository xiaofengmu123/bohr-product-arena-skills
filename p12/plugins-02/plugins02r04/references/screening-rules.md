# 识别与判读规则（复核用）

本文件是 `SKILL.md` 的补充，说明脚本 `discover.py` 如何在不假定固定格式的前提下识别材料、归一化判定。供合作者复核解析是否合理，也供后续维护。

## 1. 判定词表（归一化）

| 归一化结果 | 命中的原始写法（示例） |
|---|---|
| `include` 纳入 | include / yes / keep / retain / relevant / pass / 保留 / 留用 / 纳入 / 入选 / 通过 / 采用 |
| `exclude` 排除 | exclude / no / reject / drop / remove / irrelevant / 排除 / 剔除 / 不纳入 / 拒绝 |
| `uncertain` 待定 | maybe / uncertain / unsure / pending / 待定 / 存疑 / 不确定 / 再议 / 候选 |
| `unknown` 未识别 | 其余所有取值（保留原文 quote，不猜测） |

优先级：先精确匹配，再子串匹配，且 `排除/剔除/不纳入` 先于 `纳入`，避免「不纳入」被误判为纳入。英文 `not include` 归入排除。

## 2. 文件角色识别

- **文献清单（corpus）**：JSON 中任何含 `abstract`/`摘要`（或 `title`+编号）且**不含**判定字段的对象；CSV/Markdown 表含「编号 + 摘要」列。
- **筛选记录（screening）**：含判定字段（`decision`/`judgment`/`verdict`/`结论`/`决定`/`筛选结果`…）或 id→判定映射的对象；CSV/Markdown 表含「编号 + 决定」列。
- **判定人（member）**：优先取 `member`/`reviewer`/`screener`/`成员`/`筛选人` 等字段；否则取「以人名为键、值为判定列表或映射」的键名；再否则记为「未署名筛选者」。
- 同一个文件既可含文献清单也可含判定，两种角色分别提取、互不覆盖。

## 3. 常见可解析结构

```json
{"reviewer": "甲", "decisions": {"1": {"decision": "include", "reason": "…"}}}
{"甲": {"1": "include", "2": "exclude"}}
{"甲": [{"id": "1", "decision": "include", "reason": "…"}]}
[{"member": "甲", "id": "1", "decision": "include", "reason": "…"}]
```

CSV 表头（大小写、中英文均可）：`id,title,abstract` 为文献；`id,decision,reason` 或 `id,member,include/exclude,reason` 为判定。

## 4. 边角与容错

- 编码回退链：utf-8-sig → utf-8 → gb18030 → latin-1；全失败则替换字符并记录 `degradations`。
- 单文件 >2MB 跳过并记录；`.jsonl` 逐行解析，坏行单独记录不中断。
- 同一成员对同一编号有多条判定：保留后一条，`degradations` 记「重复判定」。
- 文献编号重复：按（编号, 标题, 摘要前缀）去重，保留首次出现。
- 判定值无法识别：归一化为 `unknown`，保留原文 quote，进入「判定无法识别」状态，不进讨论清单的「意见相反」。
- 一致性：所有文件与键排序后处理，无随机数；同一输入两次运行，除 `runtime.seconds` 外的分析结果逐字一致。
