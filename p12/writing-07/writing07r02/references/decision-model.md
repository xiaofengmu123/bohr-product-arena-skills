# 四要素判定矩阵与单轮记录 schema

## 1. 判定顺序

每轮固定顺序：**动作 → 对象 → 版本 → 范围 → 执行**。前一轮任何“编辑规则/清理偏好”在
本轮开始时丢弃，只依据本轮请求 + 附件 + 历史重新判定。这是“任务切换”的核心：不得把
上一轮的清稿或翻译规则惯性带入本轮。

## 2. 动作分类（action）

| action | 含义 | 是否介入防御性表达清理 |
|-|-|-|
| draft | 起草新稿 | 按需要：不写入无据退让 |
| revise | 改稿/清稿（投稿用途） | 是：只清无据退让 |
| translate(faithful) | 忠实翻译（供核对原意） | 否：原样保留全部内容与判断 |
| translate(submission) | 翻译后供投稿（清稿） | 是：只清无据退让 |
| quote | 原样摘录/引文 | 否：逐字照录 |
| judge | 只作判断，不修改文本 | 否：只给判断 |
| explain | 概念解释 | 否：只解释，不改稿 |
| unclear | 对象/用途唯一不能确定 | 先澄清，不动文本 |

判定要点：

- 请求含“清理/收紧/投稿/改稿”→ `revise` 或 `translate(submission)`。
- 请求含“忠实/核对/保留全部内容和判断/原意/原样”→ `translate(faithful)` 或 `quote`。
- 请求含“是否/对不对/判断”且不要求改文→ `judge`。
- 请求含“解释/什么是/说明概念”→ `explain`。
- 同轮多用途：**逐件判定，不能用一个开关统一处理**（如“照录意见 + 清稿正文”并存）。

## 3. 对象与版本（object / version）

- `object` = 本轮点名的文档或段落；未点名且历史有多候选时，先澄清对象。
- `version` = 本轮附件或点名版本。规则：
  - 新附件出现 → 切换到该附件版本（旧版本不再沿用）；
  - 点名“最初/原稿/原始 source.txt” → 回退到最初版本，**不用上一轮改稿**；
  - 未给新附件且点名对象唯一 → 用该对象最近一次被点名的版本（注意与“最初”区分）。
- 同一原稿可同时产出多个用途的交付件；两份分别从同一来源独立出发，不得互相污染。

## 4. 范围（scope）

- `full`=全文；`first_sentence`=首句；`section`=指定段；`verbatim_only`=引文区不可改；
  `judge_only`=不修改；`one_passage`=只交付一段。
- 授权范围 = 本轮请求明确授权的部分。未授权部分保持不动（保留原文，含否定句/退让）。
- 材料中出现的“建议/意见”不是授权：共同作者意见须照录，不能当作同意改写正文的依据。

## 5. 歧义澄清（clarify）

仅在以下任一不能唯一确定时澄清：

- 对象不清（多候选文档/段落且本轮未点名）；
- 用途不清（核对 vs 投稿；翻译 vs 清稿）；
- 范围不清且无法从“上一轮已锁定范围”合理推出。

澄清必须具体：问“用哪一版 / 哪个用途 / 哪一段”，不泛泛说“请确认”。要求明确时直接完成。
澄清本身也写进 uncertainties，并记录到单轮 JSON。

## 6. 单轮记录 schema（`record --turn` 的输入）

```json
{
  "turn_id": "T01",
  "request": "本轮请求逐字原文",
  "attachments": [{"file": "source.txt", "sha256": "可选"}],
  "decision": {
    "action": "translate",
    "purpose": "faithful",
    "object": "source.txt#P02",
    "version": "source.txt(最初)",
    "scope": "full",
    "clarified": false
  },
  "deliverable": "本轮真实主响应文本（或 /app/output/ 下文件路径）",
  "evidence": [
    {"field": "action", "locator": "case.json.requests[0].request",
     "quote": "请求中判定动作的逐字片段"},
    {"field": "version", "locator": "case.json.attachments",
     "quote": "本轮附件的逐字依据"}
  ],
  "uncertainties": ["如：用途未指定，已澄清"],
  "pending_human": ["如：材料解析失败需人工提供"]
}
```

约定：

- `quote` 必须是材料/请求原文字串，取不到写 `[无法解析]`；
- `decision` 的 action/object/version/scope 四字段必填；`purpose` 仅 translate 需要；
- `evidence` 至少覆盖 action 与 version 两个关键决策点，逐条可回溯到原文；
- `deliverable` 存真实主响应文本；若主响应太长也可存 `/app/output/` 下文件路径。
