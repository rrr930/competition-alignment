# 脚本使用约定

这些脚本由智能体调用，用户只需提供原始材料。`<skill_dir>` 是本技能实际所在目录，`<work>` 是本次独立工作目录。所有生成文件放在 `<work>`，不修改原材料，也不需要常驻服务或端口。

需要 Python 3.10+。先使用宿主已有解释器。统一使用 `python "<skill_dir>/scripts/start.py" --work "<work>" -- <子命令及参数>`，首次自动在 work 下创建独立虚拟环境并按 requirements.txt 安装依赖，之后复用；不要求用户手工装包或激活环境。仅初始化时省略 `--` 和子命令；已有环境可加 `--offline` 验证无需下载。下文 preflight.py 示例表示子命令参数，也可用初始化返回的 python 路径直接执行。网络或权限失败时保留错误，不能运行脚本时仍可使用宿主阅读能力审查，并明确未机器验证的属性。

## 1. 导入

由你生成 `manifest.json`，路径相对 manifest 所在目录解析，也可使用绝对路径：

```json
{"documents":[
  {"path":"inputs/本届通知.pdf","role":"rules","source_url":"https://example.org/notice"},
  {"path":"inputs/A017_作品.pdf","role":"submission","name":"A017_作品.pdf"},
  {"path":"inputs/往届作品.pdf","role":"benchmark"},
  {"path":"inputs/检测报告.pdf","role":"detection"}
]}
```

示例 URL 仅表示字段格式，不是事实来源。`name` 用于保留实际提交名称/相对目录。没有的可选材料不要编造。提交 ZIP 可作为 `submission` 输入，解包检查名称与内容，同时保留包本体作为独立文档，以检查实际包名、大小并引用目录。100份材料上限包含ZIP本体和展开成员；ZIP本体不等于新增的必交作品。DOCX另提取页眉、页脚及主要属性，位置以包内部件名标注；缩略图等未提取部分仍需宿主补查。

```text
python "<skill_dir>/scripts/preflight.py" ingest --manifest "<work>/manifest.json" --out "<work>/state.json"
```

阅读 `state.json` 的 documents 原文、提取警告、metrics 与 rules。将核对后的规则数组保存为 `rules.json`。支持类型：`required_file`、`filename_pattern`、`max_size_mb`、`max_pages`、`page_size`、`body_font`、`body_font_size`、`line_spacing`、四侧 `margin_*`、`required_section`。

规则示例：

```json
{"id":"R001","check":"max_pages","value":20,"scope":"*.pdf","confirmed":true,"label":"PDF说明书页数上限","source":{"doc_id":"实际规则文档ID","quote":"原文中的连续引用","location":"PDF第3页"}}
```

保留 `ingest` 给出的真实 ID，不照抄示例占位符。`scope` 是文件名通配符，不能把 PDF 条款错误套到 DOCX。正文阅读发现难以用既有类型表达的条件时，放进有来源的语义审查，不强行改成不等价的规则。

## 2. 运行并审查

```text
python "<skill_dir>/scripts/preflight.py" run --state "<work>/state.json" --rules "<work>/rules.json" --out "<work>/result.json" --packet "<work>/review-packet.txt"
```

已有检测报告且确认对应原送检版本时，可附 `--bindings "<work>/bindings.json"`。数组元素为 `report_id`、`report_sha256`、`target_id`、`target_sha256`、`confirmed:true`，均取自当前材料。绑定是对版本关系的确认，不是报告机构验真；没有依据不要绑定。

你阅读 `review-packet.txt`，按包内契约生成 `review.json`。不依赖另一个模型 API，不把这一步交回给用户。

数模论文在 `run` 加 `--math-audit`，将写作统计、AI使用核对和论文质量线索纳入同一个审查包。已有状态也可 `audit --state ... --out ...` 单独统计；旧报告可在 `report` 加 `--math-audit` 重新计算专项数据。具体审查边界见 [数模专项审查](math-modeling-review.md)。

## 3. 校验并导出

```text
python "<skill_dir>/scripts/preflight.py" report --state "<work>/result.json" --review "<work>/review.json" --out "<work>/report.html"
```

引用或版本校验失败时修正审查结果，不能修改原文迁就判断。仅在用户要快速格式检查或无法完成语义审查时，使用 `--checks-only` 替代 `--review`，并明确尚未完成内容审查。

```text
python "<skill_dir>/scripts/preflight.py" providers
```

上式列出检测来源和限额说明，不发送文稿。真实外部检测按 detection.md 执行。

## 4. 规则覆盖与修改后复查

按 [覆盖与复查约定](coverage-recheck.md) 阅读完整通知、生成有来源的覆盖决策。`run` 或 `report` 可附 `--coverage-decisions`；语义覆盖需要在 `report` 同时提供当前 `--review`。

修改后对新材料重新执行前述流程，再调用 `compare`，提供前后结果及已完成的语义审查。有明确改名依据时使用 `--file-map`。命令与决策格式见该约定；不要让用户准备这些中间文件。
