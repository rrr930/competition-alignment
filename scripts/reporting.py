"""Readable, self-contained HTML reports; no scripts, remote assets or paths."""
from __future__ import annotations

import html
import json
import math
import re
from collections.abc import Mapping

from benchmarks import AWARD_TIERS, validate_semantic_review


_STATUS = {"fail": "需修改", "manual": "待确认", "pass": "本项已通过"}
_ROLE = {"rules": "比赛通知", "submission": "提交文件", "benchmark": "导入样例", "detection": "检测报告"}
_CHECK = {"required_file": "必交文件", "filename_pattern": "文件命名", "max_size_mb": "文件大小上限（MB）", "max_pages": "页数上限", "page_size": "纸张尺寸", "body_font": "正文字体", "body_font_size": "正文字号（pt）", "line_spacing": "正文行距倍数", "margin_top": "上页边距（cm）", "margin_right": "右页边距（cm）", "margin_bottom": "下页边距（cm）", "margin_left": "左页边距（cm）", "required_section": "必要章节"}
_BINDING = {"current": "已关联当前版本", "stale": "关联已过期", "invalid": "关联无效", "unbound": "未确认关联"}
_ORDER = {"fail": 0, "manual": 1, "pass": 2}
_GROUP_TITLES = {"page_size": "页面尺寸检查", "body_font": "正文字体检查", "body_font_size": "正文字号检查", "line_spacing": "正文行距检查", "margins": "页边距检查"}
_SIDES = {"margin_top": "上边距", "margin_right": "右边距", "margin_bottom": "下边距", "margin_left": "左边距"}
_REQUIREMENT_STATUS = {"pass": "通过", "fail": "不通过", "manual": "待核查"}
_REQUIREMENT_NAMES = {**_CHECK, "max_size_mb": "文件大小", "max_pages": "页数", "body_font_size": "正文字号", "line_spacing": "正文行距"}


def _requirement_category(title):
    if title in {'文件大小', '格式要求', '文件命名', '署名 / 匿名', '提交材料', '内容要求', '其他要求'}:
        return title
    for pattern, category in [(r'文件大小', '文件大小'), (r'文件命名', '文件命名'),
                              (r'署名|匿名|签字|盖章', '署名 / 匿名'),
                              (r'必交文件|支撑材料|源程序', '提交材料'),
                              (r'必要章节|引用|参考文献', '内容要求'),
                              (r'文件格式|打包|纸张|页数|页边距|装订|字体|字号|行距|封面|承诺书|编号页|正文|摘要|页码', '格式要求')]:
        if re.search(pattern, title):
            return category
    return '其他要求'


def _requirement_topic(text):
    """Name a candidate requirement without inferring that it passed or applies."""
    categories = [
        (r"署名|匿名|签名|签字|盖章|参赛者身份|所在学校|学校名称|作者姓名|队员姓名", "署名 / 匿名 / 签字"),
        (r"文件名|文件名称|命名|重命名", "文件命名"),
        (r"页边距|装订", "页边距 / 装订"),
        (r"文件格式|格式为|后缀|压缩|PDF或者Word|PDF或Word", "文件格式 / 打包"),
        (r"文件大小|MB|兆字节", "文件大小"),
        (r"字号|字体|行距|颜色|宋体|黑体|仿宋|楷体|小四|Times New Roman", "字体 / 字号 / 行距"),
        (r"承诺书|编号专用页|封面", "封面 / 承诺书 / 编号页"),
        (r"源程序|支撑材料|数据资料|源代码", "支撑材料 / 源程序"),
        (r"参考文献|引用他人|引用处|引注", "引用 / 参考文献"),
        (r"摘要|页数|页码|正文|附录", "正文 / 摘要 / 页码"),
        (r"截止|提交时间|报名时间|提交方式|提交渠道", "提交时间 / 方式"),
    ]
    for pattern, title in categories:
        if re.search(pattern, text, re.I):
            return title
    return "其他参赛要求"


def _requirement_text(rule):
    value = _plain_value(rule.get("value"))
    check = rule.get("check")
    templates = {"required_file": "须包含匹配 {value} 的文件", "filename_pattern": "文件名须匹配 {value}",
                 "max_size_mb": "单个文件不超过 {value} MB", "max_pages": "不超过 {value} 页",
                 "page_size": "纸张尺寸为 {value}", "body_font": "正文字体为 {value}",
                 "body_font_size": "正文字号为 {value} pt", "line_spacing": "正文行距为 {value} 倍",
                 "required_section": "须包含章节：{value}"}
    if check in _SIDES:
        return f"{_SIDES[check]}为 {value} cm"
    return templates.get(check, "{value}").format(value=value)


def _e(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def _mapping(value):
    return value if isinstance(value, Mapping) else {}


def _items(value):
    return value if isinstance(value, (list, tuple)) else []


def _records(value):
    return [item for item in _items(value) if isinstance(item, Mapping)]


def _plain_value(value):
    """Describe rule/check values without dumping arbitrary private metadata."""
    if value is None or value == "":
        return "未提供"
    if isinstance(value, Mapping):
        return "；".join(f"{key}：{_plain_value(part)}" for key, part in value.items() if not str(key).startswith("_") and str(key).lower() not in {"token", "authorization", "password"}) or "未提供"
    if isinstance(value, (list, tuple)):
        return "、".join(_plain_value(part) for part in value) or "未提供"
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value)


