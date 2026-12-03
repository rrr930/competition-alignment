"""Conservative comparison of two host-validated, recalculated run snapshots.

IDs only locate evidence *within* a snapshot. Cross-snapshot pairing uses rule
meaning/source evidence and a unique filename or an explicit filename map.
The caller verifies state fingerprints and recalculates mechanical checks.
This pure module never reads files or determines semantic issue resolution.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation


_NUMERIC = {"max_size_mb", "max_pages", "body_font_size", "line_spacing", "margin_top", "margin_right", "margin_bottom", "margin_left"}
_FILE_SUBJECT = {"required_file", "filename_pattern", "max_size_mb", "max_pages", "required_section"}
_BODY = {"body_font", "body_font_size", "line_spacing"}
_PACKAGE = "@submission-package"
_BUCKETS = ("resolved", "persistent", "new", "uncertain")


def _norm(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(value if value is not None else ""))).strip()


def _name(value):
    return unicodedata.normalize("NFC", str(value if value is not None else "").replace("\\", "/")).casefold()


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _records(value):
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _select(value, fields):
    return {field: copy.deepcopy(value[field]) for field in fields if field in value}


def _public_source(source):
    return _select(source, ("doc_id", "document_id", "segment_id", "quote", "location", "kind")) if isinstance(source, Mapping) else {}


def _public_rule(rule):
    value = _select(rule, ("id", "check", "value", "scope", "confirmed", "enabled", "label"))
    value["source"] = _public_source(rule.get("source"))
    return value


def _public_check(check):
    value = _select(check, ("id", "rule_id", "category", "severity", "status", "title", "file", "location", "actual", "expected", "action"))
    value["source"] = _public_source(check.get("source"))
    return value


def _value(check, value):
    if check in _NUMERIC and not isinstance(value, bool):
        try:
            number = Decimal(str(value))
            if number.is_finite():
                return format(number.normalize(), "f")
        except (InvalidOperation, ValueError):
            pass
    if isinstance(value, str):
        return _norm(value).casefold()
    return value


class _Snapshot:
    def __init__(self, state):
        if not isinstance(state, Mapping):
            raise ValueError("before/after 必须为 run state 对象")
        for field in ("documents", "rules", "checks"):
            if not isinstance(state.get(field), list) or any(not isinstance(item, Mapping) for item in state[field]):
                raise ValueError(f"run state 的 {field} 必须为对象数组")
        self.state = state
        self.docs = state["documents"]
        self.by_id, self.files, self.rule_ids = defaultdict(list), defaultdict(list), defaultdict(list)
        for doc in self.docs:
            self.by_id[str(doc.get("id", ""))].append(doc)
            if doc.get("role") == "submission":
                self.files[_name(doc.get("name"))].append(doc)
        for rule in state["rules"]:
            self.rule_ids[str(rule.get("id", ""))].append(rule)
        self.descriptors = [(rule, self.describe(rule)) for rule in state["rules"]]
        self.signatures = defaultdict(list)
        for rule, descriptor in self.descriptors:
            self.signatures[descriptor["signature"]].append(rule)
        self.groups, self.orphans = {}, []
        for check in state["checks"]:
            rules = self.rule_ids.get(str(check.get("rule_id", "")), [])
            if len(rules) != 1:
                self.orphans.append(check)
                continue
            rule, descriptor = rules[0], self.describe(rules[0])
            filename = _name(check.get("file"))
            obj = _PACKAGE if rule.get("check") == "required_file" else filename
            key = (descriptor["signature"], obj)
            group = self.groups.setdefault(key, {"key": key, "object": obj, "descriptor": descriptor, "rules": [], "checks": [], "file": check.get("file") or "提交包"})
            if all(rule is not known for known in group["rules"]):
                group["rules"].append(rule)
            group["checks"].append(check)

    def describe(self, rule):
        check = str(rule.get("check", ""))
        source = rule.get("source") if isinstance(rule.get("source"), Mapping) else {}
        did = source.get("doc_id", source.get("document_id"))
        problems = []
        if rule.get("confirmed") is not True or rule.get("enabled") is False:
            problems.append("规则未确认或已停用")
        if did:
            docs = self.by_id.get(str(did), [])
            doc = docs[0] if len(docs) == 1 else {}
            quote = source.get("quote")
            matches = [seg for seg in _records(doc.get("segments")) if isinstance(quote, str) and quote.strip() and quote in str(seg.get("text", ""))]
            if source.get("segment_id"):
                matches = [seg for seg in matches if seg.get("id") == source["segment_id"]]
            if source.get("location") not in (None, ""):
                matches = [seg for seg in matches if seg.get("location") == source["location"]]
            metrics = doc.get("metrics") if isinstance(doc.get("metrics"), Mapping) else {}
            if doc.get("role") != "rules" or not matches or metrics.get("read_error"):
                problems.append("官方规则出处不能在当前通知片段中有效核对")
            evidence = {"kind": "rules_document", "quote": _norm(quote), "document_name": _name(doc.get("name")),
                        "source_url": _norm(doc.get("source_url")),
                        "source_text_hash": hashlib.sha256(_norm(doc.get("text")).encode("utf-8")).hexdigest()}
        else:
            quote = source.get("quote")
            if source.get("kind") != "supplemental" or not isinstance(quote, str) or not quote.strip():
                problems.append("规则缺少官方来源或明确标注的补充依据")
            evidence = {"kind": "supplemental", "quote": _norm(quote)}
        semantic = {"check": check, "value": _value(check, rule.get("value")), "scope": _name(rule.get("scope", "*")), "source": evidence}
        return {"signature": _json(semantic), "semantic": semantic, "problems": problems}

    def documents_for(self, group):
        if not group:
            return []
        if group["object"] == _PACKAGE:
            return [doc for doc in self.docs if doc.get("role") == "submission"]
        return self.files.get(group["object"], [])

    def evidence(self, group=None, rules=None, findings=None, documents=None):
        selected_rules = group["rules"] if group else (rules or [])
        docs = list(documents if documents is not None else self.documents_for(group))
        for rule in selected_rules:
            source = rule.get("source") or {}
            if isinstance(source, Mapping):
                docs.extend(self.by_id.get(str(source.get("doc_id", source.get("document_id", ""))), []))
        if findings:
            for finding in findings:
                for ref in _records(finding.get("refs")):
                    docs.extend(self.by_id.get(str(ref.get("document_id", "")), []))
        unique, seen = [], set()
        for doc in docs:
            record = _select(doc, ("id", "name", "role", "sha256"))
            identity = _json(record)
            if identity not in seen:
                unique.append(record)
                seen.add(identity)
        return {"documents": unique, "rules": [_public_rule(rule) for rule in selected_rules],
                "checks": [_public_check(item) for item in group["checks"]] if group else [],
                "findings": [_select(item, ("title", "severity", "refs", "action")) for item in (findings or [])]}


def _file_matches(before, after, file_map):
    if file_map is None:
        file_map = {}
    if not isinstance(file_map, Mapping):
        raise ValueError("file_map 必须是旧文件相对名称到新文件相对名称的映射")
    explicit = {}
    for old, new in file_map.items():
        if not isinstance(old, str) or not old.strip() or not isinstance(new, str) or not new.strip():
            raise ValueError("file_map 的文件名必须为非空文字")
        if _name(old) in explicit:
            raise ValueError("file_map 包含大小写或 Unicode 规范化后重复的旧名称")
        explicit[_name(old)] = _name(new)
    proposed, errors = {}, {}
    for old, documents in before.files.items():
        new = explicit.get(old, old)
        if len(documents) != 1:
            errors[old] = "旧版存在同名文件，不能唯一确认对象"
        elif len(after.files.get(new, [])) != 1:
            errors[old] = "新版文件缺失、改名未明确映射，或存在同名歧义"
        else:
            proposed[old] = new
    counts = Counter(proposed.values())
    matched = {}
    for old, new in proposed.items():
        if counts[new] != 1:
            errors[old] = "多个旧文件指向同一个新文件，不能唯一配对"
        else:
            matched[old] = new
    display = [{"before": before.files[old][0]["name"], "after": after.files[new][0]["name"],
                "method": "explicit" if old in explicit else "same_name"} for old, new in matched.items()]
    return matched, errors, display


def _statuses(group):
    return {item.get("status") for item in group["checks"]} if group else set()


def _candidate_group(snapshot, descriptor, obj):
    check = descriptor["semantic"]["check"]
    scope = descriptor["semantic"]["scope"]
    groups = [group for group in snapshot.groups.values() if group["object"] == obj and group["descriptor"]["semantic"]["check"] == check and group["descriptor"]["semantic"]["scope"] == scope]
    if not groups:
        return None
    merged = {**groups[0], "rules": [], "checks": []}
    for group in groups:
        merged["rules"].extend(group["rules"])
        merged["checks"].extend(group["checks"])
    return merged


def _duplicate_checks(group):
    identities = [_json({key: item.get(key) for key in ("status", "title", "file", "location", "actual", "expected")}) for item in group["checks"]]
    return len(set(identities)) != len(identities)


def _read_guard(before, after, old, new):
    old_docs, new_docs = before.documents_for(old), after.documents_for(new)
    for doc in new_docs:
        metrics = doc.get("metrics") if isinstance(doc.get("metrics"), Mapping) else {}
        if metrics.get("read_error"):
            return "read_failure", "新版存在读取失败，不能用问题消失认定已解决"
    if old["object"] == _PACKAGE:
        return None
    if len(old_docs) != 1 or len(new_docs) != 1:
        return "ambiguous_document", "前后文件不能唯一对应，保留人工核查"
    old_metrics = old_docs[0].get("metrics") if isinstance(old_docs[0].get("metrics"), Mapping) else {}
    new_metrics = new_docs[0].get("metrics") if isinstance(new_docs[0].get("metrics"), Mapping) else {}
    if old_metrics.get("extraction_complete") is True and new_metrics.get("extraction_complete") is not True:
        return "read_coverage_reduced", "新版读取完整性降低，不能将未再报告的问题认定为已解决"
    return None


def _content_at(doc, location):
    metrics = doc.get("metrics") if isinstance(doc.get("metrics"), Mapping) else {}
    paragraphs = [row for row in _records(metrics.get("paragraphs")) if _norm(row.get("location")) == location]
    if paragraphs:
        return _norm("\n".join(str(row.get("text", "")) for row in paragraphs))
    return _norm("\n".join(str(seg.get("text", "")) for seg in _records(doc.get("segments")) if _norm(seg.get("location")) == location))


def _coverage_guard(before, after, old, new):
    check = old["descriptor"]["semantic"]["check"]
    subject = (lambda item: "file") if check in _FILE_SUBJECT else (lambda item: _norm(item.get("location")))
    old_rows = [row for row in old["checks"] if row.get("status") in {"fail", "pass"}]
    new_rows = [row for row in new["checks"] if row.get("status") in {"fail", "pass"}]
    old_counts, new_counts = Counter(map(subject, old_rows)), Counter(map(subject, new_rows))
    if not old_counts.keys() <= new_counts.keys():
        return "check_coverage_reduced", "新版没有覆盖全部原检查位置，减少检查或删除位置不算修复"
    if any(count != 1 for count in old_counts.values()) or any(count != 1 for count in new_counts.values()):
        return "ambiguous_check_subject", "同一检查位置存在多个记录，不能随意一一配对证明修复"
    old_manual = {_json({key: row.get(key) for key in ("title", "location", "actual", "expected")}) for row in old["checks"] if row.get("status") == "manual"}
    new_manual = {_json({key: row.get(key) for key in ("title", "location", "actual", "expected")}) for row in new["checks"] if row.get("status") == "manual"}
    if new_manual - old_manual:
        return "new_uncertainty", "新版增加了待确认或范围限制，不能将原失败项直接认定为已解决"
    passed = {subject(row) for row in new_rows if row.get("status") == "pass"}
    failed_before = {subject(row) for row in old_rows if row.get("status") == "fail"}
    if not failed_before <= passed:
        return "pass_not_proven", "没有找到同一原失败对象的可核对通过记录"
    if check in _BODY:
        old_doc, new_doc = before.documents_for(old)[0], after.documents_for(new)[0]
        old_metrics, new_metrics = old_doc.get("metrics", {}), new_doc.get("metrics", {})
        if new_metrics.get("extraction_complete") is not True or len(_records(new_metrics.get("body_runs"))) < len(_records(old_metrics.get("body_runs"))):
            return "body_coverage_reduced", "新版可识别正文范围变小或读取不完整，需核对遗漏段落"
        for location in failed_before:
            old_text, new_text = _content_at(old_doc, location), _content_at(new_doc, location)
            if not old_text or old_text != new_text:
                return "paragraph_identity_uncertain", "段落内容或位置改变，无法仅凭相同段落号确认原格式问题已修复"
    return None


def compare_results(before, after, file_map=None):
    """Return resolved/persistent/new/uncertain evidence buckets.

    Each mechanical item is one normalized rule × uniquely matched file (or
    required-file package) comparison, not a paired generated finding ID.
    "new" means newly observed failure, not necessarily a regression.
    Semantic reviews always require the host to read the evidence again.
    """
    old, new = _Snapshot(before), _Snapshot(after)
    matched, file_errors, display_matches = _file_matches(old, new, file_map)
    reverse = {target: source for source, target in matched.items()}
    result = {"schema_version": 1, "kind": "recheck_comparison", "summary": {}, **{bucket: [] for bucket in _BUCKETS},
              "file_matches": display_matches,
              "notice": "按规范化规则与文件对象对照，不按生成 ID 配对。已解决仅指原失败项在相同有效规则下有可核对通过证据，不代表整份作品合规。",
              "limitations": ["比较单位为规则与文件对象，记录数不是独立缺陷数量；新发现不一定是修改引入的回归。", "文件改名须使用明确的旧名到新名映射；重复或多对一关系不自动猜测。", "规则被删、被放宽、来源改变、读取或覆盖下降、语义问题消失均不作为修复证据。", "输入应由宿主校验材料指纹并重新计算机械检查；本模块是纯对照函数，不重新读取原文件或验证第三方报告。"]}
    handled = set()

    def append(status, code, reason, og=None, ng=None, category="mechanical", old_evidence=None, new_evidence=None, title=None):
        representative = next((row for row in (og or ng or {}).get("checks", []) if row.get("status") == "fail"), None)
        representative = representative or next(iter((og or ng or {}).get("checks", [])), {})
        item = {"id": "", "status": status, "category": category, "title": title or representative.get("title") or "前后检查范围待核对",
                "reason_code": code, "reason": reason,
                "file_before": og.get("file", "") if og else "", "file_after": ng.get("file", "") if ng else "",
                "before": old_evidence if old_evidence is not None else old.evidence(og),
                "after": new_evidence if new_evidence is not None else new.evidence(ng)}
        result[status].append(item)

    for key, og in old.groups.items():
        statuses = _statuses(og)
        if not ({"fail", "manual"} & statuses):
            continue
        obj = og["object"]
        target = _PACKAGE if obj == _PACKAGE else matched.get(obj)
        if target is None:
            append("uncertain", "file_missing_or_ambiguous", file_errors.get(obj, "旧检查所指文件不存在或不能唯一定位"), og)
            continue
        ng = new.groups.get((key[0], target))
        if ng:
            handled.add(ng["key"])
        if og["descriptor"]["problems"] or (ng and ng["descriptor"]["problems"]):
            append("uncertain", "rule_not_effective", "；".join(og["descriptor"]["problems"] + (ng["descriptor"]["problems"] if ng else [])), og, ng)
            continue
        if len(old.signatures[key[0]]) != 1 or (ng and len(new.signatures[key[0]]) != 1):
            append("uncertain", "ambiguous_rule", "等价规则出现多份，不能随意配对或把重复检查减少当成解决", og, ng)
            continue
        if ng is None:
            candidate = _candidate_group(new, og["descriptor"], target)
            if candidate:
                handled.add(candidate["key"])
                append("uncertain", "rule_changed", "规则数值、范围或官方来源发生变化；规则放宽或改写不能作为原问题解决的证据", og, candidate)
            elif key[0] not in new.signatures:
                append("uncertain", "rule_removed", "原有效规则在新版不存在，不能因不再检查而判定已解决", og)
            else:
                append("uncertain", "check_coverage_missing", "新版缺少原规则在同一对象上的检查记录，需补齐检查范围", og,
                       new_evidence=new.evidence(rules=new.signatures[key[0]], documents=new.files.get(target, [])))
            continue
        if _duplicate_checks(og) or _duplicate_checks(ng):
            append("uncertain", "duplicate_checks", "存在重复检查记录，不能据记录顺序或重复数量判断修复", og, ng)
            continue
        read_issue = _read_guard(old, new, og, ng)
        if read_issue:
            append("uncertain", *read_issue, og, ng)
            continue
        next_statuses = _statuses(ng)
        if "fail" in next_statuses:
            if "fail" in statuses:
                append("persistent", "same_rule_still_fails", "同一有效规则与文件对象仍有失败记录；前后具体位置和数值如下，不声称是同一个内部缺陷", og, ng)
            else:
                append("uncertain", "previously_unverified", "旧版只有待确认结果，新版发现失败；无法断言是新增或此前已解决的问题", og, ng)
            continue
        if "fail" not in statuses:
            append("uncertain", "manual_not_a_failure", "旧版为待确认而非已证实失败，不能计为修复；请核查新版结果及原不确定性", og, ng)
            continue
        coverage_issue = _coverage_guard(old, new, og, ng)
        if coverage_issue:
            append("uncertain", *coverage_issue, og, ng)
            continue
        if obj != _PACKAGE:
            od, nd = old.documents_for(og)[0], new.documents_for(ng)[0]
            if not od.get("sha256") or not nd.get("sha256"):
                append("uncertain", "missing_file_hash", "缺少前后文件指纹，无法证明对照的是明确材料版本", og, ng)
                continue
            if od["sha256"] == nd["sha256"] and not (og["descriptor"]["semantic"]["check"] == "filename_pattern" and _name(od.get("name")) != _name(nd.get("name"))):
                append("uncertain", "unchanged_file_conflicting_results", "文件内容未变且规则相同，失败到通过的变化需复核检查环境，不能直接记为修复", og, ng)
                continue
        append("resolved", "same_rule_observed_pass", "同一有效规则、明确对应文件及原失败检查位置已出现通过证据，且未发现读取或检查覆盖下降；仅确认这一检查范围", og, ng)

    for key, ng in new.groups.items():
        if key in handled or not ({"fail", "manual"} & _statuses(ng)):
            continue
        obj = ng["object"]
        source = _PACKAGE if obj == _PACKAGE else reverse.get(obj)
        og = old.groups.get((key[0], source)) if source is not None else None
        if ng["descriptor"]["problems"] or len(new.signatures[key[0]]) != 1 or _duplicate_checks(ng):
            append("uncertain", "new_check_ambiguous", "新版规则无效、重复或证据关联有歧义，需核对后再比较", og, ng)
            continue
        if obj != _PACKAGE and len(new.files.get(obj, [])) != 1:
            append("uncertain", "new_file_ambiguous", "新版检查对象不能唯一定位", og, ng)
            continue
        if source is None and any(group["key"][0] == key[0] and group["object"] in file_errors for group in old.groups.values()):
            append("uncertain", "possible_unmapped_rename", "相同规则的旧文件未配对，当前文件可能是未说明的改名；请明确 file_map 后复查", None, ng)
            continue
        if og:
            read_issue = _read_guard(old, new, og, ng)
            if read_issue:
                append("uncertain", *read_issue, og, ng)
                continue
        if "manual" in _statuses(ng) and "fail" not in _statuses(ng):
            append("uncertain", "current_manual", "新版存在待确认检查，不能视为通过或已解决", og, ng)
        elif og and "manual" in _statuses(og):
            append("uncertain", "previously_unverified", "旧检查范围存在不确定性，当前失败需核查但不自动认定为新增回归", og, ng)
        else:
            append("new", "newly_observed_failure", "本次发现失败记录；若旧版未检查相同对象或规则，这是新发现而非已证实的修改回归", og, ng)

    for snapshot, side in ((old, "before"), (new, "after")):
        for check in snapshot.orphans:
            if check.get("status") in {"fail", "manual"}:
                evidence = snapshot.evidence()
                evidence["checks"] = [_public_check(check)]
                append("uncertain", "unlinked_check", "检查记录找不到唯一的本批规则，不能依据其生成 ID 进行跨版本配对", category="scope",
                       old_evidence=evidence if side == "before" else old.evidence(), new_evidence=evidence if side == "after" else new.evidence(), title=check.get("title"))
    old_review = before.get("semantic") if isinstance(before.get("semantic"), Mapping) else None
    new_review = after.get("semantic") if isinstance(after.get("semantic"), Mapping) else None
    if old_review is not None or new_review is not None:
        old_findings = _records((old_review or {}).get("findings"))
        new_findings = _records((new_review or {}).get("findings"))
        append("uncertain", "semantic_reread_required", "语义问题须由宿主重新阅读前后材料确认；问题消失、标题变化或新审查未列出均不等于已解决", category="semantic",
               old_evidence=old.evidence(findings=old_findings), new_evidence=new.evidence(findings=new_findings), title="内容审查问题需重新阅读确认")
    count = 0
    for bucket in _BUCKETS:
        for item in result[bucket]:
            count += 1
            item["id"] = f"C{count:04d}"
        result["summary"][bucket] = len(result[bucket])
    return result
