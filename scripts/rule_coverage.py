"""Conservative, source-preserving coverage of every imported rules segment.

``build_coverage(documents, rules, checks, review=None, decisions=None)`` does
not infer that a regex checks everything in its source paragraph. Automatic
matches are ``manual``. An unmapped paragraph is ``uncovered``. Host decisions
must state an exact range, a reason and actual check/review evidence before a
range counts as ``checked`` or ``excluded``. Checked includes failed checks;
it is not compliance. No coverage/compliance percentage is returned.

Decisions contract (all fields below are required for the chosen basis):

    {
      "schema_version": 1,
      "document_hashes": document_hashes(documents),
      "items": [{
        "source": {"document_id": "D1", "segment_id": "D1-S1",
                   "quote": "每个文件大小不超过10MB。"},
        "status": "checked", "basis": "mechanical",
        "reason": "本条仅限制文件大小，R1已检查本批全部提交文件的字节数。",
        "rule_ids": ["R1"], "check_ids": ["F1", "F2"]
      }]
    }

``mechanical`` requires confirmed/enabled rules and ALL their check results,
each pass/fail. ``semantic`` instead requires ``finding_indices: [0, ...]`` in
a strictly validated review: the selected findings must cite the whole claimed
rules range plus a submission passage. Neither basis checks semantic entailment.

For non-requirements use ``status: excluded, basis: non_requirement`` and
``evidence_refs: [{document_id, segment_id, quote}]`` plus a specific reason
such as "此段仅说明活动背景，没有要求参赛者提交或修改任何内容。". The background
itself may be cited. ``basis: not_applicable`` also requires a separate rules or
submission passage that supports scope (e.g. the selected track); citing only
the excluded range is insufficient. Exclusion is a host decision, not a fact
proved by this validator. Reasons must contain at least eight non-space chars.

Source refs may include ``location`` (must match) and zero-based ``start`` to
disambiguate repeated exact quotes. Partial decisions stay partial: an item is
checked/excluded only when that status covers all meaningful text in its original
segment. Mixed checked/excluded paragraphs remain manual. ``decisions`` and
``review`` are bound to all current document fingerprints. Invalid decisions or
review raise ValueError; invalid automatic rule refs are reported in issues.
"""
from __future__ import annotations

import copy
import unicodedata

from benchmarks import document_hashes, validate_semantic_review


LABELS = {"checked": "已检查", "manual": "待确认", "uncovered": "未覆盖", "excluded": "不适用"}
NOTICE = ("已检查只表示有明确范围与依据的检查记录，包含检查失败，不等于通过或合规。"
          "覆盖清单保留本批规则原文；未读取、未覆盖和待确认项仍须处理。"
          "引用、版本与结构校验不证明宿主判断的语义正确性，也不提供100%合规结论。")


def _material(text):
    return any(not char.isspace() and unicodedata.category(char)[0] not in {"P", "C"} for char in text)


def _gaps(text, ranges):
    merged = []
    for start, end in sorted(ranges):
        start, end = max(0, start), min(len(text), end)
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    result, cursor = [], 0
    for start, end in merged + [(len(text), len(text))]:
        if start > cursor and _material(text[cursor:start]):
            result.append({"start": cursor, "end": start, "quote": text[cursor:start]})
        cursor = max(cursor, end)
    return result


def _positions(text, quote):
    result, start = [], 0
    while True:
        pos = text.find(quote, start)
        if pos < 0:
            return result
        result.append((pos, pos + len(quote)))
        start = pos + 1


def _resolve(ref, docs, segments, role=None):
    if not isinstance(ref, dict) or not {"document_id", "segment_id", "quote"} <= set(ref):
        raise ValueError("source/ref 必须包含 document_id、segment_id、quote")
    if set(ref) - {"document_id", "segment_id", "quote", "location", "start"}:
        raise ValueError("source/ref 含未知字段")
    did, sid, quote = ref["document_id"], ref["segment_id"], ref["quote"]
    if not isinstance(did, str) or not isinstance(sid, str) or (did, sid) not in segments:
        raise ValueError("source/ref 文档或片段 ID 不存在")
    if role and docs[did]["role"] != role:
        raise ValueError("覆盖决策 source 必须来自 rules 材料")
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("source/ref quote 必须为非空连续逐字引文")
    segment = segments[(did, sid)]
    if "location" in ref and ref["location"] != segment.get("location", ""):
        raise ValueError("source/ref location 与实际片段位置不符")
    positions = _positions(segment["text"], quote)
    if "start" in ref:
        if type(ref["start"]) is not int:
            raise ValueError("source/ref start 必须是从零开始的整数位置")
        positions = [span for span in positions if span[0] == ref["start"]]
    if len(positions) != 1:
        raise ValueError("source/ref quote 不是唯一连续逐字原文；重复引文需提供 start")
    return (did, sid), positions[0]


