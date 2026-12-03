# 约定与 Schema（Conventions）

本文件定义去冗余防御性表达 Skill 的数据契约、改动分类与降级规则。脚本与 SKILL.md 均以本文件为准。

## 1. 产物位置

| 路径 | 用途 |
|-|-|
| `/app/work/material_index.json` | 材料索引（init 产出，确定性） |
| `/app/work/contract_meta.json` | 契约元数据（case_id + output_contract） |
| `/app/work/scan_report.json` | 候选冗余表达扫描报告（scan 产出） |
| `/app/work/protected_items.json` | 必须保留的边界内容（模型写，check 校验） |
| `/app/work/edit_plan.json` | 改动计划（模型写，evidence 校验） |
| `/app/work/evidence_report.json` | 证据校验报告（evidence 产出） |
| `/app/work/check_report.json` | 边界与一致性报告（check 产出） |
| `/app/output/revised.md` | 完整修订稿（主产物，可编辑 Markdown） |
| `/app/output/change_notes.md` | 主要改动说明及材料依据 |
| `/app/output/result.json` | 输出契约 JSON（init 骨架 → merge 收口） |

## 2. result.json Schema

顶层 = `case_id` + output_contract 全部字段 + 固定补充字段。固定字段与契约键重名时以流程实际值为准；契约中非固定键原样回填（缺值给 `null`/`[]`，不改名不删键）。

```json
{
  "case_id": "string",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "result": {"text": "string|null", "path": "revised.md|null"},
  "deliverable": "revised.md|null",
  "evidence": [],           // = edit_plan.edits
  "sources": [],            // 每条 evidence 的 (ref_id, locator, quote, role)
  "uncertainties": [],      // 未解决校验项
  "uncertainty": {"count": 0, "summary": []},
  "pending_human": [],      // 需人工确认项
  "change_log": [],         // ts/step/note，ts 确定性（非墙钟）
  "version_limits": [],
  "errors": [],
  "degradations": []
}
```

`status` 规则：`complete` 仅在 evidence/check 双通过、`revised.md` 与 `change_notes.md` 齐备、无未解决 uncertainty 时给出；否则 `partial`。空输入为 `insufficient_evidence`，坏 JSON 为 `input_error`。

## 3. material_index.json Schema

```json
{
  "case_id": "...",
  "input_dir": "/input",
  "case_file": "case.json",
  "task_file": "task.md",
  "output_contract": {},
  "materials": [
    {
      "ref_id": "m<sha12>",
      "file": "materials/record.md",   // 相对 input_dir
      "kind": "record|draft|requirements|other",
      "skipped": false, "reason": null,
      "chars": 1234, "lines": 40, "sha256": "...",
      "preview": "前 400 字符预览"
    }
  ],
  "conflicts": [], "gaps": []
}
```

## 4. 改动分类（Edit Taxonomy）

处理目标分"删/改"与"保留"两类；**保留类永不自动删除**。

### 4.1 冗余防御性表达（可删/可改，需证据）

| kind | 含义 | 判定依据 |
|-|-|-|
| `unfounded_doubt` | 无据疑虑：材料未报告的干扰/解释却提示读者存疑 | 材料未提及该干扰因素，或明确报告已控制 |
| `setup_then_deny` | 先设立再否认：先扩大到"所有情况适用"再郑重否认 | 原文同时含强主张 + 反向否认，且强主张超出材料证据 |
| `vague_hedge` | 空泛退让：反复削弱已有发现的套话 | "may possibly""further research is needed"等无具体依据的弱化 |

### 4.2 必要信息与科学边界（必须保留，逐字不删）

| kind | 含义 |
|-|-|
| `negative_result` | 阴性/无差异/无关联结果 |
| `design_limit` | 非随机、观察性、单中心、小样本等真实设计限制 |
| `reported_limitation` | 研究明确报告的限制 |
| `key_finding` | 关键数据、比较对象、单位、样本量 |
| `out_of_scope` | 忠实翻译、授权外保留文本、作者后续建议 |

**判定原则**：删"无据疑虑"，留"有据限定"。同一句子若同时含必要限定与冗余退让，只删冗余部分、保留限定短语，并记录改动边界。

## 5. edit_plan.json Schema

```json
{
  "edits": [
    {
      "id": "e<sha12>",
      "kind": "unfounded_doubt",
      "action": "remove | replace | keep",
      "locator": "para2.sent1",
      "original": "原稿逐字片段",
      "revised": "替换后文本（remove 可为空）",
      "reason": "改动依据说明",
      "evidence": [
        {"ref_id": "m<sha12>", "locator": "L4", "quote": "材料逐字片段", "role": "supports_removal | supports_keep"}
      ]
    }
  ]
}
```

- `id`：由 `stable_id("e", kind, locator, original)` 生成，同一输入两次运行一致。
- `evidence.quote`：必须是材料原文字串（空白归一/NFKC 后逐字命中），`locator` 形如 `L12-15`。
- 对"保持原样"的案例：`edits` 可为空数组，`change_notes.md` 写明"无需修改"及理由。

## 6. protected_items.json Schema

```json
{
  "items": [
    {"id": "p<sha12>", "kind": "negative_result", "locator": "para5.sent1",
     "quote": "必须逐字保留的片段"}
  ]
}
```

`check` 逐一验证 `quote` 仍在 `revised.md` 中；缺失即判定"边界被破坏"，状态降为 partial。

## 7. 确定性约定

1. 遍历目录、排序、ID、时间戳全部固定；`change_log.ts` 取材料内时间戳或 `RUNTIME_TS`，缺省 `"0"`，**不用墙钟**。
2. 产物内不写外部绝对路径（材料路径相对 `input_dir` 记录）。
3. 同一输入、同一参数两次运行产物语义一致（`selftest.py` 自动验证）。

## 8. 降级规则

| 情况 | 处置 |
|-|-|
| 材料缺失/全部跳过 | `status=insufficient_evidence`，列 `degradations` |
| case.json 坏 JSON/坏编码 | `status=input_error`，错误进 `errors`，不崩溃 |
| 材料超 2MB / 无法读取 | 跳过并记录，其余材料继续 |
| 无法定位逐字 quote | `evidence` 记为 violation，`status=partial`，不硬填 |
| 缺软件（无 OCR/PDF） | 该材料标 `无法解析`，写入 `pending_human`，不凭文件名补写 |
| 材料冲突 | 并列各方 + 来源，标 `冲突待确认`，写入 `uncertainties` |
| 脚本失败 | 保留已落盘骨架，手工补字段，如实记录到 `errors` |
