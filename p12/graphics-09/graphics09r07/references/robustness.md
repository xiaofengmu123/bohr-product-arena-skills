# 健壮性策略（变体 #鲁棒性）

本版明确以「优雅降级、绝不崩溃、绝不编造」为第一优先级。所有脚本入口
`main.py` 对受控降级返回退出码 0，仅在未预期异常时返回 1 并尽力补写最小合法
`result.json`。

## 降级矩阵

| 场景 | 行为 | 退出码 | result.json 状态 |
|---|---|---|---|
| 空输入目录 | 正常结束，写合法骨架 | 0 | `insufficient_evidence` + uncertainty |
| 缺 case.json / task.md | 继续处理其余材料，`case_id=unknown` | 0 | `partial` + uncertainty |
| 坏 JSON / 坏编码 | 记录到 `errors`，不抛异常 | 0 | `partial` + errors |
| 缺参数 | 缺省指向 `/input`、`/app/output`、`/app/work` | 0 | 正常 |
| 未知子命令 | 打印帮助 | 0 | 不产生输出 |
| 单文件超限 | 跳过该文件，写 `degradations` | 0 | `partial` + degradations |
| 图像无法识别 | `format=unknown`，如实标注 | 0 | `partial` + uncertainty |
| PDF 无文本层 | 提示 `pdftoppm` 栅格化 | 0 | `partial` + uncertainty |
| 缺 SVG 渲染器 | 保留 SVG，`export_files` 记 `failed+reason` | 0 | `partial` + uncertainty |
| 写盘失败 | 记录错误，改用最小合法产物 | 0/1 | `partial`/`input_error` |
| 标定残差 > 6 px | 写 uncertainty 说明原因，不隐藏 | 0 | `partial` |
| 未预期异常 | 尽力补写骨架后返回 1 | 1 | `input_error` |

## 体积护栏

- 文本文件（case.json/task.md/数据表）：上限 **2 MB**，超限跳过。
- 图像/PDF：上限 **200 MB**，超限跳过。
- 超限一律写入 `degradations`，绝不静默忽略。

## 读写安全

- JSON 一律按 `utf-8-sig` 读取并 `errors="replace"`，兼容 BOM 与坏编码。
- 所有写盘走「临时文件 + `os.replace`」，进程中断不留下半截产物。
- 渲染结果确定性：同一 `figure_model.json` 重复渲染逐字节一致，无随机数、
  无时间戳写入 SVG 正文（时间仅入 `change_log`/`runtime`）。
- 图片元数据用手写解析器（PNG/JPEG/GIF/BMP/WebP），不依赖 PIL 等第三方库。

## 诚实标注原则

- 材料中不存在的名称、浓度、时间点、单位一律不出现。
- 不确定的点标 `origin=derived`，证据标 `inferred`/`pending_human`。
- 冲突信息不隐藏：两个来源不一致时都记录并标 `conflict`。
- 缺渲染器时绝不伪造 PNG/PDF，`export_files` 记 `failed+reason`。
- 所有 limitations 同时写入 `uncertainty` 与 `change_log`，不在 result.json 冒充完成。
