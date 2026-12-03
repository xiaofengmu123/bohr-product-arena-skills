# 公式解析与确定性自检细则

本文件是 `scripts/selftest.py` 之外的人工核对清单与约定。交付前逐条过一遍，机器能查的用脚本查，机器查不了的逐条勾选。

## 1. 交付前必跑

```bash
python3 -B scripts/bootstrap.py --help        # 退出码 0
python3 -B scripts/main.py --help             # 退出码 0
python3 -B scripts/selftest.py --help         # 退出码 0
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
python3 -B scripts/main.py     --input /input --output /app/output --work /app/work
python3 -B scripts/selftest.py --input /input --output /app/output --work /app/work
```

`selftest.py` 退出码 0 才允许定稿；非 0 先修再跑。

## 2. 逐条自检清单（对应评分维度）

### 实际效果（40 分）

- [ ] 每个声明的公式都有 LaTeX（或等价结构化表达），不只贴一段孤立的 LaTeX；
- [ ] LaTeX 与原文符号、上下标、括号层级、希腊字母、单位一一对应，不错位、不合并、不丢项；
- [ ] `structure.json` 中该公式的 `has_fraction / has_script / has_root / has_accent / has_matrix / has_fence / max_depth` 与人工核对一致；
- [ ] 每个变量都有「原文定义 / 上下文推断 / 常识补充」三态标注，并给首次定义位置；
- [ ] 推导步骤标明假设、近似与边界条件，并写清跨公式引用依赖；
- [ ] 可计算的公式给出代入数值、中间值、成立范围与结论；
- [ ] 每个符号定义、每步推导、每次代入都能按 locator + quote 复跑。

### 使用增益（25 分）

- [ ] 同一案例，加载本 Skill 后变量定义不再按常识猜测，而是回原文定位；
- [ ] 重复代入与手工比对由 `structure.json` 符号清单 + 数值清单承载，减少返工；
- [ ] 增益可验证：`selftest.py` 的 quote 命中与 content_hash 一致性可作为对照记录。

### 创新增益（15 分）

- [ ] 确定性的 MathML→LaTeX 结构转换是脚本化、可复跑的（非一次性手工转录）；
- [ ] 符号约束策略（brace_balance、max_depth、符号集合）能暴露常见错位/丢项；
- [ ] 同输入两次运行 result.json 字节级一致（可证明的创新点）。

### 可靠体验（10 分）

- [ ] Agent 能按 SKILL.md 直接触发，脚本相对路径可执行；
- [ ] 空输入、坏 JSON、缺输入三种情况各跑一次，均退出码 0 且写合法结果；
- [ ] 图像模糊、公式截断、符号歧义、单位缺失、代入无解、权限不足均有处置路径。

### 生态贡献（10 分）

- [ ] SKILL.md 写明用途、输入输出、调用、依赖、限制与维护信息；
- [ ] `scripts/` 与 `references/` 可被他人复用，不依赖未说明的个人文件；
- [ ] 附最小调用示例（示意输出须标明为示例）。

## 3. 符号与定位约定

- locator 格式：`<relpath>:L<line>`（XML 公式）或 `p<page>.col<col>`（PDF 版面）；优先记录首次定义位置。
- quote 必须逐字来自材料，不得改写、不得拼接多段；无法定位写 `not_reported`。
- 冲突信息两项都记录并标 `source_conflict`，不静默择一。
- 单位缺失不补默认单位；取值范围缺失写 `not_reported`，不按常识填 0 或任意区间。

## 4. 确定性约定

- 全流程：排序遍历、`sort_keys=True`、`ensure_ascii=False`、LF 换行、无随机成分。
- result.json 不含墙钟时间；`change_log` 用 `seq` 严格递增，不用 `at`/`timestamp`。
- 输入摘要写 `runtime.content_hash`；`selftest.py` 重算比对，不一致判失败。
- 写盘先写 `*.tmp` 再原子替换，中途异常不留空产物。

## 5. 常见失败与处置

| 现象 | 处置 |
|---|---|
| 材料缺失 / 无公式表示（如某案例只有文本快照） | `status=insufficient_evidence` 或 `partial`，`uncertainty.not_reported` 列缺口，不反推公式、不填 0 |
| 坏 JSON / 坏编码 | 记 `errors`/`degradations`，继续处理其余材料 |
| 单文件 >2MB | 跳过并记 `runtime.skipped_files` |
| 加密 PDF / 无文字层扫描件 | `limitations` 标 `encrypted`/`scanned`，转 OCR 或标人工接管 |
| 缺 OCR / 编译工具 | `limitations` 标 `missing_software`，用可用部分，诚实降级 `partial` |
| 写盘失败 | 降级为最小合法产物（至少 case_id + status + limitations） |
