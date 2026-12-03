# 交付自检清单与降级处理（checklist）

## 1. 提交前必查（逐条勾选）

- [ ] 运行 `python -B scripts/main.py --help` 退出码 0
- [ ] 运行 `python -B scripts/selftest.py` 退出码 0（合成数据，不冒充正式产物）
- [ ] `/app/output/result.json` 存在且含 `case_id`、`status`、全部 output_contract 字段
- [ ] `/app/output/figure.svg` 存在且可被 XML 解析
- [ ] 每条 `evidence_map` 都有 `locator` 与逐字 `quote`
- [ ] 柱高/误差线/n 与材料数值逐项一致（至少人工抽查 3 组）
- [ ] 误差棒类型与表头一致；未注明时图注与 uncertainty 写「not stated」
- [ ] 缺 n 时不写 `n=`；缺误差时不画误差线并写 limitation
- [ ] export 记录里每条 `status` 诚实（缺渲染器时 failed + reason，不伪造 PNG/PDF）

## 2. 快速核对命令

```bash
python -B scripts/main.py autorun --input /input --out /app/output --work /app/work
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

`validate` 返回 `"ok": true` 即通过契约/证据/SVG 三项机检。

## 3. 降级与不确定性的落点

| 情形 | 落点字段 | 动作 |
|-|-|-|
| 误差棒语义未注明 | uncertainty + 图注 | `error_bar.type="not_reported"` 或原始数据记 `inferred` |
| 缺样本量 n | uncertainty + evidence `not_reported` | 不标注 n |
| PDF 无文本层 | degradations + sources 注 OCR | `pdftotext` 失败后标记需人工复核 |
| xlsx/图片材料 | degradations | 标准库不解析 xlsx，图片需 OCR |
| 缺数值列/空数据 | limitations + status=insufficient_evidence | 不生成空图 |
| 渲染器缺失 | export_files status=failed+reason | 保留 SVG；装 rsvg-convert/inkscape 后重跑 |
| 字体缺失 | uncertainty + font_check="none" | 记录替换或缺失，不硬塞 |
| 材料矛盾 | evidence 两条 + status=conflict | 都记录，不选边 |

原则：**所有 limitations/uncertainty/degradations 都要有具体 reason 与 mitigation，
且同步写入 change_log；不得在 result.json 冒充完成，不编造数值、DOI、评测分数。**

## 4. 重复运行一致性

- 渲染参数（字号/颜色/边距/刻度算法）全部确定性，无随机种子依赖。
- 同一 `/input` 两次运行产出的 `figure.svg` 字节级一致。
- 若想验证：`python -B scripts/main.py autorun` 跑两遍后 `git diff` 或对
  `/app/output/figure.svg` 比较 SHA256。