def _key(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _status(item):
    return item.get("status") if item.get("status") in _STATUS else "manual"


def _group_status(checks):
    return min((_status(c) for c in checks), key=_ORDER.get, default="manual")


def _check_groups(checks, rules=()):
    """Group presentation only; keep every rule, result and source in its batch."""
    rule_types = {r.get("id"): r.get("check") for r in _records(rules)}
    groups = {}
    for check in checks:
        kind = rule_types.get(check.get("rule_id"))
        kind = "margins" if kind in _SIDES else kind
        # Unknown checks only share a card when their rule and title match.
        family = kind if kind in _GROUP_TITLES else (check.get("rule_id"), check.get("title"))
        key = _key([check.get("file"), family])
        groups.setdefault(key, {"title": _GROUP_TITLES.get(kind) or check.get("title") or "检查事项", "checks": []})["checks"].append(check)
    return sorted(groups.values(), key=lambda group: _ORDER[_group_status(group["checks"])])


def _locations(checks):
    """Compress consecutive positions without inventing unobserved pages/paragraphs."""
    locations = list(dict.fromkeys(str(c.get("location") or "文件级") for c in checks))
    parts = [re.fullmatch(r"(.*?)(\d+)(\s*(?:页|段|节)?)", loc) for loc in locations]
    if parts and all(parts) and len({(m[1], m[3]) for m in parts}) == 1:
        numbers = sorted({int(m[2]) for m in parts})
        runs = []
        start = end = numbers[0]
        for number in numbers[1:]:
            if number == end + 1:
                end = number
            else:
                runs.append(str(start) if start == end else f"{start}–{end}")
                start = end = number
        runs.append(str(start) if start == end else f"{start}–{end}")
        return parts[0][1] + "、".join(runs) + parts[0][3]
    return "；".join(locations)


def _counts(checks):
    return " · ".join(f"{label} {sum(_status(c) == status for c in checks)}" for status, label in [("pass", "通过"), ("fail", "需修改"), ("manual", "待确认")])


def _check_details(checks, rules=()):
    """Keep the full original evidence in an offline native disclosure."""
    rule_types = {r.get("id"): r.get("check") for r in _records(rules)}
    rows = []
    for check in sorted(checks, key=lambda c: _ORDER[_status(c)]):
        title = _SIDES.get(rule_types.get(check.get("rule_id"))) or check.get("title") or "检查事项"
        rows.append(f'<tr data-check-id="{_e(check.get("id"))}"><td><span class="badge {_status(check)}">{_STATUS[_status(check)]}</span><br>{_e(check.get("rule_id"))} · {_e(title)}</td><td>{_e(check.get("location") or "文件级")}</td><td>{_e(_plain_value(check.get("actual")))}</td><td>{_e(_plain_value(check.get("expected")))}</td><td>{_e(check.get("action") or "请结合官方要求人工核对。")}</td></tr>')
    return f'<details class="check-details"><summary>展开全部 {len(checks)} 条检查明细</summary><div class="table-scroll"><table class="check-table"><thead><tr><th scope="col">结果 / 规则</th><th scope="col">位置</th><th scope="col">实际</th><th scope="col">要求</th><th scope="col">建议</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></details>'


def _check_summary(checks, rules=()):
    rule_types = {r.get("id"): r.get("check") for r in _records(rules)}
    batches = {}
    for check in checks:
        # Different requirements or source versions never share a conclusion.
        key = _key([check.get("rule_id"), check.get("title"), check.get("expected"), check.get("source")])
        batches.setdefault(key, []).append(check)
    result = f'<p class="check-counts">共 {len(checks)} 条检查记录 · {_counts(checks)}</p>' if len(checks) > 1 else ""
    for batch in sorted(batches.values(), key=lambda rows: _ORDER[_group_status(rows)]):
        first = batch[0]
        title = _SIDES.get(rule_types.get(first.get("rule_id"))) or first.get("title") or "检查事项"
        heading = f'<h4>{_e(title)} <span class="muted">{_e(first.get("rule_id"))}</span></h4>' if len(batches) > 1 else ""
        result += f'<div class="check-batch">{heading}<dl class="facts"><dt>要求</dt><dd>{_e(_plain_value(first.get("expected")))}</dd></dl>'
        observations = {}
        for check in batch:
            actual = _plain_value(check.get("actual"))
            if check.get("title") in {"正文字体检查", "正文字号检查", "正文行距检查"}:
                actual = actual.partition("；片段：")[0]
            observations.setdefault((_status(check), actual, str(check.get("action") or "请结合官方要求人工核对。")), []).append(check)
        shown_pass = 0
        hidden_pass = 0
        for (status, actual, action), observed in sorted(observations.items(), key=lambda row: _ORDER[row[0][0]]):
            if status == "pass" and shown_pass >= 3:
                hidden_pass += len(observed)
                continue
            shown_pass += status == "pass"
            unit = "页" if all(re.fullmatch(r"PDF 第 \d+ 页", str(c.get("location"))) for c in observed) else "条"
            count = f" · {len(observed)} {unit}" if len(checks) > 1 else ""
            result += f'<div class="observation {status}"><p><span class="badge {status}">{_STATUS[status]}{count}</span> <strong>{_e(_locations(observed))}</strong></p><p>实际：{_e(actual)}</p><p class="muted">{_e(action)}</p></div>'
        if hidden_pass:
            result += f'<p class="muted">另有 {hidden_pass} 条已通过记录，实际值与位置见下方明细。</p>'
        result += '</div>'
    if len(checks) > 1:
        result += _check_details(checks, rules)
    return result


class _Report:
    def __init__(self, state):
        self.state = _mapping(state)
        self.documents = _records(self.state.get("documents"))
        self.docs = {}
        self.doc_anchors = {}
        self.segment_anchors = {}
        for dn, doc in enumerate(self.documents, 1):
            did = str(doc.get("id", ""))
            self.docs.setdefault(did, doc)
            self.doc_anchors.setdefault(did, f"document-{dn}")
            for sn, segment in enumerate(_records(doc.get("segments")), 1):
                self.segment_anchors.setdefault((did, str(segment.get("id", ""))), f"source-{dn}-{sn}")

    def document_link(self, did, label=None):
        did = str(did if did is not None else "")
        doc = self.docs.get(did, {})
        label = label or doc.get("name") or "查看原文"
        anchor = self.doc_anchors.get(did)
        return f'<a href="#{anchor}">{_e(label)}</a>' if anchor else _e(label)

    def refs(self, refs):
        blocks = []
        for ref in _records(refs):
            did = str(ref.get("document_id", ref.get("doc_id", "")))
            sid = str(ref.get("segment_id", ""))
            doc = self.docs.get(did)
            quote = str(ref.get("quote", ""))
            anchor = self.segment_anchors.get((did, sid))
            location = ref.get("location", "")
            if doc and not anchor:
                for segment in _records(doc.get("segments")):
                    if quote and quote in str(segment.get("text", "")):
                        anchor = self.segment_anchors.get((did, str(segment.get("id", ""))))
                        location = location or segment.get("location", "")
                        break
            if doc:
                anchor = anchor or self.doc_anchors.get(did)
            label = (doc or {}).get("name") or ref.get("document_name") or "用户补充 / 来源待核对"
            if location:
                label = f"{label} · {location}"
            link = f'<a href="#{anchor}">{_e(label)} ↗</a>' if anchor else _e(label)
            blocks.append(f'<blockquote class="quote"><p>{_e(quote or "未提供原文引句")}</p><footer>{link}</footer></blockquote>')
        return "".join(blocks)

    def requirement_rows(self):
        rules = _records(self.state.get("rules"))
        checks = _records(self.state.get("checks"))
        rows = []
        for rule in rules:
            matched = [check for check in checks if check.get("rule_id") == rule.get("id")]
            active = rule.get("confirmed") is True and rule.get("enabled") is not False
            status = _group_status(matched) if active and matched else "manual"
            scope = rule.get("scope") or "*"
            if not active:
                explanation = "该要求尚未确认或已停用，需要先核对适用范围。"
            elif not matched:
                explanation = "尚无对应检查结果。"
            else:
                explanation = _counts(matched) + "；详见对应文件和位置。"
            rows.append({"id": str(rule.get("id") or len(rows)+1), "title": _REQUIREMENT_NAMES.get(rule.get("check"), rule.get("label") or "补充要求"),
                         "requirement": _requirement_text(rule), "scope": "本批提交文件" if scope == "*" else str(scope),
                         "status": status, "reason": explanation, "checks": matched,
                         "sources": [_mapping(rule.get("source"))] if rule.get("source") else [], "rule_ids": [rule.get("id")]})
        # Natural-language requirements unsupported by a mechanical rule stay visible.
        # Keywords name/route them only; they never decide compliance or applicability.
        seen = set()
        for item in _records(_mapping(self.state.get("coverage")).get("items")):
            if item.get("status") == "excluded" or item.get("synthetic"):
                continue
            linked = [rule for rule in rules if rule.get("id") in _items(item.get("rule_ids"))]
            if item.get("status") == "checked" and linked:
                continue
            source = _mapping(item.get("source"))
            parts = _records(item.get("unresolved_spans")) or [{"quote": source.get("quote")}]
            for part in parts:
                quote = str(part.get("quote") or "").strip()
                title = _requirement_topic(quote)
                obligation = re.search(r"必须|须|应|不得|不能|禁止|不超过|至少|要求|请勿|参赛队", quote)
                short_identity = title == "署名 / 匿名 / 签字" and re.search(r"署名|匿名|签名|签字|盖章", quote)
                if not quote or (title == "其他参赛要求" and not obligation) or (len(quote) < 10 and not short_identity and not (obligation and title != "其他参赛要求")):
                    continue
                # A scope warning for a font rule is already shown by that rule's
                # pending result; avoid a second row quoting exactly the same clause.
                if title == "字体 / 字号 / 行距" and any(rule.get("check") in {"body_font", "body_font_size", "line_spacing"} and _mapping(rule.get("source")).get("quote") == quote for rule in linked):
                    continue
                key = _key([source.get("document_id", source.get("doc_id")), source.get("segment_id"), quote])
                if key in seen:
                    continue
                seen.add(key)
                rows.append({"id": f"notice-{len(rows)+1}", "title": title, "requirement": quote,
                             "scope": "适用对象与例外按通知原文核对", "status": "manual",
                             "reason": "这部分还没有完整的通过或不通过证据；需继续核查适用范围和提交材料。",
                             "checks": [], "sources": [source], "rule_ids": []})
        if rows and any(doc.get('role') == 'rules' for doc in self.documents):
            for title, pattern in [('文件大小', r'文件大小'), ('文件格式', r'文件格式'), ('文件命名', r'文件命名'), ('署名 / 匿名 / 签字', r'署名|匿名|签字')]:
                if not any(re.search(pattern, row['title']) for row in rows):
                    missing = {'id': f'pending-{len(rows)+1}', 'title': title,
                                 'requirement': '当前材料中尚未整理出这类明确要求。', 'scope': '需核对是否另有补充通知',
                                 'status': 'manual', 'reason': '未识别到要求不等于没有要求；也不会据此判为通过。',
                                 'checks': [], 'sources': [], 'rule_ids': []}
                    file_rules = [r for r in rules if r.get('check') == 'required_file']
                    if title == '文件格式' and file_rules:
                        missing.update(requirement='所需文件类型：' + '、'.join(_plain_value(r.get('value')) for r in file_rules),
                                       scope='本批提交文件', reason='必交文件匹配只核对文件名；文件能否正常打开及内容是否有效仍需确认。',
                                       sources=[_mapping(r.get('source')) for r in file_rules if r.get('source')])
                    rows.append(missing)
        review = _mapping(self.state.get('semantic'))
        assessments = _records(review.get('requirement_reviews'))
        if assessments and not validate_semantic_review(review, self.documents):
            for assessment in assessments:
                category = assessment['category']
                rule_refs = [ref for ref in assessment['refs'] if self.docs[ref['document_id']]['role'] == 'rules']
                for row in rows:
                    notice = row['id'].startswith('notice-') and not row['rule_ids']
                    if ((not notice and _requirement_category(row['title']) != category) or row['status'] != 'manual'
                            or assessment['status'] != 'pass' or not row['sources']):
                        continue
                    # Resolve the exact clause. Partial quotes cannot clear the rest
                    # of a requirement, even when the host checked another part.
                    covered = True
                    for source in row['sources']:
                        did = source.get('document_id', source.get('doc_id'))
                        candidates = [seg for seg in self.docs.get(did, {}).get('segments', [])
                                      if (not source.get('segment_id') or source['segment_id'] == seg['id'])
                                      and (not source.get('location') or source['location'] == seg.get('location'))
                                      and source.get('quote') and source['quote'] in seg['text']]
                        if not any(ref['document_id'] == did and ref['segment_id'] == seg['id']
                                   and source['quote'] in ref['quote'] for seg in candidates for ref in rule_refs):
                            covered = False
                            break
                    if covered:
                        # Keyword routing is only a guess. A validated host review
                        # quoting the entire notice may place it in its real category.
                        if notice:
                            row['title'] = category
                        row['status'] = 'pass'
                        row['reason'] = '人工核查：' + assessment['reason'] + '；原始机械检查记录保留在详细记录中。'
                        row['sources'] = list(row['sources']) + assessment['refs']
                rows.append({'id': f'host-{category}', 'title': category, 'requirement': '人工核查结论',
                             'scope': assessment['scope'], 'status': assessment['status'],
                             'reason': assessment['reason'], 'checks': [], 'sources': assessment['refs'], 'rule_ids': []})
        priority = ['文件大小', '文件格式', '文件命名', '署名', '必交文件', '纸张']
        rows.sort(key=lambda row: next((i for i, title in enumerate(priority) if title in row['title']), len(priority)))
        return rows

    def requirements(self):
        rows = self.requirement_rows()
        if not rows:
            return '<p class="empty">尚未整理出可逐项对照的比赛要求。请先核对通知原文，不能把空表视为通过。</p>'
        grouped = _check_groups(_records(self.state.get("checks")), self.state.get("rules"))
        links = {}
        for index, group in enumerate(grouped, 1):
            for check in group['checks']:
                links.setdefault(check.get('rule_id'), {})[f'#check-{index}'] = check.get('file') or '本批材料'
        details = {}
        for row in rows:
            status = row['status']
            check_links = {}
            for rule_id in row['rule_ids']:
                check_links.update(links.get(rule_id, {}))
            observations = []
            for group in _check_groups(row['checks'], self.state.get('rules')):
                relevant = [c for c in group['checks'] if _status(c) != 'pass'] or group['checks']
                actuals = list(dict.fromkeys(_plain_value(c.get('actual')).partition('；片段：')[0] for c in relevant))
                values = '；'.join(actuals[:3]) + (' 等，完整值见明细' if len(actuals) > 3 else '')
                observations.append(f'<p class="requirement-observation">{_e(relevant[0].get("file") or "提交包")} · {_e(_locations(relevant))}<br>{_e(values)}</p>')
            detail_links = ' · '.join(f'<a href="{anchor}">{_e(label)}的检查明细</a>' for anchor, label in check_links.items())
            source = self.refs(row['sources']) or '<p class="muted">尚未附官方来源，请核对依据。</p>'
            details[id(row)] = f'<article class="requirement-detail" data-requirement-id="{_e(row["id"])}" data-status="{status}"><h4>{_e(row["title"])} <span class="badge {status}">{_REQUIREMENT_STATUS[status]}</span></h4><p>{_e(row["requirement"])}</p><p class="muted">{_e(row["scope"])}</p><p>{_e(row["reason"])}</p>{"".join(observations)}{source}{detail_links}</article>'
        markup = []
        for group in self.requirement_groups(rows):
            status = group['status']
            evidence = ''.join(details[id(row)] for row in group['rows'])
            markup.append(f'<tr class="requirement-row" data-requirement-group="{_e(group["title"])}" data-status="{status}"><th scope="row">{_e(group["title"])}</th><td><span class="badge requirement-status {status}">{_REQUIREMENT_STATUS[status]}</span></td><td><p>{_e(group["brief"])}</p><details class="requirement-evidence"><summary>查看详情</summary>{evidence}</details></td></tr>')
        table = '<div class="table-scroll requirement-table-wrap"><table class="requirement-table"><thead><tr><th scope="col">检查项目</th><th scope="col">结果</th><th scope="col">简要说明</th></tr></thead><tbody>' + ''.join(markup) + '</tbody></table></div>'
        return table

    def requirement_groups(self, rows=None):
        """Summarize categories, retaining every underlying requirement and worst status."""
        buckets = {title: [] for title in ['文件大小', '格式要求', '文件命名', '署名 / 匿名', '提交材料', '内容要求', '其他要求']}
        for row in self.requirement_rows() if rows is None else rows:
            title = row['title']
            category = _requirement_category(title)
            buckets[category].append(row)
        groups = []
        for title, members in buckets.items():
            if not members:
                continue
            status = min((row['status'] for row in members), key=_ORDER.get)
            if status == 'fail':
                failed = list(dict.fromkeys(row['title'] for row in members if row['status'] == 'fail'))
                brief = '不符合：' + '、'.join(failed[:2]) + ('等。' if len(failed) > 2 else '。')
            elif status == 'pass':
                brief = '本类已列出的检查均通过。'
            elif all(not row['sources'] for row in members):
                brief = '尚未确认本届要求。'
            elif any(row['status'] == 'pass' for row in members):
                brief = '部分已通过，仍有要求待核查。'
            else:
                brief = '本类要求尚未核查完整。'
            if title in {'文件大小', '文件命名'} and len(members) == 1 and members[0]['sources']:
                row = members[0]
                if len(row['requirement']) <= 65:
                    brief = row['requirement']
                    values = list(dict.fromkeys(_plain_value(c.get('actual')).split('（', 1)[0].strip() for c in row['checks']))
                    if title == '文件大小' and len(values) == 1 and len(values[0]) <= 24:
                        brief += '；实际 ' + values[0]
            groups.append({'title': title, 'status': status, 'brief': brief, 'rows': members})
        return groups

    def checklist(self):
        checks = _records(self.state.get("checks"))
        if not checks:
            return '<p class="empty">尚无检查记录。请先导入材料、确认本届规则并运行终检；空清单不代表全部合规。</p>'
        cards = []
        rules = self.state.get("rules")
        for n, group in enumerate(_check_groups(checks, rules), 1):
            items = group["checks"]
            status = _group_status(items)
            sources = {_key(c.get("source")): c["source"] for c in items if _mapping(c.get("source"))}
            provenance = '<div class="mini-title">规则来源</div>' + self.refs(list(sources.values())) if sources else '<p class="muted">规则来源未提供，请核对检查依据。</p>'
            rule_ids = "、".join(dict.fromkeys(str(c.get("rule_id") or "未提供") for c in items))
            cards.append(f'''<article class="card check-card {status}" id="check-{n}">
<div class="card-top"><span class="badge {status}">{_STATUS[status]}</span><span class="muted">{_e(rule_ids)}</span></div>
<h3>{_e(group['title'])}</h3><p class="location">{_e(items[0].get('file') or '本批材料')}</p>
{_check_summary(items, rules)}{provenance}</article>''')
        return "".join(cards)

    def rules(self):
        cards = []
        for rule in _records(self.state.get("rules")):
            confirmed = rule.get("confirmed") is True and rule.get("enabled") is not False
            label = "已停用" if rule.get("enabled") is False else ("已确认" if confirmed else "未确认 · 不执行")
            source = _mapping(rule.get("source"))
            cards.append(f'''<article class="card rule-card"><div class="card-top"><span class="badge {'pass' if confirmed else 'manual'}">{label}</span><span class="muted">{_e(rule.get('id'))}</span></div>
<h3>{_e(rule.get('label') or _CHECK.get(rule.get('check'), '补充规则'))}</h3><dl class="facts"><dt>检查项目</dt><dd>{_e(_CHECK.get(rule.get('check'), rule.get('check')))}</dd><dt>要求值</dt><dd>{_e(_plain_value(rule.get('value')))}</dd><dt>适用文件</dt><dd>{_e(rule.get('scope') or '*')}</dd></dl><div class="mini-title">规则来源</div>{self.refs([source]) if source else '<p class="muted">用户补充，未附官方原文。</p>'}</article>''')
        return '<div class="rule-grid">' + "".join(cards) + '</div>' if cards else '<p class="empty">尚无可执行规则。自然语言中尚未提取的要求仍须人工核对。</p>'

    def benchmarks(self):
        data = _mapping(self.state.get("benchmarks"))
        dimensions = _records(data.get("dimensions"))
        notice = data.get("award_notice") or "样例及其获奖信息由用户提供，未独立核实；不能仅凭文件名认定为国一作品。"
        result = f'<p class="callout">{_e(notice)} 关键词只定位线索，不代表质量达标；往届要求须核对是否适用于本届。</p>'
        if not dimensions:
            return result + '<p class="empty">尚未生成对比。请导入有权使用的样例并运行检查；本报告不会编造往届作品。</p>'
        if data.get("status") == "no_benchmarks":
            result += '<p class="empty">本次未导入样例，以下只列本作品线索和待核查问题，不构成优秀作品对比。</p>'
        for dimension in dimensions:
            own = self.refs(dimension.get("submission_refs")) or '<p class="muted">未定位到相关线索，请完整阅读材料和图表核对。</p>'
            sample = self.refs(dimension.get("benchmark_refs")) or '<p class="muted">未提供或未定位到对应样例线索。</p>'
            questions = "".join(f'<li>{_e(question)}</li>' for question in _items(dimension.get("questions")))
            result += f'''<article class="card dimension"><h3>{_e(dimension.get('title') or '对比维度')}</h3><div class="two-columns"><div><h4>本作品原文</h4>{own}</div><div><h4>导入样例原文</h4>{sample}</div></div><div class="action"><strong>建议核查</strong><ul>{questions or '<li>请核对双方材料的条件与适用范围。</li>'}</ul></div></article>'''
        limits = "".join(f'<li>{_e(item)}</li>' for item in _items(data.get("limitations")))
        return result + (f'<ul class="muted">{limits}</ul>' if limits else "")

    def metric(self, metric, title, demo=False):
        metric = _mapping(metric)
        status = metric.get("status", "unmeasured")
        value = metric.get("value")
        if status == "reported" and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= 100:
            display = f"{value:g}%"
            detail = "报告原指标" if metric.get("measure") != "probability" else "概率指标，不是文章中 AI 文字的占比"
        elif status == "qualitative":
            display = metric.get("qualitative") or "定性结果待核对"
            detail = "保留服务商定性原话，未换算成百分比"
        elif status == "stale":
            display, detail = "版本已变 · 当前版本未检测", "旧报告不能代表更新后的提交材料"
        elif status == "manual" or status == "reported":
            display, detail = "待确认", "全文指标、数值或口径尚不能确定；请查看原报告"
        else:
            display, detail = "未检测", "未关联有效结果，或尚未识别到此项全文指标"
        if demo:
            detail = "虚构演示值 · 不能用于真实参赛结论。" + detail
        label = metric.get("label")
        return f'''<div class="metric"><span class="mini-title">{_e(title)}</span><strong>{_e(display)}</strong>{f'<span class="metric-label">{_e(label)}</span>' if label else ''}<p class="muted">{_e(detail)}</p>{self.refs(metric.get('refs'))}</div>'''

    def bindings(self, bindings):
        rows = []
        for binding in _records(bindings):
            status = binding.get("status", "unbound")
            label = _BINDING.get(status, "关联待核对")
            report = self.document_link(binding.get("report_id"), "报告原文")
            target = self.document_link(binding.get("target_id"), "提交文件原文")
            rows.append(f'<li><strong>{_e(label)}</strong> · {report} → {target}<br><span class="muted">{_e(binding.get("message") or "仅记录已确认的关联，未独立核验报告真伪。")}</span></li>')
        return '<ul class="binding-list">' + "".join(rows) + '</ul>' if rows else '<p class="muted">尚无确认的送检版本关联。</p>'

    def detections(self):
        data = _mapping(self.state.get("detections"))
        targets = _records(data.get("documents"))
        if not targets:
            targets = [{"id": doc.get("id"), "name": doc.get("name"), "metrics": {}} for doc in self.documents if doc.get("role") == "submission"]
        result = '<p class="callout">查重与 AIGC 分开呈现。数值是导入报告声称的原指标，报告真伪及赛事认可须另行核验；没有检测结果不会显示为 0%。</p><h3 class="subheading">当前提交版本的检测状态</h3>'
        for target in targets:
            metrics = _mapping(target.get("metrics"))
            result += f'<article class="card"><h4>{self.document_link(target.get("id"), target.get("name") or "提交文件")}</h4><div class="two-columns">{self.metric(metrics.get("plagiarism"), "文本重复")}{self.metric(metrics.get("ai"), "AIGC")}</div>{self.bindings(target.get("bindings"))}</article>'
        if not targets:
            result += '<p class="empty">尚未导入提交文件，无法关联检测版本。</p>'
        result += '<h3 class="subheading">导入报告的原始指标</h3><p class="muted">这里保留原报告数值；未关联、过期或虚构报告不会据此成为当前作品的检测结论。</p>'
        reports = _records(data.get("reports"))
        for report in reports:
            demo = report.get("is_demo") is True
            metrics = _mapping(report.get("metrics"))
            bindings = [binding for binding in _records(data.get("bindings")) if binding.get("report_id") == report.get("id")]
            warnings = "".join(f'<li>{_e(item)}</li>' for item in _items(report.get("warnings")))
            badge = '<span class="badge fail">虚构演示报告</span>' if demo else '<span class="badge manual">原报告 · 未独立验真</span>'
            result += f'''<article class="card detection-report"><div class="card-top">{badge}</div><h4>{self.document_link(report.get('id'), report.get('source_name') or '检测报告')}</h4><p class="location">服务商：{_e(report.get('provider') or '未识别')} · 报告编号：{_e(report.get('report_id') or '未提取到')}</p><div class="two-columns">{self.metric(metrics.get('plagiarism'), '文本重复原指标', demo)}{self.metric(metrics.get('ai'), 'AIGC 原指标', demo)}</div>{self.bindings(bindings)}{f'<ul class="muted">{warnings}</ul>' if warnings else ''}</article>'''
        return result if reports else result + '<p class="empty">未导入或未解析检测报告。</p>'

    def coverage_records(self, items):
        """Keep the original decisions accessible without presenting them as pass/fail."""
        labels = {"checked":"已核对范围", "manual":"仍需确认", "uncovered":"尚未逐项核对", "excluded":"无需检查或不适用"}
        result = ''
        for item in items:
            status = item.get("status", "manual")
            css = "info" if status == "checked" else "neutral" if status == "excluded" else "manual"
            source = _mapping(item.get("source"))
            linked = '、'.join(str(v) for v in _items(item.get("rule_ids"))) or '尚未关联机械规则'
            spans = ''.join(f'<li>{_e(span.get("quote"))}</li>' for span in _records(item.get("unresolved_spans")))
            unresolved = '<p class="mini-title">仍需核对的原文范围</p><ul>' + spans + '</ul>' if spans else ''
            decisions = ''
            basis_labels = {'mechanical':'逐项检查','semantic':'内容审查','non_requirement':'通知背景','not_applicable':'适用范围'}
            for evidence in _records(item.get('evidence')):
                if evidence.get('kind') != 'host_decision':
                    continue
                decisions += f'<div class="action"><strong>范围核对 · {_e(basis_labels.get(evidence.get("basis"),"待核对"))}</strong><p>{_e(evidence.get("reason"))}</p></div>'
                decisions += self.refs([evidence.get('source')]) + self.refs(evidence.get('evidence_refs'))
                check_ids = _items(evidence.get('check_ids'))
                checks = [c for c in _records(self.state.get('checks')) if c.get('id') in check_ids]
                if checks:
                    for group in _check_groups(checks, self.state.get('rules')):
                        rows = group['checks']
                        decisions += f'<p class="muted">{_e(rows[0].get("file"))} · {_e(group["title"])} · {_counts(rows)}</p>' + _check_details(rows, self.state.get('rules'))
                findings = _records(_mapping(self.state.get('semantic')).get('findings'))
                for index in _items(evidence.get('finding_indices')):
                    if type(index) is int and 0 <= index < len(findings):
                        finding = findings[index]
                        decisions += f'<p><strong>对应内容审查：{_e(finding.get("title"))}</strong></p>' + self.refs(finding.get('refs'))
            result += f'<article class="coverage-record" data-coverage-id="{_e(item.get("id"))}"><div class="card-top"><span class="badge {css}">{_e(labels.get(status,"仍需确认"))}</span><span class="muted">{_e(item.get("id"))}</span></div>{self.refs([source])}<p>{_e(item.get("reason"))}</p><p class="muted">关联规则：{_e(linked)}</p>{decisions}{unresolved}</article>'
        return result

    def coverage(self):
        data = _mapping(self.state.get("coverage"))
        items = _records(data.get("items"))
        if not items:
            return '<p class="empty">还没有逐条核对比赛通知的记录，暂时无法说明哪些要求已经查全。终检清单里已有的通过结果只代表对应检查项。</p>'
        pending = [item for item in items if item.get("status") not in {"checked", "excluded", "uncovered"}]
        unchecked = [item for item in items if item.get("status") == "uncovered"]
        completed = [item for item in items if item.get("status") in {"checked", "excluded"}]
        result = '<p class="callout"><strong>这部分用来防止漏查。</strong>例如，纸张尺寸已经通过，页边距可能还没查完。下面说明还缺哪些核对；已发现的错误和通过结果请看<a href="#checklist">终检清单</a>。</p>'
        result += f'<p class="coverage-counts">仍需确认 <strong>{len(pending)}</strong> 段 · 尚未逐项核对 <strong>{len(unchecked)}</strong> 段</p><p class="muted">数量按通知原文段落统计，其中可能包含说明文字、表格栏位；不等于要求条数，也不等于违规或问题数。</p>'
        for item in pending:
            source = _mapping(item.get("source"))
            spans = _records(item.get("unresolved_spans"))
            remaining = self.refs([dict(source, quote=span.get("quote")) for span in spans]) if spans else self.refs([source])
            explanation = '这份通知还有未读完整的部分，需要查看原文件或补充清晰版后再查。' if item.get("synthetic") else '现有记录还不能证明这段要求已经查全。下面是仍需核对的内容：'
            result += f'<article class="card coverage-pending"><div class="card-top"><span class="badge manual">还需核对</span></div><p>{explanation}</p>{remaining}<details class="check-details"><summary>查看这项的核对记录与依据</summary><div class="disclosure-body">{self.coverage_records([item])}</div></details></article>'
        if unchecked:
            result += f'<details class="check-details coverage-unchecked"><summary>还有 {len(unchecked)} 段通知原文尚未逐项核对，展开查看</summary><div class="disclosure-body"><p>先确认这些内容是否适用于本次提交，再补做相应检查。保留在这里是提醒可能漏查，不是判定作品不合格。</p>{self.coverage_records(unchecked)}</div></details>'
        if not pending and not unchecked:
            result += '<p class="callout">现有记录中没有待补查的通知段落。仍需查看终检清单中的失败项，并核对未提供的文件或其他通知。</p>'
        if completed:
            checked = sum(item.get('status') == 'checked' for item in completed)
            result += f'<details class="check-details coverage-completed"><summary>已核对范围 {checked} 段 · 无需检查或不适用 {len(completed)-checked} 段，展开记录</summary><div class="disclosure-body"><p>“已核对范围”只表示这段要求已纳入检查，结果仍可能是需修改；不表示作品通过。</p>{self.coverage_records(completed)}</div></details>'
        return result

    def semantic(self):
        data = _mapping(self.state.get("semantic"))
        if not data:
            return '<p class="empty">内容尚未审查，当前只有文件与格式检查。</p>'
        result = ''
        findings = _records(data.get("findings"))
        order = {"high": 0, "medium": 1, "low": 2}
        for index, finding in sorted(enumerate(findings), key=lambda row: order.get(row[1].get("severity"), 1)):
            severity = finding.get("severity")
            label = {"high": "优先处理", "medium": "建议核查", "low": "可选优化"}.get(severity, "待核查")
            brief = _mapping(finding.get('brief'))
            title = brief.get('title') or finding.get('title')
            action = brief.get('action') or finding.get('action')
            css = 'fail' if severity == 'high' else 'neutral' if severity == 'low' else 'manual'
            complete = f'<p><strong>{_e(finding.get("title"))}</strong></p><p>{_e(finding.get("action"))}</p>'
            result += f'<article class="finding" data-finding-index="{index}"><div class="finding-heading"><span class="badge {css}">{label}</span><h3>{_e(title)}</h3></div><p class="finding-action{ " concise" if brief else ""}">{_e(action)}</p><details class="finding-evidence"><summary>完整建议与依据</summary><div class="disclosure-body">{complete}{self.refs(finding.get("refs"))}</div></details></article>'
        if not findings:
            result += '<p class="empty">未发现有充分依据的问题，不代表全部合规。</p>'
        return result + f'<details class="review-scope"><summary>本次审查范围</summary><p>{_e(data.get("summary"))}</p></details>'

    def award_prediction(self):
        semantic = _mapping(self.state.get('semantic'))
        if 'award_prediction' not in semantic and not (self.state.get('math_audit') or self.state.get('review_profile') == 'math-modeling'):
            return ''
        prediction = _mapping(semantic.get('award_prediction'))
        tier = prediction.get('tier')
        if not isinstance(tier, str) or tier not in AWARD_TIERS:
            tier = 'insufficient'
            prediction = {'basis': '尚未完成整篇论文的获奖水平评估。', 'gap': '阅读完整论文、题目及关键结果后补充预测。', 'refs': []}
        evidence = self.refs(prediction.get('refs'))
        disclosure = f'<details class="finding-evidence"><summary>查看预测依据</summary><div class="disclosure-body">{evidence}</div></details>' if evidence else ''
        return f'<section id="award"><h2>参考获奖预测</h2><article class="award-card" data-award-tier="{tier}"><p class="award-tier">{AWARD_TIERS[tier]}</p><p><strong>依据：</strong>{_e(prediction.get("basis"))}</p><p><strong>{"待补材料" if tier == "insufficient" else "优先提升"}：</strong>{_e(prediction.get("gap"))}</p><p class="muted">主观预估，仅供修改参考，不代表评审结果。</p>{disclosure}</article></section>'

    def detection_status(self):
        metrics = [metric for target in _records(_mapping(self.state.get('detections')).get('documents'))
                   for metric in _mapping(target.get('metrics')).values() if isinstance(metric, Mapping)]
        statuses = {metric.get('status') for metric in metrics}
        if statuses & {'reported', 'qualitative', 'manual'}:
            return '查看当前版本结果'
        if 'stale' in statuses:
            return '旧报告已过期，当前版待检测'
        return '未检测'

    def math_audit(self):
        data = _mapping(self.state.get('math_audit'))
        result = f'<p class="callout">{_e(data.get("notice"))}</p>'
        for observation in _records(data.get('observations')):
            if observation.get('readable'):
                metrics = f'已提取 {observation.get("character_count")} 字符 · 平均句长 {observation.get("mean_sentence_length")} · 长句 {observation.get("long_sentence_count")} 句'
            else:
                metrics = '未取得可统计文字，需原图或OCR核对'
            result += f'<p><strong>{_e(observation.get("name"))}</strong><br>{_e(metrics)}<br><span class="muted">{_e(observation.get("scope"))}</span></p>'
            fields = [('句子数','sentence_count'),('段落数','paragraph_count'),('“的”字数','de_count'),('“的”字比例','de_ratio'),('段落长度标准差','paragraph_length_std'),('段落长度变异系数','paragraph_length_cv'),('重复段落数','repeated_paragraph_count')]
            rows = ''.join(f'<dt>{_e(label)}</dt><dd>{_e(_plain_value(observation.get(key)))}</dd>' for label, key in fields)
            result += f'<details class="check-details"><summary>文字统计详情</summary><div class="disclosure-body"><dl class="facts">{rows}</dl><p>词组计数：{_e(_plain_value(observation.get("phrase_counts")))}</p></div></details>'
        for key, title in [('style','AI痕迹与表达预查'), ('ai_compliance','AI使用合规核对'), ('quality','论文质量与奖项参考')]:
            items = _records(data.get(key))
            body = ''
            for item in items:
                candidates = self.refs(item.get('candidate_refs')) or '<p class="muted">未定位到候选文字；需继续阅读，不能据此判为缺失。</p>'
                rule_refs = self.refs(item.get('rule_candidates'))
                rules = f'<h4>待确认适用性的规则线索</h4>{rule_refs}' if rule_refs else ''
                body += f'<article class="coverage-record"><strong>{_e(item.get("title"))} · 待审查</strong><p>{_e(item.get("focus"))}</p>{candidates}{rules}</article>'
            result += f'<details class="check-details"><summary>{title} · {len(items)} 个审查方向</summary><div class="disclosure-body">{body}</div></details>'
        return result + f'<p class="muted">{_e(_mapping(data.get("award_reference")).get("message"))}</p>'

    def sources(self):
        cards = []
        for dn, doc in enumerate(self.documents, 1):
            title = doc.get("name") or "未命名材料"
            warnings = "".join(f'<li>{_e(item)}</li>' for item in _items(doc.get("warnings")))
            source_url = doc.get("source_url")
            metadata = f'<p class="location">{_e(_ROLE.get(doc.get("role"), "材料"))} · 材料编号 {_e(doc.get("id"))}</p><p class="fingerprint"><strong>SHA256</strong> {_e(doc.get("sha256") or "未计算")}</p>'
            if source_url:
                metadata += f'<p class="source-url">来源网页：{_e(source_url)}</p>'
            if warnings:
                metadata += f'<ul class="muted">{warnings}</ul>'
            segments = []
            for sn, segment in enumerate(_records(doc.get("segments")), 1):
                segments.append(f'<div class="source-segment" id="source-{dn}-{sn}"><div class="mini-title">{_e(segment.get("location") or "未提供位置")} · {_e(segment.get("id"))}</div><p class="source-text">{_e(segment.get("text"))}</p></div>')
            if not segments:
                segments.append('<p class="empty">此文件没有可定位的文字片段；附件内容、扫描页或读取失败部分需另行核对。</p>')
            cards.append(f'<article class="card document-card" id="document-{dn}"><h3>{_e(title)}</h3>{metadata}{"".join(segments)}</article>')
        return "".join(cards) or '<p class="empty">本次没有导入材料。</p>'


_STYLE = """
.requirement-detail{padding:18px 0;border-top:1px solid var(--line);margin-top:16px}.requirement-detail h4{margin-bottom:8px}.requirement-detail h4 .badge{margin-left:6px}.requirement-detail .quote{margin:10px 0}.requirement-detail .muted{font-size:12px}
.requirement-table-wrap{border:1px solid var(--line);border-radius:12px;background:white;margin:18px 0}.requirement-table{border-collapse:collapse;width:100%;min-width:760px;font-size:14px;table-layout:fixed}.requirement-table th,.requirement-table td{padding:16px 14px;text-align:left;vertical-align:top;border-bottom:1px solid var(--line);overflow-wrap:anywhere}.requirement-table thead th{background:#eaf2ec;font-size:13px}.requirement-table th:nth-child(1){width:19%}.requirement-table th:nth-child(2){width:15%}.requirement-table th:nth-child(3){width:66%}.requirement-table th[scope=row]{font-size:15px}.requirement-table p{margin:0 0 7px}.requirement-table .requirement-status{font-size:17px;padding:6px 12px;border:1px solid currentColor;border-radius:8px;white-space:nowrap;font-weight:800}.requirement-observation{font-size:12px;color:var(--muted)}.requirement-evidence{margin-top:10px}.requirement-evidence>summary{cursor:pointer;color:#176b61;font-size:13px;font-weight:650}.requirement-row[data-status=fail]{background:#fff8f5}.requirement-row:last-child>th,.requirement-row:last-child>td{border-bottom:0}@media(max-width:700px){.requirement-table{min-width:0;table-layout:auto}.requirement-table thead{display:none}.requirement-table,.requirement-table tbody,.requirement-table tr,.requirement-table th,.requirement-table td{display:block;width:100%!important}.requirement-table tr{padding:12px;border-bottom:2px solid var(--line)}.requirement-table th,.requirement-table td{border:0;padding:6px}.requirement-table td:nth-child(2){padding-top:10px;padding-bottom:10px}}@media print{.requirement-table{min-width:0;font-size:9pt}.requirement-table td,.requirement-table th{padding:8px}.requirement-table .requirement-status{font-size:10pt}}
.check-card>.card-top>.badge{font-size:20px;line-height:1.4;font-weight:800;padding:9px 18px;border-radius:9px;border:1px solid currentColor}.check-card>.card-top>.badge::before{display:inline-block;margin-right:8px;font-weight:900}.check-card>.card-top>.badge.pass::before{content:"✓"}.check-card>.card-top>.badge.fail::before{content:"!"}.check-card>.card-top>.badge.manual::before{content:"?"}.badge.info{background:#edf2f8;color:#395c7e}.badge.neutral{background:#edf0ee;color:#58695f}.coverage-counts{font-size:16px;margin-bottom:6px}.coverage-pending{border-left:4px solid #b0944b}.coverage-pending>.card-top>.badge{font-size:16px;padding:6px 13px}.disclosure-body{padding:16px}.coverage-record{padding:14px 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}.coverage-record:last-child{border-bottom:0}.coverage-record .card-top{margin-bottom:6px}
.check-counts{font-size:14px;font-weight:650;margin:12px 0}.check-batch{margin:12px 0}.check-batch+.check-batch{border-top:1px solid var(--line);padding-top:16px}.check-batch h4{margin-bottom:8px}.observation{padding:10px 14px;margin:8px 0;background:var(--green);border-radius:8px}.observation.fail{background:#fff3ef;border-left:3px solid var(--red)}.observation.manual{background:#fcf7e8;border-left:3px solid #b0944b}.observation p{margin:3px 0;font-size:14px}.observation .muted{font-size:12px}.check-details{margin:16px 0;border:1px solid var(--line);border-radius:8px;overflow:hidden}.check-details>summary{cursor:pointer;padding:11px 14px;color:#176b61;background:#f5f8f3;font-size:13px;font-weight:650}.check-details>summary:focus-visible{outline:2px solid #176b61;outline-offset:-3px}.table-scroll{overflow-x:auto;max-width:100%}.check-table{border-collapse:collapse;width:100%;min-width:640px;font-size:12px}.check-table th,.check-table td{padding:10px 12px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;white-space:pre-wrap;overflow-wrap:anywhere}.check-table th{background:#f5f8f3}.check-table th:nth-child(1){width:19%}.check-table th:nth-child(2){width:14%}.check-table th:nth-child(3){width:29%}.check-table th:nth-child(4){width:13%}.check-table th:nth-child(5){width:25%}
:root{color-scheme:light;--ink:#183630;--muted:#637970;--line:#dce5dd;--paper:#f3f5ef;--green:#eaf2ec;--red:#9a3a32;--amber:#7e6325}*{box-sizing:border-box}html{scroll-behavior:auto}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.75 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}main{max-width:1120px;margin:auto;padding:48px 28px 64px}a{color:#176b61;text-underline-offset:3px;overflow-wrap:anywhere}h1,h2,h3,h4,p{margin-top:0}h1{font-size:38px;line-height:1.3;margin-bottom:15px}h2{font-size:26px;margin:38px 0 18px}h3{font-size:19px;line-height:1.5;margin-bottom:10px}h4{font-size:16px;line-height:1.6;margin-bottom:12px}.eyebrow{font-size:12px;letter-spacing:.18em;font-weight:700;color:#256c5a}.lede{max-width:900px;color:var(--muted)}.muted,.location{font-size:13px;color:var(--muted);overflow-wrap:anywhere}.location{margin-bottom:16px}.statistics{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:26px 0}.stat{background:#fff;border:1px solid var(--line);padding:18px;border-radius:12px}.stat strong{display:block;font-size:32px;line-height:1.2}.stat span{font-size:13px;color:var(--muted)}.stat.fail strong{color:var(--red)}.stat.manual strong{color:var(--amber)}nav{display:flex;flex-wrap:wrap;gap:9px;border-bottom:1px solid var(--line);padding-bottom:24px}nav a{font-size:13px;text-decoration:none;border:1px solid var(--line);border-radius:8px;background:white;padding:7px 13px}.section-intro{color:var(--muted);margin-top:-8px}.card{background:#fff;border:1px solid var(--line);border-radius:12px;padding:23px;margin-bottom:15px;break-inside:avoid;overflow-wrap:anywhere}.check-card{border-left:5px solid #7b9688}.check-card.fail{border-left-color:var(--red)}.check-card.manual{border-left-color:#b0944b}.card-top{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;margin-bottom:12px}.badge{display:inline-block;border-radius:99px;padding:3px 10px;background:#edf2ed;font-size:12px;font-weight:650}.badge.fail{background:#fff0ed;color:var(--red)}.badge.manual{background:#fbf3dd;color:var(--amber)}.badge.pass{background:#eaf3eb;color:#286544}.facts{display:grid;grid-template-columns:90px 1fr;gap:5px 15px;font-size:14px}.facts dt{color:var(--muted)}.facts dd{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}.action{padding:14px 17px;background:var(--green);border-radius:8px;margin:18px 0}.action strong,.mini-title{font-size:12px;font-weight:700;color:#4f6b60}.action p,.action ul{margin:5px 0 0}.quote{border-left:2px solid #b8ccbf;margin:12px 0;padding:4px 0 4px 14px}.quote p{white-space:pre-wrap;overflow-wrap:anywhere;margin:0 0 6px;font-size:14px}.quote footer{font-size:12px;color:var(--muted)}.two-columns{display:grid;grid-template-columns:1fr 1fr;gap:25px}.two-columns>div{min-width:0}.rule-grid{display:grid;grid-template-columns:1fr 1fr;gap:15px}.rule-grid>.card{margin:0}.callout{padding:18px 20px;border:1px solid #d6e3d9;background:#eaf1e7;border-radius:10px}.empty{background:#fff;border:1px dashed #c5d3c8;border-radius:10px;padding:20px;color:var(--muted)}.subheading{margin:26px 0 12px}.metric{border:1px solid var(--line);border-radius:9px;padding:16px;margin-bottom:10px}.metric>strong{display:block;font-size:23px;line-height:1.5;margin:7px 0}.metric-label{display:block;font-size:12px;color:var(--muted)}.metric .muted{margin-bottom:0}.binding-list{font-size:13px;padding-left:20px}.binding-list li{margin-bottom:8px}.fingerprint{font-family:ui-monospace,Consolas,monospace;font-size:12px;overflow-wrap:anywhere;color:#4b645a}.source-url{font-size:12px;overflow-wrap:anywhere}.source-segment{padding:17px 0;border-top:1px solid var(--line);scroll-margin-top:20px;break-inside:auto}.source-segment:target,.document-card:target{background:#fff8df;outline:2px solid #c5a950;outline-offset:5px}.source-text{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px;margin:8px 0 0}.document-card{break-inside:auto}.report-footer{border-top:1px solid var(--line);padding-top:20px;margin-top:32px;font-size:12px;color:var(--muted)}ul{padding-left:22px}@media(max-width:700px){main{padding:28px 16px 40px}h1{font-size:29px}h2{font-size:23px}.statistics{grid-template-columns:1fr 1fr}.two-columns,.rule-grid{grid-template-columns:1fr}.card{padding:18px}.facts{grid-template-columns:72px 1fr;gap:5px 10px}nav a{padding:6px 10px}.stat{padding:15px}.stat strong{font-size:28px}}@media print{@page{size:A4;margin:16mm}body{background:white;font-size:10pt}main{max-width:none;padding:0}h1{font-size:25pt}h2{font-size:18pt;break-after:avoid}h3,h4{break-after:avoid}nav{display:none}.statistics{gap:7px}.stat{padding:10px}.stat strong{font-size:24pt}.card{box-shadow:none;padding:14px;border-radius:4px}.two-columns,.rule-grid{grid-template-columns:1fr}.rule-grid{gap:10px}.source-text,.quote p{font-size:9pt}.muted,.location{font-size:8pt}a{color:inherit}.source-segment:target,.document-card:target{outline:none;background:transparent}.report-footer{font-size:8pt}.action,.callout,.metric{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


_STYLE += """
.award-card{background:#fff;border:1px solid var(--line);border-left:5px solid #648c7b;border-radius:10px;padding:18px 20px;overflow-wrap:anywhere;break-inside:avoid}.award-card>p{margin:0 0 8px;font-size:14px}.award-card>.award-tier{font-size:26px;line-height:1.4;font-weight:750;color:#285c4e;margin-bottom:10px}.award-card>.muted{font-size:12px}.award-card .disclosure-body{padding-top:10px}.award-card[data-award-tier="unlikely"],.award-card[data-award-tier="insufficient"]{border-left-color:#b0944b}.award-card[data-award-tier="unlikely"]>.award-tier,.award-card[data-award-tier="insufficient"]>.award-tier{color:var(--amber)}
main{max-width:1040px;padding-top:30px}header h1{font-size:32px;margin-bottom:5px}header .lede{margin-bottom:18px;font-size:14px}h2{font-size:23px;margin:28px 0 12px}nav{padding-bottom:14px}section>.section-intro{font-size:13px}.requirement-table-wrap{margin:12px 0}.requirement-table th,.requirement-table td{padding:11px 14px}.requirement-evidence{margin-top:4px}.requirement-table p{margin-bottom:3px}.requirement-table .requirement-status{font-size:17px;padding:4px 10px}
.finding{background:white;border:1px solid var(--line);border-radius:10px;margin:10px 0;padding:15px 18px;break-inside:avoid;overflow-wrap:anywhere}.finding-heading{display:flex;align-items:baseline;gap:10px}.finding-heading h3{font-size:17px;line-height:1.5;margin:0}.finding-heading>.badge{white-space:nowrap;font-size:13px;flex-shrink:0}.finding-action{margin:8px 0 5px;font-size:14px}.finding-action:not(.concise){display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}.finding-evidence>summary,.review-scope>summary{cursor:pointer;color:#176b61;font-size:12px}.finding-evidence .disclosure-body{border-top:1px solid var(--line);margin-top:10px;padding:12px 0 0;font-size:14px}.review-scope{font-size:13px;color:var(--muted);margin-top:12px}.review-scope>p{margin:10px 0}
.report-detail{border:1px solid var(--line);border-radius:9px;background:#fff;margin:8px 0}.report-detail>summary{display:flex;align-items:center;gap:9px;cursor:pointer;padding:12px 16px;font-size:14px;font-weight:650}.report-detail>summary::before{content:'▸';color:#176b61}.report-detail[open]>summary::before{content:'▾'}.report-detail>summary::-webkit-details-marker{display:none}.report-detail>summary>span{font-size:12px;font-weight:400;color:var(--muted);margin-left:auto}.report-detail>section{padding:0 16px 16px}.report-detail>section>h2{font-size:18px}.report-detail .statistics{margin:14px 0}.report-detail .stat{padding:12px}.report-detail .stat strong{font-size:24px}.report-footer{margin-top:22px;padding-top:14px}
@media(max-width:700px){main{padding-top:20px}header h1{font-size:27px}.finding{padding:13px}.finding-heading{flex-wrap:wrap;gap:5px}.finding-heading h3{font-size:16px}.report-detail>summary{flex-wrap:wrap}.report-detail>summary>span{margin-left:0}.requirement-table tr{display:grid;grid-template-columns:1fr auto;gap:4px;padding:10px}.requirement-table tr>th,.requirement-table tr>td{width:auto!important;padding:4px}.requirement-table tr>td:nth-child(2){padding:0}.requirement-table tr>td:last-child{grid-column:1/-1}.requirement-table .requirement-status{font-size:16px}}
"""


def render_html(state):
    """Render whitelisted public fields into an offline, source-linked report."""
    report = _Report(state)
    state = report.state
    checks = _records(state.get("checks"))
    counts = {status: sum(item.get("status") == status for item in checks) for status in ("fail", "manual", "pass")}
    submissions = sum(doc.get("role") == "submission" for doc in report.documents)
    stats = "".join(f'<div class="stat {status}"><strong>{count:02d}</strong><span>{label}</span></div>' for status, count, label in [("", len(checks), "检查记录"), ("fail", counts["fail"], "需修改记录"), ("manual", counts["manual"], "待确认记录"), ("pass", counts["pass"], "已通过记录")])
    sections = [
        ("checklist", "02 · 终检清单", "同一文件的同类检查合并展示，需修改和待确认优先；可展开逐页、逐段明细。以下统计仍按原始检查记录计数。", f'<div class="statistics">{stats}</div>' + report.checklist()),
        ("rules", "03 · 规则清单与规则来源", "只按已确认要求执行，保留适用文件、数值、条件和通知版本供核对。", report.rules()),
        ("coverage", "04 · 还有哪些要求没查完", "提交前需要继续核对的内容；这里只说明检查是否完整，不作合格判定。", report.coverage()),
        ("benchmarks", "05 · 优秀作品对比", "需求定义、创新对比、技术方案、实验验证、局限与复用。", report.benchmarks()),
        ("detection", "06 · 查重与 AIGC", "区分当前作品的检测状态和报告原始数值，保留服务商与送检版本关联。", report.detections()),
        ("sources", "08 · 原文片段索引与材料版本", "正文引用可点击回到此处。PDF 为文件物理页；DOCX 为提取段落，不推测排版页码。", report.sources()),
    ]
    if state.get('math_audit'):
        sections.insert(-1, ('math-audit', '07 · 数模专项', '统计只描述提取文字，以下维度仍需结合原文判断。', report.math_audit()))
    coverage = _records(_mapping(state.get('coverage')).get('items'))
    scope_status = '仍有要求待核查' if not coverage or any(item.get('status') not in {'checked','excluded'} for item in coverage) else '核对记录已整理'
    benchmark_status = '已导入参考材料，身份待核实' if any(doc.get('role') == 'benchmark' for doc in report.documents) else '未导入参考作品'
    captions = {'checklist': ('逐项检查记录', f'共 {len(checks)} 条记录'),
                'rules': ('规则原文', '查看具体要求'), 'coverage': ('待核查范围', scope_status),
                'benchmarks': ('优秀作品对比', benchmark_status), 'detection': ('查重与 AIGC', report.detection_status()),
                'sources': ('材料与引用', '查看原文位置')}
    captions['math-audit'] = ('数模专项检查', '写作线索 · AI使用 · 论文质量')
    detail_rows = ''.join(f'<details class="report-detail"><summary>{_e(captions[anchor][0])}<span>{_e(captions[anchor][1])}</span></summary><section id="{anchor}"><h2>{_e(title.split(" · ",1)[1])}</h2><p class="section-intro">{_e(intro)}</p>{body}</section></details>' for anchor, title, intro, body in sections)
    award = report.award_prediction()
    navigation = '<a href="#requirements">检查结果</a><a href="#semantic">修改建议</a>' + ('<a href="#award">获奖预测</a>' if award else '') + '<a href="#details">详细记录</a>'
    content = f'<section id="requirements"><h2>检查结果</h2><p class="section-intro">不通过项先改，待核查项仍需确认。</p>{report.requirements()}</section><section id="semantic"><h2>修改与优化建议</h2>{report.semantic()}</section>{award}<section id="details"><h2>详细记录</h2>{detail_rows}</section>'
    timestamp = state.get("last_run") or "尚未运行终检"
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src 'none'; base-uri 'none'; form-action 'none'"><title>提交前终检报告</title><style>{_STYLE}</style></head>
<body><main><header><h1>提交前终检报告</h1><p class="lede">本次 {submissions} 份提交文件 · 先看结果，再按建议修改。</p></header><nav aria-label="报告目录">{navigation}</nav>{content}<footer class="report-footer">仅检查已提供材料，不代表官方验收。待核查与未检测项目仍需补查。<br>{_e(timestamp)}</footer></main></body></html>'''


def _recheck_evidence(data):
    data = _mapping(data)
    result = ''
    for doc in _records(data.get('documents')):
        result += f'<p><strong>{_e(doc.get("name"))}</strong></p><p class="fingerprint">SHA256 {_e(doc.get("sha256"))}</p>'
    for group in _check_groups(_records(data.get('checks')), data.get('rules')):
        checks = group['checks']
        result += f'<div class="quote"><p><strong>{_e(group["title"])}</strong> · {_STATUS[_group_status(checks)]}</p><p class="location">{_e(checks[0].get("file"))}</p>{_check_summary(checks, data.get("rules"))}</div>'
    for rule in _records(data.get('rules')):
        source = _mapping(rule.get('source'))
        result += f'<p class="muted">规则依据：{_e(source.get("quote"))} · {_e(source.get("location"))}</p>'
    for finding in _records(data.get('findings')):
        result += f'<div class="quote"><p><strong>{_e(finding.get("title"))}</strong></p>'
        for ref in _records(finding.get('refs')):
            result += f'<p>{_e(ref.get("quote"))}</p><p class="muted">{_e(ref.get("document_id"))} / {_e(ref.get("segment_id"))}</p>'
        result += '</div>'
    return result or '<p class="muted">本侧没有可配对的检查证据。</p>'


def render_recheck_html(comparison):
    """Render before/after evidence without treating disappearance as resolution."""
    data = _mapping(comparison)
    groups = [('resolved','已解决','pass'),('persistent','仍存在','fail'),('new','新增','fail'),('uncertain','无法判断','manual')]
    summary = _mapping(data.get('summary'))
    stats = ''.join(f'<div class="stat {css}"><strong>{_e(summary.get(key,0))}</strong><span>{label}</span></div>' for key,label,css in groups)
    sections = ''
    for key,label,css in groups:
        cards = ''
        for item in _records(data.get(key)):
            cards += f'<article class="card"><span class="badge {css}">{label}</span><h3>{_e(item.get("title"))}</h3><p>{_e(item.get("reason"))}</p><p class="muted">{_e(item.get("file_before"))} → {_e(item.get("file_after"))}</p><div class="two-columns"><div><h4>修改前</h4>{_recheck_evidence(item.get("before"))}</div><div><h4>修改后</h4>{_recheck_evidence(item.get("after"))}</div></div></article>'
        body = cards or '<p class="empty">无此类记录。</p>'
        sections += f'<section><h2>{label}</h2>{body}</section>'
    limitations = ''.join(f'<li>{_e(v)}</li>' for v in _items(data.get('limitations')))
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src 'none'; base-uri 'none'; form-action 'none'"><title>修改前后复查 · 交卷前</title><style>{_STYLE}</style></head><body><main><header><p class="eyebrow">交卷前 / RECHECK</p><h1>修改前后复查</h1><p class="callout">{_e(data.get('notice') or '已解决需要同一规则下的明确通过证据。条目消失不能证明问题解决。')}</p></header><div class="statistics">{stats}</div>{sections}<footer class="report-footer"><ul>{limitations}</ul>此报告仅对照所提供的两次材料快照。引用和版本一致不保证官方验收。</footer></main></body></html>'''
