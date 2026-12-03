# 输出契约与自检清单

`/app/output/result.json` 是唯一被官方 Harness 复核的结果文件。任何阶段先落盘
一版合法 partial 结果，再增量改进；绝不静默省略字段，也不伪造产物。

## 1. result.json 必须字段

- `case_id`：来自 `/input/case.json` 的 `case_id`/`id`/`task_id`，缺失填 `unknown`。
- `status`：`complete | partial | insufficient_evidence | failed`，按真实完成度取值。
- `outputs`：主产物清单（`figures` 数组 + `script` + `spec` + `plot_data`）。
- `sources`：每个数据文件的路径、角色（detail/summary）、用途、解析说明。
- `uncertainty`：材料/单位/方向/渲染等不确定项，逐条含 reason/impact/mitigation。
- `pending_human` / `errors` / `degradations`：需要人工、失败、降级，各空数组也要写明。
- `change_log`：每条含 ISO8601 时间、动作、说明；如实记录人工修改量与返工轮次。
- `runtime`：开始时间与 case.json 的键清单。
- **output_contract 全部键**：从 case.json 递归回填，缺值给类型化空结构
  （array→[]、object→{}、string/number→null），不改名、不删未知键。

## 2. 评分维度 → 流程与自检项映射

### 实际效果（内容与科学准确性）
- [ ] 数据→曲线映射正确：充/放不颠倒、电压窗口为实测范围、容量单位与表头一致
- [ ] 循环号升序、整数；库仑效率用右轴；图例与数据表分类逐项一致
- [ ] 图中不出现数据中不存在的数值、单位、循环号
- [ ] 充放电曲线 + 循环性能两类图至少各产出其一（视材料而定）
- [ ] 每个 `sources` 条目都能指回 `/input` 下真实文件

### 使用增益（复用与可编辑性）
- [ ] 改数据后重跑 `discover→generate→render` 可重绘，无需改绘图脚本
- [ ] 输出可编辑 SVG + 可嵌入 PDF + 高清 PNG；`plot_figures.py` 可单独复现
- [ ] `change_log` 如实记录人工修改量与返工轮次

### 创新增益（方法可说明）
- [ ] 表驱动列角色归一化（中英文同义映射表见 battery-plot-spec.md）可复现
- [ ] `figure_spec.json → plot_data.json → 渲染` 三段分离，数据与版式解耦
- [ ] `validate` 真实运行：校验契约字段、PNG/PDF 魔数、SVG 可解析

### 可靠体验
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 空输入/坏 JSON/缺 matplotlib 时退出码 0 且结果诚实（selftest 覆盖三类）
- [ ] 重复运行结果一致（固定调色板、确定性布局、不依赖随机数）

### 生态贡献
- [ ] 说明、依赖、路径、边界与维护信息齐全（见 SKILL.md）
- [ ] 绘图规范、列映射表、导出预设可复用（见 battery-plot-spec.md）
- [ ] 沉淀经验但不预写正式答案

## 3. 交付前必跑

```bash
python -B scripts/selftest.py          # 退出码 0 为通过
python -B scripts/main.py --help       # 退出码 0
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

三条命令任一非 0，先修复再提交。
