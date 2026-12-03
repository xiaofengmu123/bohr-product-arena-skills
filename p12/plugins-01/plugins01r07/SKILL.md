---
name: personal-research-plugin-builder
description: >-
  把"个人科研流程中一个具体环节"做成可复核、可复现的插件：发现输入材料、抽取逐字证据、
  撰写插件方案与自评、回填输出契约并落盘 /app/output/result.json。用于「个人科研插件 /
  改进自己的工作流」一类任务；输入不足时如实标 insufficient_evidence，绝不编造结论或分数。
version: 1.0.0
---

# 个人科研插件构建 Skill

## 1. 角色与何时使用

本 Skill 让 Agent 完成一项科研任务：从给定材料中识别一个"值得改进的科研环节"，把它设计成
可在 DSH 中反复调用的插件，并用材料证据证明其价值与可靠性。何时使用：输入是 `/input/case.json`
与 `/input/task.md`，且任务要求产出插件方案、证据映射与自评，并按契约写 `/app/output/result.json`。

不适用：一次性脚本、纯聊天问答、没有材料却要求产出结论的场景。

## 2. 输入契约（先发现，再假设）

- 运行时固定输入目录为 `/input`，产物目录为 `/app/output`，工作目录为 `/app/work`。
- 不假设文件名/键名：脚本会扫描 `case.json`、`task.md`、`materials/`、`notes.md` 等全部可读文件；
  浅层递归一层，单文件超过 2MB 跳过并记入 `degradations`。
- 文本按 `utf-8-sig → utf-8 → gbk(replace) → latin-1(replace)` 降级解码；坏 JSON（BOM、注释、
  尾随逗号）容忍；失败不崩溃，记入 `errors/degradations`。
- 若 `case.json` 含 `output_contract`（或 `outputContract`/`contract`），其全部键必须**原样回填**
  到 `result.json`，缺值给 `null`/`[]`，不改名、不删未知键。

## 3. 输出契约

必须产出 `/app/output/result.json`，至少含：

- `case_id`：来自 `case.json` 的 `id/case_id/challenge_id`，否则由 `task.md` 内容哈希派生 `derived-*`；
- 题目 `output_contract` 的全部字段（缺省时用 `deliverables/evidence_map/self_assessment` 三键）；
- `status` ∈ `ok | partial | insufficient_evidence | input_error`，必须诚实；
- `sources`、`uncertainty`、`change_log`、`pending_human`、`errors`、`degradations`、`limitations`、`runtime`；
- `artifacts`：主产物相对路径；`scoring`：六个评分维度的结论、证据定位器与置信度。

主产物（真实写盘）：`proposal.md`（插件方案）、`evidence_map.json`（每条含 `locator` + 逐字 `quote`
+ `verified`）、`self_assessment.md`（六维自评）。证据冲突不隐藏，并列记录并标 `source_conflict`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

**阶段 0（0–3 分钟）先落盘骨架。** 立即执行：

```bash
python3 scripts/main.py --mode scaffold
```

写入 `/app/output/result.json`（`status=partial`）与 `/app/work/meta.json`。此后任何异常都不会留下
不完整产物；后续只做增量改进。

**阶段 1（3–6 分钟）抽取证据。** 执行 `python3 scripts/main.py --mode extract`，产出
`/app/work/evidence_candidates.json`（段落级逐字候选）；Agent 通读材料，确认真实困难与改进环节。

**阶段 2（6–12 分钟）写草稿。** Agent 用材料证据撰写 `/app/work/proposal.md`、
`/app/work/self_assessment.md`、`/app/work/evidence_map.json`（选相关性高的候选，补 `locator`+`quote`）、
`/app/work/scoring.json`（六维 `claim/evidence_locators/confidence`）。禁止编造引用、DOI、数值、分数。

**阶段 3（12–14 分钟）合并与校验。** 执行 `python3 scripts/main.py --mode finalize`：逐字校验证据
能否回源、合并草稿、写最终产物并判定 `status`。证据 quote 无法回源时标 `verified=false` 并记入
`uncertainty/degradations`，不静默丢弃。

**阶段 4（14–15 分钟）自检。** 执行 `python3 scripts/main.py --mode verify`，对照第 5 节清单逐条
确认，修正后重新 `finalize`。每次模型请求优先用于：读材料 > 选证据 > 写草稿 > 修正，避免重复读同一文件。

## 5. 自检清单（对应评分维度）

- [ ] 真实困难：`proposal.md` 明确"研究什么、原做法卡在哪、对后续研究影响"，并回指材料证据。
- [ ] 开发理由：说明哪一步值得改进、所选形式（Skill/Agent/工作台）为何适合。
- [ ] 新增能力：列出可在 DSH 中完成的具体科研操作，评委能核对处理了什么、产出了什么。
- [ ] 结果可靠：`evidence_map.json` 每条 `verified=true`，quote 逐字可回源；换材料仍能复现（脚本确定性）。
- [ ] 实际使用：指明产物用于自己研究的哪一步；无真实使用证据时如实标 `pending_human`，不冒充。
- [ ] 实际改善：量化或可核实地说明质量/错误/工作量变化；计入准备与复核成本。
- [ ] 契约完整：`verify` 全 PASS；`output_contract` 键全回填；空输入时 `status=insufficient_evidence`。
- [ ] 诚实性：无编造结论/分数/引用；材料不足时写 `not_reported` 或 `pending_human`。

## 6. 降级策略

- 缺数据/缺材料：`status=insufficient_evidence`，在 `pending_human` 列出缺口，不编造内容。
- 缺软件/坏输入：脚本仅用标准库，坏 JSON、坏编码、空目录均退出码 0 并写合法结果，不崩溃。
- 写盘失败：脚本用临时文件 + `os.replace` 原子替换；失败记入 `errors`，保留最小合法 `result.json`。
- 重复运行：`sort_keys=True`、固定排序与 `--seed` 保证除 `runtime` 时间戳外，同一输入两次运行结果一致。
- 证据无法逐字校验：`verified=false` 并记入 `uncertainty`，绝不当作已证实结论。

## 7. 调用方式

```bash
python3 scripts/main.py --help                 # 退出码 0
python3 scripts/main.py --mode full            # 确定性最小运行（scaffold+extract+finalize）
python3 scripts/main.py --mode verify          # 自检，输出 PASS/FAIL
```

参数 `--input/--output/--work` 缺省为 `/input`、`/app/output`、`/app/work`；脚本内均用相对路径引用
`scripts/` 与 `references/`。若环境无 `python3`，用 `python` 替代即可（仅标准库，无需安装依赖）。
详细规则见 `references/checklist.md`。
