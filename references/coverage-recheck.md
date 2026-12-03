# 规则覆盖与修改后复查

本页由宿主智能体使用。用户无需填写决策 JSON 或操作独立页面。

报告最前面的“参赛要求总表”按类别各汇总一行，格式要求只占一行，详细条款与证据折叠保留。分类结果取最需处理的状态：不通过优先，其次待核查，全部有通过证据才通过。规则的通过／不通过来自实际检查；其他原文只作为待核查事项，类别名称不参与合规判定。文件格式有效性不能只凭文件名匹配通过；未提取到命名或署名要求时明确说明来源缺口，不编造命名模板或默认匿名政策。

## 覆盖表

`run` 的 `result.json.coverage` 包含所有已读取的通知片段和不可读材料提醒。每行保留 `source`、完整原文、未核对范围与对应规则。状态含：

- `checked` 已检查：有明确范围和真实检查证据，可包含失败项，不等于通过。
- `manual` 待确认：只有部分匹配、尚未解释条件、检查无法完成，或扫描文字未读。
- `uncovered` 未覆盖：通知中的条款尚未关联到检查。
- `excluded` 不适用：有来源和理由说明属于背景介绍，或条件不适用于本次作品。不是随意跳过。

不要只统计正则识别出的条目。你逐段阅读通知，关注封面、匿名、附件目录、变量命名、页数计算和赛道条件；一个段落含多项要求时，保留各项范围。不支持的要求继续标为缺口，不将其改写成较弱的检查。

覆盖决策必须对应当前全部材料的 `document_hashes`，来源是连续逐字引用。直接使用 coverage.items 中的 source，可保留 location。完整示例：

```json
{
  "schema_version": 1,
  "document_hashes": {"从当前result复制全部文档ID": "对应指纹"},
  "items": [{
    "source": {"document_id":"D0001","segment_id":"D0001-S0003","quote":"每个文件大小不超过10MB。"},
    "status":"checked",
    "basis":"mechanical",
    "reason":"本条仅限制文件大小，对应规则已检查本批全部提交文件的字节数。",
    "rule_ids":["实际规则ID"],
    "check_ids":["该规则全部实际检查ID"]
  }]
}
```

不要照抄占位符。mechanical 必须引用已确认、启用规则及其全部 pass/fail 检查结果；有 manual 不能称已完成。局部范围只能覆盖该范围。

对确实不含要求的背景段，可使用 `status:"excluded", basis:"non_requirement"`，配 reason 和 `evidence_refs:[{document_id,segment_id,quote}]`，可引用该背景本身。`basis:"not_applicable"` 还需另外的通知或提交材料说明适用范围，例如当前所选赛道；只引用欲排除的条款不够。

语义覆盖使用 `status:"checked", basis:"semantic", finding_indices:[0]`，配 reason 与完整 source。对应的 review finding 必须引用完整条款范围和提交材料证据。无引用支持时保留待确认；没有发现问题不自动等于已核查全部语义要求。语义决策只在带 `--review` 的 report 阶段使用。

由你写好 `coverage-decisions.json` 后，可在 run 或 report 命令追加：

```text
--coverage-decisions "<work>/coverage-decisions.json"
```

report 会结合当前 review 重新计算覆盖表。错误来源、过期指纹、缺少检查证据会被拒绝。引用校验不证明理由本身的语义正确性；你仍须复核，不能为让表变绿而编造解释。

## 两次检查对照

原文件修改后重新 ingest、核对规则并 run，写入新的工作目录，保留旧结果。然后：

```text
python "<skill_dir>/scripts/preflight.py" compare --before "<work>/before/result.json" --after "<work>/after/result.json" --out "<work>/changes.json" --html "<work>/changes.html"
```

两次已完成语义审查时，可追加 `--before-review` 和 `--after-review` 指向对应 JSON，导入时仍严格验证引用和版本。

明确发生改名时，由你提供 `--file-map "<work>/file-map.json"`，内容如 `{"说明书_草稿.pdf":"A017_作品.pdf"}`。须有实际改名操作或用户说明等依据，不因名称相似就假设同一文件。

对照以规则含义及来源、同一文件对象和实际检查证据配对，不依赖每轮生成的 ID。只有原失败项在同一有效规则下有明确通过证据，才能标为 resolved；persistent 为仍存在，new 为新增，uncertain 为无法判断。

以下保留无法判断：原文件消失或改名关系不明、规则删除或放宽、来源改变、读取失败、页面/段落检查覆盖减少，以及只有旧语义问题没再出现。语义对照保留双方发现，由你复读原文后解释，不能自动从列表消失推出修复。

最终对话先告诉用户还需处理哪些项，再列出本次确实解决的项及依据。对照表的条数是规则与文件对象的组合数，不是原始检查记录数或作品得分。

人工分类结论另写 review.requirement_reviews（见review.md），控制总表的实际通过状态；与本页覆盖决策分开。checked只表示已核查，不表示通过，不能由它自动推导人工结论。
