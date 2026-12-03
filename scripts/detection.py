"""Read locally supplied detector reports; never submit documents or invent scores.

The provider catalogue is an explicitly dated directory, not a promise of an
available/free API. Report authenticity and the original upload are not verified
by parsing a PDF or by a user-confirmed file association.
"""
from __future__ import annotations

import copy
import hashlib
import re


def provider_catalog():
    """Return independently editable copies of public provider information."""
    return copy.deepcopy([
        {
            "id": "tencent_zhuque", "name": "腾讯朱雀 · 免费 AI 检测",
            "url": "https://matrix.tencent.com/ai-detect/ai_gen_txt", "checks": ["ai"],
            "free_status": "官方网页标示免费；已完成一次未登录网页真实送检（公开合成测试文）",
            "limits": "2026-11-12 单次网页实测：直接粘贴送检后显示剩余次数从 4 次变为 3 次；这不是每日总配额或准确率验证。可用次数、长度及登录条件以当前官网为准。",
            "access": "网页直接粘贴已实测成功；TXT上传曾报错，未据此声称文件上传可用。免费网页可能要求登录或验证码，由用户在官网操作。API 仍需 EdgeOne Makers API Key。",
            "verified_at": "2026-11-12",
            "source_url": "https://matrix.tencent.com/ai-detect/ai_gen_txt",
            "api_source": "https://cloud.tencent.com/document/product/1552/137539",
            "api_free_status": "官方文档：朱雀调用计入 Makers 每月 50 万 token 免费额度。当前账号资格、余额及接口调用尚未实测。",
            "notes": "网页单次实测返回“未发现明显的人工创作特征”，没有百分比，保留原话不换算AI率。API适配器仅在用户输入Key并确认送检后运行，API真实调用尚未实测。网页成功不代表API可用或检测准确率已验证。",
            "web_live_test": {"date": "2026-11-12", "method": "paste_text", "signed_in": False,
                              "input_type": "经用户同意的公开合成测试文",
                              "input_sha256": "b6c83ff95b81705a4b165d4654e8b344ce326acf6db540d01278963ef2e81739",
                              "observed_result": "未发现明显的人工创作特征", "numeric_percentage": None},
            "api_live_tested": False
        },
        {
            "id": "gptzero", "name": "GPTZero · 免费基础 AI 检测",
            "url": "https://app.gptzero.me/", "checks": ["ai"],
            "free_status": "官方有免费网页额度；未进行账号实测",
            "limits": "官方帮助页（2026-10-19）：每月 10,000 词、单次 10,000 字符；以登录页实际额度为准。",
            "access": "官网账号；本工具仅打开官方入口和导入报告，不自动上传。免费网页额度不等于免费 API。",
            "verified_at": "2026-11-12",
            "source_url": "https://support.gptzero.me/articles/1272562776-what-is-the-difference-between-the-free-and-paid-for-planspricing",
            "language_source": "https://gptzero.me/news/what-is-the-best-ai-detector-for-multilingual-detection",
            "notes": "官方多语言公告包含中文；这不代表中文实测准确性已验证。免费计划不含文本查重；付费 API 不在本版内。"
        },
        {
            "id": "wanfang", "name": "万方 · 官方报告导入",
            "url": "https://jc.wanfangdata.com.cn/", "checks": ["plagiarism", "ai"],
            "free_status": "付费备选；本工具不代购、不扣费",
            "limits": "AIGC 官方公开页面标示 2 元/千字符；查重当前价格以官方结算页为准。",
            "access": "在官网或已有学校渠道检测，再导入报告。本地不调用机构 API。",
            "verified_at": "2026-11-12",
            "source_url": "https://jc.wanfangdata.com.cn/AIGCPaper",
            "notes": "查重和 AIGC 分开记录；如果赛事指定其他机构，应导入对应机构报告。结果仅供核查，不自动判定违规。"
        }
    ])


