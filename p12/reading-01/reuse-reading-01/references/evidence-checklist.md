# 证据与自检清单

## 1. 字段四态
每个 output_contract 字段标注：`reported` / `not_reported` / `source_conflict` / `extraction_failed`。
后两者在 uncertainty 里写原因；`not_reported` 写进 `uncertainty.not_reported`。

## 2. 证据卡模板
```json
{"claim_id":"c1","locator":"p3.col2.b12","quote":"原文逐字片段",
 "judgment":"supported|partial|unsupported|contradicted","reason":"一句话理由"}
```
judgment 四级：支持 / 部分支持 / 未支持 / 反驳；“未支持”不等于“被证伪”。

## 3. 状态枚举
- `ok`：全部契约字段有值且证据齐全。
- `partial`：部分完成，缺口已列 limitations/uncertainty。
- `insufficient_evidence`：材料不足，无法完成。
- `input_error`：输入缺失、坏 JSON 或无法解析。

## 4. 自检命令
```bash
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
python3 -B scripts/layout.py --blocks blocks.jsonl --out structure.json --text-out full_text.md
python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
```
- 空目录、坏 JSON、缺输入三种情况各跑一次，应退出码 0 且结果合法。
- 交付前确认：result.json 合法；每个数值/结论有 locator+quote；未报告与冲突如实标注。

## 5. 不编造红线
- 不编造评测分数、运行日志、DOI、数值；缺软件或缺数据写 limitations。
- 示意输出必须标注“示例”，不冒充正式案例结果。