def _rule_ranges(rule, docs, segments):
    source = rule.get("source") or {}
    if not isinstance(source, dict):
        raise ValueError("规则 source 不是对象")
    did, quote = source.get("doc_id", source.get("document_id")), source.get("quote")
    if not did:  # Supplementary rules are not an official-source coverage claim.
        return []
    if not isinstance(did, str) or did not in docs or docs[did]["role"] != "rules":
        raise ValueError("规则引用了非 rules 或不存在的材料")
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("规则未提供连续逐字引文")
    candidates = []
    for (doc_id, sid), segment in segments.items():
        if doc_id != did or (source.get("segment_id") and source["segment_id"] != sid):
            continue
        if source.get("location") not in (None, "") and source["location"] != segment.get("location", ""):
            continue
        for span in _positions(segment["text"], quote):
            candidates.append(((doc_id, sid), span))
    if not candidates:
        raise ValueError("规则引文或位置不在当前 rules 原文中")
    return candidates


def _id_list(value, name):
    if not isinstance(value, list) or not value or any(not isinstance(item, str) or not item for item in value):
        raise ValueError(name + " 必须为非空编号数组")
    if len(set(value)) != len(value):
        raise ValueError(name + " 不得包含重复编号")
    return value


def _covers_claim(text, claim, spans):
    start, end = claim
    return not _gaps(text[start:end], [(a - start, b - start) for a, b in spans])


def _validate_decisions(decisions, fingerprints, docs, segments, rules, checks, rule_ranges, review):
    if decisions is None:
        return []
    if (not isinstance(decisions, dict) or set(decisions) != {"schema_version", "document_hashes", "items"}
            or type(decisions["schema_version"]) is not int or decisions["schema_version"] != 1):
        raise ValueError("decisions 必须包含版本1的 schema_version、document_hashes、items")
    if decisions["document_hashes"] != fingerprints:
        raise ValueError("decisions 的文档指纹已过期或不完整，不能复用旧覆盖决定")
    items = decisions["items"]
    if not isinstance(items, list) or len(items) > 1000:
        raise ValueError("decisions.items 必须为最多1000项的数组")
    result, seen = [], set()
    for number, decision in enumerate(items):
        prefix = f"decisions.items[{number}]"
        if not isinstance(decision, dict):
            raise ValueError(prefix + " 必须是对象")
        basis, status = decision.get("basis"), decision.get("status")
        extra = {"mechanical": {"rule_ids", "check_ids"}, "semantic": {"finding_indices"},
                 "non_requirement": {"evidence_refs"}, "not_applicable": {"evidence_refs"}}.get(basis)
        if extra is None or set(decision) != {"source", "status", "basis", "reason"} | extra:
            raise ValueError(prefix + " basis 或字段集合不符合覆盖决策 schema")
        if status != ("checked" if basis in {"mechanical", "semantic"} else "excluded"):
            raise ValueError(prefix + " status 与 basis 不一致")
        reason = decision["reason"]
        if not isinstance(reason, str) or len("".join(reason.split())) < 8 or len(reason) > 3000:
            raise ValueError(prefix + " reason 须为8至3000字的具体范围与依据说明")
        key, span = _resolve(decision["source"], docs, segments, role="rules")
        if not _material(decision["source"]["quote"]):
            raise ValueError(prefix + " 不能用空白或标点作为覆盖依据")
        signature = (key, span, status, basis)
        if signature in seen:
            raise ValueError(prefix + " 与前项重复")
        seen.add(signature)
        text = segments[key]["text"]
        if basis == "mechanical":
            rids = _id_list(decision["rule_ids"], "rule_ids")
            cids = _id_list(decision["check_ids"], "check_ids")
            supporting_spans = []
            for rid in rids:
                rule = rules.get(rid)
                if not rule or rule.get("confirmed") is not True or rule.get("enabled") is False:
                    raise ValueError(prefix + " 引用的规则不存在、未确认或已停用")
                evidence = [rng for source_key, rng in rule_ranges.get(rid, []) if source_key == key]
                if not evidence:
                    raise ValueError(prefix + " 规则没有当前条款的有效原文依据")
                supporting_spans.extend(evidence)
                associated = [check for check in checks.values() if check.get("rule_id") == rid]
                if not associated or any(check.get("status") not in {"pass", "fail"} for check in associated):
                    raise ValueError(prefix + " 规则没有确定执行结果，或仍有 manual 检查")
            expected_ids = {cid for cid, check in checks.items() if check.get("rule_id") in rids}
            if set(cids) != expected_ids:
                raise ValueError(prefix + " check_ids 必须完整列出所引用规则的所有实际检查")
            if not _covers_claim(text, span, supporting_spans):
                raise ValueError(prefix + " 声明范围超出了所引用规则的原文范围")
        elif basis == "semantic":
            if review is None:
                raise ValueError(prefix + " semantic 覆盖需要已通过严格校验的 review")
            indices = decision["finding_indices"]
            if (not isinstance(indices, list) or not indices or any(type(i) is not int or i < 0 or i >= len(review["findings"]) for i in indices)
                    or len(set(indices)) != len(indices)):
                raise ValueError(prefix + " finding_indices 必须引用实际且不重复的审查问题")
            supporting_spans, submission_refs = [], []
            for index in indices:
                has_rule_ref = False
                for ref in review["findings"][index]["refs"]:
                    ref_key, ref_span = _resolve(ref, docs, segments)
                    if ref_key == key:
                        supporting_spans.append(ref_span)
                        has_rule_ref = True
                    if docs[ref_key[0]]["role"] == "submission":
                        submission_refs.append(ref)
                if not has_rule_ref:
                    raise ValueError(prefix + " 每个语义问题都须引用当前规则条款")
            if not submission_refs or not _covers_claim(text, span, supporting_spans):
                raise ValueError(prefix + " 语义问题须完整引用声明范围并提供提交材料证据；局部引用不能覆盖整段")
        else:
            refs = decision["evidence_refs"]
            if not isinstance(refs, list) or not refs:
                raise ValueError(prefix + " 排除决定必须附 evidence_refs")
            has_separate = False
            for ref in refs:
                ref_key, ref_span = _resolve(ref, docs, segments)
                if docs[ref_key[0]]["role"] not in {"rules", "submission"}:
                    raise ValueError(prefix + " 排除依据只能来自本届规则或提交材料，不能使用往届样例")
                if ref_key != key or not _covers_claim(text, ref_span, [span]):
                    has_separate = True
            if basis == "not_applicable" and not has_separate:
                raise ValueError(prefix + " 不适用决定还须引用其他条款或提交材料支持适用范围")
        result.append({"key": key, "span": span, "decision": copy.deepcopy(decision), "index": number})
    for current in result:
        for other in result:
            if current["index"] >= other["index"] or current["key"] != other["key"]:
                continue
            if current["decision"]["status"] == other["decision"]["status"]:
                continue
            start = max(current["span"][0], other["span"][0])
            end = min(current["span"][1], other["span"][1])
            if start < end and _material(segments[current["key"]]["text"][start:end]):
                raise ValueError("覆盖决定对相同原文同时声明 checked/excluded，须先解决冲突")
    return result