_LABELS = {
    "plagiarism": ["总文字复制比", "总相似比", "全文相似比", "全文相似度", "总重复率", "全文重复率", "Overall similarity", "Similarity Index", "Plagiarism score"],
    "ai": ["全文AI生成疑似占比", "全文 AI 生成疑似占比", "AI生成疑似占比", "AI生成内容占比", "AIGC总体疑似率", "全文AIGC疑似率", "全文AIGC率", "全文AI率", "全文 AI 率", "AI特征值", "AI生成概率", "AI生成可能性", "AI score", "AI Probability", "Probability of AI", "Overall AI probability"],
}
_THRESHOLD = re.compile(r"要求|阈值|标准|应当|建议|目标|不超过|低于|以下|小于|上限|至少|至少|例如|示例值|should|threshold|maximum", re.I)
_SECTION = re.compile(r"第[一二三四五六七八九十百零\d]+[章节]|章节(?:详情|检测|结果|相似)|分[章节段]|段落(?:检测|结果)|section\s*\d|chapter\s*\d", re.I)
_SUMMARY = re.compile(r"全文(?:检测|结果|总览|概览)|整体(?:检测|结果)|总览|总体检测|overall (?:result|summary)", re.I)
_NUMBER = r"(?P<value>[+\-]?\d+(?:\.\d+)?)\s*[%％]"
_SEP = r"[ \t:：|｜=]*(?:\r?\n[ \t]*)?"
_QUALITATIVE = re.compile(r"未发现明显的(?:人工(?:创作|生成|写作)?|AI(?:生成|创作)?)\s*特征|(?:人工(?:创作|生成|写作)?|AI(?:生成|创作)?|疑似AI)\s*特征\s*(?:较弱|较强|很弱|很强|明显|显著|不明显|不显著|弱|强)", re.I)
_QUALITATIVE_DENIAL = re.compile(r"并非|不是|并不|不等于|不代表|未(?:显示|出现|返回|给出|报告)|没有(?:显示|出现|返回|给出|报告)")


def _empty_metric():
    return {"status": "unmeasured", "value": None, "label": "未检测 / 未识别到全文指标", "refs": [], "candidates": [], "measure": None, "qualitative": None}


def _segments(document):
    pieces = document.get("segments") or []
    if pieces:
        return pieces
    return [{"id": f"{document.get('id', 'report')}-text", "location": "导入文本", "text": document.get("text", "")}]


