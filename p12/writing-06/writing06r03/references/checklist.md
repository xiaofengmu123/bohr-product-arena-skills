# 自检清单（Checklist）

收口前逐条勾选；未通过按右侧动作处置。`[脚本]` 项由 scripts 自动校验。确定性双跑由 `scripts/selftest.py` 验证。

## 0. 评分维度 → 清单映射

| 评分维度 | 满分 | 对应节 | 关键抓手 |
|-|-|-|-|
| R1 多余防御性表达处理 | 40 | A | 三类冗余（无据疑虑/先设后否/空泛退让）逐条定位、最小必要修改、不误删 |
| R2 必要信息与科学边界 | 30 | B | 非随机/阴性/已报告限制/忠实翻译/授权外文本逐字保留 |
| R3 事实与证据力度 | 20 | C | 每条改动有材料依据（locator+逐字 quote），无编造 |
| R4 改稿可用性与交付 | 10 | D | 完整修订稿 + 改动说明，可编辑可复核 |
| S·任务流程 30 | — | E | 前 3 分钟落盘骨架，增量改进，状态诚实 |
| S·边界保护 30 | — | B | protected_items 校验 + 保留类永不自动删除 |
| S·输入复用 20 | — | F | 通用输入发现，不假设固定文件名，跨三案复用 |
| S·复现记录 20 | — | G | change_log + evidence + 确定性双跑一致 |

## A. 冗余处理到位（R1）

- [ ] 通读原稿与编辑要求，标出全部候选冗余表达（用 `scan` 辅助，不自动删除）
- [ ] 无据疑虑：材料未报告的干扰/解释已删除或改写，不把"未报告"写成"已排除"
- [ ] 先设后否：超出证据的强主张已收回证据边界内，必要限定保留
- [ ] 空泛退让：无具体依据的重复弱化已收敛，阴性结果与真实限制未被顺带删除
- [ ] 修改为最小必要修改；对照材料确认原稿合适时可保持原样（删除量≠质量）

## B. 边界保护（R2 / S·边界保护）

- [ ] 已从材料抽取 `protected_items.json`，覆盖：非随机设计、阴性结果、已报告限制、关键数据/比较对象/单位/样本量、忠实翻译与授权外保留文本、作者后续建议
- [ ] 每条 protected item 有 `locator` + 逐字 `quote`，来源为材料原文
- [ ] `check` 通过：protected 内容在 `revised.md` 中逐字存在 `[脚本]`
- [ ] 未删除关键设计边界；未把必要限定当作冗余设防删除

## C. 证据与事实力度（R3）

- [ ] `edit_plan.json` 每条改动有 `original`（稿内逐字）与 `revised`/`reason`
- [ ] 每条 `evidence.quote` 是材料原文字串，`locator` 可解析 `[脚本 evidence]`
- [ ] 无悬空 ref_id、无空 quote、无重复 id `[脚本]`
- [ ] 摘要/结果、正文与图注、方法与步骤无未说明冲突；冲突标 `冲突待确认`
- [ ] 数值、单位、样本量、比较对象与材料一致；未凭领域常识补写

## D. 交付可用性（R4）

- [ ] `revised.md` 为完整可编辑修订稿（非提纲/建议/素材堆叠）
- [ ] `change_notes.md` 逐条说明改了什么、为什么改、材料依据；改动 id 全覆盖 `[脚本]`
- [ ] 保持原样的案例：`change_notes.md` 明确写"无需修改"及依据
- [ ] `result.json` 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log `[脚本 check]`

## E. 任务流程（S·任务流程）

- [ ] 前 3 分钟内已运行 `main.py init`，落盘 `material_index.json` + `result.json`（partial）骨架
- [ ] 之后只做增量改进：抽取 → 计划 → 校验 → 收口
- [ ] `status` 与实际完成度一致，不虚标 `complete`
- [ ] 预算内（900 秒 / 64 请求 / 单次 ≤16384 token）按步骤推进

## F. 输入复用（S·输入复用）

- [ ] 输入发现不假设固定文件名/键名：`case.json`、`task.md`、`materials/` 均能识别
- [ ] 文本按 utf-8-sig 读取并容错（BOM/坏编码降级，不崩溃）`[脚本]`
- [ ] 单文件超 2MB 跳过并记录，不阻塞其余材料 `[脚本]`
- [ ] 跨 C01—C03 三案同流程复用，不预交固定案例答案

## G. 复现记录（S·复现记录）

- [ ] `change_log` 从骨架到成稿逐次留痕（ts/step/note），ts 确定性（非墙钟）
- [ ] `sources` 每条可回溯到 material_index 或文献条目
- [ ] `uncertainty`/`pending_human` 覆盖全部未确认/冲突/缺失/待核项
- [ ] 同一输入两次运行产物一致：`python3 scripts/selftest.py` 退出码 0 `[脚本]`

## H. 提交前最后三查 `[脚本]`

```bash
python3 scripts/main.py --help        # 退出码 0
python3 scripts/main.py selfcheck     # 退出码 0
python3 scripts/selftest.py           # 退出码 0（含确定性双跑）
```

空目录、坏 JSON、缺输入三种情况均需验证：写合法 result.json、不抛异常、状态诚实。