def build_coverage(documents, rules, checks, review=None, decisions=None):
    """Return complete original-segment coverage; never mutate caller objects."""
    fingerprints = document_hashes(documents)
    docs = {doc["id"]: doc for doc in documents}
    segments = {(doc["id"], part["id"]): part for doc in documents for part in doc.get("segments", [])}
    if not isinstance(rules, list) or not isinstance(checks, list):
        raise ValueError("rules 与 checks 必须为数组")
    rule_index, check_index = {}, {}
    for values, target, name in ((rules, rule_index, "rules"), (checks, check_index, "checks")):
        for value in values:
            if not isinstance(value, dict) or not isinstance(value.get("id"), str) or not value["id"] or value["id"] in target:
                raise ValueError(name + " 存在非法或重复编号")
            target[value["id"]] = value
    if review is not None:
        errors = validate_semantic_review(review, documents)
        if errors:
            raise ValueError("review 未通过严格校验：" + "；".join(errors))
    issues, mappings = [], {}
    for rid, rule in rule_index.items():
        try:
            mappings[rid] = _rule_ranges(rule, docs, segments)
        except ValueError as exc:
            mappings[rid] = []
            issues.append({"rule_id": rid, "message": str(exc)})
    decisions = _validate_decisions(decisions, fingerprints, docs, segments, rule_index, check_index, mappings, review)
    output, unreadable = [], set()

    def item(doc, source, synthetic=False, reason=""):
        return {"id": f"C{len(output) + 1:04d}", "document_name": doc.get("name", doc["id"]),
                "source": source, "status": "manual" if synthetic else "uncovered",
                "status_label": LABELS["manual" if synthetic else "uncovered"], "reason": reason,
                "rule_ids": [], "check_ids": [], "review_finding_indices": [], "evidence": [],
                "unresolved_spans": [], "synthetic": synthetic}

    for doc in documents:
        if doc["role"] != "rules":
            continue
        nonempty = []
        for segment in doc.get("segments", []):
            text = segment["text"]
            if not text.strip():
                continue
            nonempty.append(segment)
            key = (doc["id"], segment["id"])
            row = item(doc, {"document_id": key[0], "segment_id": key[1], "quote": text,
                             "location": copy.deepcopy(segment.get("location", ""))})
            for rid, ranges in mappings.items():
                for source_key, (start, end) in ranges:
                    if source_key != key:
                        continue
                    if rid not in row["rule_ids"]:
                        row["rule_ids"].append(rid)
                    cids = [cid for cid, check in check_index.items() if check.get("rule_id") == rid]
                    row["check_ids"] = list(dict.fromkeys(row["check_ids"] + cids))
                    row["evidence"].append({"kind": "rule_candidate", "rule_id": rid,
                                            "start": start, "end": end, "quote": text[start:end],
                                            "confirmed": rule_index[rid].get("confirmed") is True,
                                            "check_statuses": [check_index[cid].get("status") for cid in cids]})
            if review:
                for index, finding in enumerate(review["findings"]):
                    for ref in finding["refs"]:
                        if (ref["document_id"], ref["segment_id"]) == key:
                            row["review_finding_indices"].append(index)
                            row["evidence"].append({"kind": "review_reference", "finding_index": index,
                                                    "quote": ref["quote"]})
            covered = {"checked": [], "excluded": []}
            for decision in decisions:
                if decision["key"] != key:
                    continue
                entry, (start, end) = decision["decision"], decision["span"]
                covered[entry["status"]].append((start, end))
                row["evidence"].append({"kind": "host_decision", "decision_index": decision["index"],
                                        "start": start, "end": end, **entry})
            if covered["checked"] and not _gaps(text, covered["checked"]):
                row["status"], row["reason"] = "checked", "宿主已给出覆盖整段的检查范围与证据；检查可能失败，此状态不表示合规。"
            elif covered["excluded"] and not _gaps(text, covered["excluded"]):
                row["status"], row["reason"] = "excluded", "宿主已按所列原文与理由说明整段为非要求或不适用；请保留排除依据供复核。"
            elif row["evidence"]:
                row["status"], row["reason"] = "manual", "有规则、审查引用或局部覆盖记录；尚无单一状态覆盖整段的充分范围确认。"
            else:
                row["reason"] = "此段原文尚未映射到任何检查或有依据的排除决定；自动提取未识别不代表没有要求。"
            row["status_label"] = LABELS[row["status"]]
            row["review_finding_indices"] = sorted(set(row["review_finding_indices"]))
            row["unresolved_spans"] = _gaps(text, covered["checked"] + covered["excluded"])
            output.append(row)
        raw_text = doc.get("text", "")
        # Core readers normally join segment text. Preserve unexpected extra
        # raw text as a gap rather than silently losing unsegmented requirements.
        joined = "\n".join(segment["text"] for segment in nonempty)
        mismatch = bool(raw_text.strip() and "".join(raw_text.split()) != "".join(joined.split()))
        incomplete = doc.get("metrics", {}).get("extraction_complete") is not True
        if not nonempty or mismatch or incomplete:
            unreadable.add(doc["id"])
            reason = ("规则材料缺少完整可定位文字，可能存在扫描页、空页或提取失败；须核对原件/OCR后重新导入，不能宣称全部覆盖。"
                      if not mismatch else "规则全文与已有分段不一致；此处保留全文，尚未定位的内容须重新提取后检查。")
            source = {"document_id": doc["id"], "segment_id": "", "quote": raw_text if mismatch or not nonempty else "",
                      "location": "规则文件读取范围"}
            row = item(doc, source, synthetic=True, reason=reason)
            row["warnings"] = copy.deepcopy(doc.get("warnings", []))
            if source["quote"]:
                row["unresolved_spans"] = [{"start": 0, "end": len(source["quote"]), "quote": source["quote"]}]
            output.append(row)
    summary = {status: sum(row["status"] == status for row in output) for status in LABELS}
    summary.update(total=len(output), rules_documents=sum(doc["role"] == "rules" for doc in documents),
                   unreadable_documents=len(unreadable))
    if not summary["rules_documents"]:
        issues.append({"message": "未提供 rules 材料；空覆盖清单不表示不存在赛事要求。"})
    return {"schema_version": 1, "document_hashes": fingerprints, "items": output,
            "summary": summary, "issues": issues, "notice": NOTICE}