def parse_detection_report(document):
    """Extract only explicit whole-document percentages, with exact quotations.

    Metrics are ``reported`` (a value found), ``qualitative`` (original words),
    ``manual`` (conflict/invalid), or ``unmeasured``. No status means the service
    actually ran here.
    """
    text = document.get("text") or "\n".join(s.get("text", "") for s in _segments(document))
    provider = next((name for pattern, name in [
        (r"中国知网|知网个人|CNKI", "中国知网"),
        (r"万方|WANFANG", "万方"), (r"腾讯|朱雀|Zhuque", "腾讯朱雀"),
        (r"GPTZero", "GPTZero"), (r"Copyleaks", "Copyleaks"),
        (r"维普|VIP Check", "维普"),
    ] if re.search(pattern, text, re.I)), "未识别服务商")
    number = re.search(r"(?:报告编号|报告ID|报告\s*ID|检测编号|Report\s*(?:ID|Number))\s*[:：#]?\s*([A-Za-z0-9][A-Za-z0-9._/-]{2,100})", text, re.I)
    report = {
        "id": document.get("id", ""), "provider": provider,
        "report_id": number.group(1) if number else None,
        "source_name": document.get("name", "导入报告"),
        "source_sha256": document.get("sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()),
        "metrics": {"plagiarism": _empty_metric(), "ai": _empty_metric()},
        "warnings": ["仅从上传文件读取服务商声称的指标；没有验证报告真伪、机构认可或原始送检文件。"],
        "is_demo": bool(re.search(r"虚构|教学示例|模拟报告|示例报告|演示报告|样例报告|DEMO REPORT", text, re.I)),
    }
    if report["is_demo"]:
        report["warnings"].append("此文件标注为虚构/教学/模拟报告，不能作为真实检测结果。")
    candidates = {"plagiarism": [], "ai": []}
    qualitative = []
    ignored = 0
    for segment in _segments(document):
        content = segment.get("text", "")
        if provider == "腾讯朱雀":
            for match in _QUALITATIVE.finditer(content):
                start = content.rfind("\n", 0, match.start()) + 1
                end = content.find("\n", match.end())
                end = len(content) if end < 0 else end
                line = content[start:end]
                prefix = content[start:match.start()]
                if not _THRESHOLD.search(line) and not _SECTION.search(line) and not _QUALITATIVE_DENIAL.search(prefix):
                    qualitative.append({"document_id": document.get("id", ""), "segment_id": segment.get("id", ""), "location": segment.get("location", "导入文本"), "quote": match.group(0)})
        for metric, labels in _LABELS.items():
            pattern = re.compile(r"(?P<label>" + "|".join(re.escape(v) for v in sorted(labels, key=len, reverse=True)) + r")" + _SEP + _NUMBER, re.I)
            for match in pattern.finditer(content):
                line_start = content.rfind("\n", 0, match.start()) + 1
                line_end = content.find("\n", match.end())
                line_end = len(content) if line_end < 0 else line_end
                line = content[line_start:line_end]
                preceding = content[:line_start].splitlines()
                previous = next((v for v in reversed(preceding) if v.strip()), "")
                headings = [v for v in preceding if _SECTION.search(v) or _SUMMARY.search(v)]
                section_context = bool(_SECTION.search(line + " " + previous)) or bool(headings and _SECTION.search(headings[-1]) and not _SUMMARY.search(headings[-1]))
                if _THRESHOLD.search(line) or (section_context and not re.search(r"全文|Overall", match.group("label"), re.I)):
                    ignored += 1
                    continue
                value = float(match.group("value"))
                ref = {"document_id": document.get("id", ""), "segment_id": segment.get("id", ""), "location": segment.get("location", "导入文本"), "quote": match.group(0)}
                measure = "probability" if re.search(r"概率|可能性|Probability", match.group("label"), re.I) else "reported_ratio"
                candidates[metric].append({"value": value, "label": match.group("label"), "ref": ref, "measure": measure})
    for metric, found in candidates.items():
        if not found:
            continue
        item = report["metrics"][metric]
        item["candidates"] = found
        item["refs"] = [entry["ref"] for entry in found]
        valid = all(0 <= entry["value"] <= 100 for entry in found)
        values = {(entry["value"], entry["measure"]) for entry in found}
        if not valid or len(values) != 1:
            item.update(status="manual", label="多个全文数值/口径冲突，或百分比超出范围；需人工确认")
        else:
            item.update(status="reported", value=found[0]["value"], label=found[0]["label"], measure=found[0]["measure"])
    if ignored:
        report["warnings"].append(f"已忽略 {ignored} 处章节或阈值语境中的百分比，未将其充当全文检测率。")
    if qualitative:
        metric = report["metrics"]["ai"]
        metric["qualitative"] = "；".join(dict.fromkeys(ref["quote"] for ref in qualitative))
        metric["refs"].extend(qualitative)
        if metric["status"] == "unmeasured":
            metric.update(status="qualitative", label="定性检测结果（无百分比）", measure="qualitative")
        report["warnings"].append("定性特征保留服务商原话，未换算或推测 AI 百分比。")
    return report


def bind_report(report, target_doc, confirmed=False, expected_sha256=None):
    """Create an explicit user association; this does not authenticate a report."""
    return {
        "report_id": report["id"], "report_sha256": report["source_sha256"],
        "target_id": target_doc["id"],
        "target_sha256": expected_sha256 or target_doc.get("sha256", ""),
        "confirmed": bool(confirmed),
    }


def evaluate_reports(documents, bindings=None):
    """Bind locally parsed reports to submitted versions, detecting stale links.

    ``bindings`` is a list of {report_id: <document id>, target_id,
    target_sha256, confirmed: true, report_sha256?: ...}.
    """
    reports = [parse_detection_report(doc) for doc in documents if doc.get("role") == "detection"]
    by_report = {r["id"]: r for r in reports}
    targets = {d["id"]: d for d in documents if d.get("role") == "submission"}
    if isinstance(bindings, dict):
        bindings = [{"report_id": key, **value} for key, value in bindings.items() if isinstance(value, dict)]
    bindings = bindings or []
    evaluated = []
    for binding in bindings:
        if not isinstance(binding, dict):
            continue
        report, target = by_report.get(binding.get("report_id")), targets.get(binding.get("target_id"))
        item = {**binding, "status": "unbound", "verified_binding": None, "message": "待确认送检文件关联"}
        if report is None or target is None:
            item.update(status="invalid", message="关联的报告或提交文件已不存在")
        elif binding.get("confirmed") is not True:
            pass
        elif not binding.get("target_sha256"):
            item.update(status="invalid", message="缺少绑定时文件指纹，不能确认版本")
        elif binding["target_sha256"] != target.get("sha256"):
            item.update(status="stale", message="提交文件已变化；旧报告不能直接代表当前版本")
        elif binding.get("report_sha256") and binding["report_sha256"] != report["source_sha256"]:
            item.update(status="stale", message="报告文件已变化，需重新核对关联")
        else:
            item.update(status="current", verified_binding="association_confirmed", message="文件关联已确认，版本指纹一致；报告真伪与实际送检版本未获独立核验")
        evaluated.append(item)
    output = []
    for target_id, target in targets.items():
        attached = [b for b in evaluated if b.get("target_id") == target_id]
        metrics = {"plagiarism": _empty_metric(), "ai": _empty_metric()}
        for key, metric in metrics.items():
            eligible = []
            for link in attached:
                if link["status"] != "current":
                    continue
                rep = by_report.get(link.get("report_id"))
                if rep and not rep["is_demo"]:
                    result = rep["metrics"][key]
                    if result["status"] != "unmeasured":
                        eligible.append({"report_document_id": rep["id"], "provider": rep["provider"], **result})
            if eligible:
                metric["reports"] = eligible
                qualitative_results = [r for r in eligible if r["status"] == "qualitative"]
                semantics = {(r["provider"], r["value"], r["measure"]) for r in eligible if r["status"] == "reported"}
                if len(qualitative_results) == len(eligible) and len({(r["provider"], r["qualitative"]) for r in eligible}) == 1:
                    one = eligible[0]
                    metric.update(status="qualitative", label=one["label"], measure="qualitative", qualitative=one["qualitative"], provider=one["provider"], refs=[ref for r in eligible for ref in r["refs"]])
                elif any(r["status"] != "reported" for r in eligible) or len(semantics) != 1:
                    metric.update(status="manual", label="有多个服务商、口径或冲突结果；请分别查看原报告")
                else:
                    one = eligible[0]
                    metric.update(status="reported", value=one["value"], label=one["label"], measure=one["measure"], provider=one["provider"], refs=[ref for r in eligible for ref in r["refs"]])
            elif any(b["status"] == "stale" for b in attached):
                metric.update(status="stale", label="报告关联版本已变化，当前版本未检测")
            elif attached:
                metric["label"] = "未关联有效真实报告 / 尚未识别此项指标"
        output.append({"id": target_id, "name": target.get("name", ""), "sha256": target.get("sha256", ""), "metrics": metrics, "bindings": attached})
    return {
        "reports": reports, "documents": output, "bindings": evaluated,
        "summary": {"report_count": len(reports), "current_bindings": sum(b["status"] == "current" for b in evaluated), "stale_bindings": sum(b["status"] == "stale" for b in evaluated)},
        "notice": "本地读取检测报告；未自动发送文稿、扣费或运行第三方检测。没有报告的项目显示未检测。"
    }
