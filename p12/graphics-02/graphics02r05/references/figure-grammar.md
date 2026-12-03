# 关系图语法与箭头语义（figure-grammar）

本文件定义「关系图的箭头校正与版面重排」的图面语法。渲染器、回读核对器与
Skill 文档共用这一套约定，保证「改数据可重绘、改方向必被抓」。

## 1. 关系类型与视觉编码

关系类型由**语句语义**决定，不由布局位置决定。`from`/`to` 编码语义主体/客体，
几何方向由渲染器从语义推导，回读核对器再独立核验几何。

| type | 语义 | 线条 | 箭头 marker | 颜色 |
|-|-|-|-|-|
| activates | 激活 / 促进 / 上调 | 实线 | 三角 `arr-act` | 绿 `#1a7f37` |
| inhibits | 抑制 / 阻断 / 下调 | 实线 | 钝端杠 `arr-inh` | 红 `#c62828` |
| indirect | 间接 / via 链拆不开 | 虚线 `6,4` | 空心三角 `arr-ind` | 灰 `#6a6a6a` |
| precedes | 时序（先…后…） | 实线 | 实心三角 `arr-pre` | 蓝 `#1565c0` |
| binds | 结合 / 相互作用 | 点线 `2,3` | 无 | 灰 |
| contains | 包含（complex 由…组成） | 点线 `3,3` | 无 | 灰 |
| parallels | 并列 | 点线 `2,4` | 无 | 灰 |
| unknown | 方向未明 | 虚线 `6,4` | 空心三角 + `?` | 浅灰 |

**方向编码**：`direction` 取 `A_to_B`（from→to）、`B_to_A`（to→from）、
`bidirectional`（双向）、`unknown`（未明）。`unknown` 必须画成虚线 + `?`，
**绝不靠合理性猜方向**。

## 2. 图层与可溯源属性

渲染出的 SVG 固定分四层，每层可独立选中编辑：

- `id="edges"`：边（path），先画，箭头指向节点边框。
- `id="nodes"`：节点组（rect + text），后画，白底覆盖边线端点。
- `id="legend"`：图例，与 `edges` 同源（used_types 集合），改数据自动重绘。
- `id="defs"`：marker 定义。

每个图元带机器可读的溯源属性，图元与证据双向互指：

- 节点：`data-entity-id`、`data-entity-label`、`data-evidence-id`、
  `data-source-ref`、`data-evidence-quote`。
- 边：`data-edge-id`、`data-from`、`data-to`、`data-type`、
  `data-direction`、`data-evidence-id`、`data-source-ref`、
  `data-evidence-quote`。

## 3. 布局规则（确定性、不裁剪）

- 分层：最长路径法（Kahn 拓扑 + 最长路径层号），`A_to_B` 边箭头朝下/右。
- 排序：层内重心法（3 遍），减少交叉。
- 节点尺寸：按标签长度估算，`max(168, min(320, 40 + len*11)) × 56`。
- 内容超宽时**自动加宽画布**并记 `canvas_expanded` 警告，绝不裁剪、绝不压叠。
- 布局是确定性的：同模型两次渲染字节一致（固定层号 + 固定排序）。

## 4. 箭头方向几何核验（防篡改）

回读核对器独立读回 SVG，逐条核验：

1. **尖端落点**：边的终点（marker 尖端）必须比起点更接近 `to` 节点中心，
   起点更接近 `from` 节点中心。手改 `data-from/to` 却不重路由、或渲染反向，
   几何检查立即 fail。
2. **marker 语义**：`type` 与 `marker-end` 必须匹配（三角=激活、杠=抑制、
   空心=间接/未明）。
3. **覆盖**：模型的每个实体/关系都画了，图上没有模型外实体（篡改检测）。
4. **图例覆盖**：每个画出的关系类型都在图例里。

## 5. 箭头校正与版面重排的判定流程

「校正」不是重画，而是**逐条对照后的定点修改**：

1. 读输入 SVG 的图元清单（`discover` 产出 `extraction_report.json`）。
2. 读 ground truth（case.json 的校正指令、或材料文本中的关系陈述）。
3. 逐条判定：原图哪条边方向错、类型错、或缺/多余；每个判断写证据
   （locator + 逐字 quote）。
4. 把**校正后的语义模型**写进 `correction_model.json`，重渲染（不是手补 SVG）。
5. 回读核对通过后导出，每条改动写进 `change_log`。

「版面重排」用同一模型：改布局只改节点坐标，**不改变任何 from/to/type**；
重排后必须重跑几何核验，证明方向与语义未因移动而变。
