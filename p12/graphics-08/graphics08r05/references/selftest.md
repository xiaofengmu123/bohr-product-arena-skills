# 本地冒烟与提交前清理（errorbar-sample-counter）

> 目的：在提交前确认「可编辑源 + 真实导出件 + 误差线/样本计数溯源 + 契约回填」四件事在
> 评测目录语义下成立。`$PKG` 指包根目录，`$CASE` 指最小案例目录（`case.json` + `task.md` + 数据材料）。

## 1. 一键自检

```bash
python -B scripts/selftest.py     # 退出码 0 为通过
```

脚本在临时目录生成合成案例（含 `output_contract` 与 `data.csv`），覆盖主路径、兜底、
空输入、坏 JSON、两次运行一致性五项，共 24 项检查；不会污染包内文件。

## 2. 主路径手工冒烟

```bash
python scripts/main.py --help                          # 退出码 0
python scripts/main.py init  --input $CASE --work $WORK --output $OUT
# 断言：OUT/result.json 存在、可解析、契约键齐全；status=partial
python scripts/main.py show  --input $CASE --work $WORK --max-chars 6000
# 人工读材料后写 $WORK/draft.json（可从 work/draft.skeleton.json 起步）
python scripts/main.py check --input $CASE --work $WORK
# 断言：check_report.json fail=0；分组 id 唯一、error≥0、n 为正整数、quote 命中
python scripts/main.py build --input $CASE --work $WORK --output $OUT
# 断言：figure.svg/png/pdf 存在且非空；契约键零缺失；compliance_checks 无 fail
python scripts/main.py selfcheck --input $CASE --work $WORK --output $OUT
```

## 3. 产物真实性手工检查

| 检查 | 做法 | 通过标准 |
|---|---|---|
| SVG | 文本打开 | 有 XML 头、`<text>`、5 个 `layer-*`、`errbar-*`、`nlabel-*` |
| SVG ↔ content_map | 比对 id | 每个 content_map id 都能在 SVG 找到 |
| PNG | 任意看图器打开 | 图像非空白、IHDR 尺寸与声明一致 |
| PDF | 任意 PDF 阅读器打开 | 能打开、页数与声明一致 |
| 两次运行 | 同输入跑两遍比对哈希 | SVG/PNG/PDF 逐字节一致（时间只进 runtime） |

## 4. 兜底场景（必须逐个过）

| 场景 | 操作 | 期望 |
|---|---|---|
| 不写工作稿 | init 后直接 build | exit 0；result.json 合法；占位图；`status=partial`；exceptions 说明 |
| 空输入目录 | 对空目录 build | exit 0；`status=input_error`/`partial`；契约键齐全 |
| 坏 JSON | `case.json` 写 `{` 截断 | exit 0；`errors` 记录；result.json 合法 |
| 坏工作稿 | `draft.json` 写截断或空对象 | check 报 FAIL；build 仍产出占位交付，exit 0 |

## 5. 提交前清理

- 删除 `__pycache__/`、`*.pyc`、临时 draft、本地输出、`smoke/`。
- `python -B -c "import ast; [ast.parse(open(p, encoding='utf-8').read()) for p in ['scripts/core.py','scripts/main.py','scripts/selftest.py']]; print('ok')"` 通过。
- 包内不得出现本机绝对路径、内部标识、正式案例答案。
- 确认 `exceptions` 里没有「未处理的失败」，`status` 与实情一致，`change_log` 只含确定性字段。
