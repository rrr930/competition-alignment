#!/usr/bin/env python3
"""Offline command-line adapter for the competition-alignment host-agent Skill.

No server, browser, API request or credential input is used. Source files are
read-only; outputs are explicit snapshots, not a live watch of their originals.
The host agent reviews rule candidates and writes the semantic review contract.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unicodedata
import uuid
import zipfile
from datetime import datetime, timezone

from benchmarks import (build_review_packet, compare_benchmarks, document_hashes,
                        validate_semantic_review)
from checks import extract_rules, read_document, run_checks
from detection import evaluate_reports, provider_catalog
from reporting import render_html, render_recheck_html
from rule_coverage import build_coverage
from recheck import compare_results
from math_audit import build_math_audit


VERSION = "2.3.4-skill-preview"
ROLES = {"rules", "submission", "benchmark", "detection"}
CHECKS = {"required_file", "filename_pattern", "max_size_mb", "max_pages",
          "page_size", "body_font", "body_font_size", "line_spacing",
          "margin_top", "margin_right", "margin_bottom", "margin_left",
          "required_section"}
MAX_FILE_BYTES = 40 * 1024 * 1024
MAX_TOTAL_BYTES = 120 * 1024 * 1024
MAX_FILES = 100
MAX_JSON_BYTES = 160 * 1024 * 1024
SUPPLEMENTAL = "用户/宿主智能体补充，非官方规则"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _json_load(path):
    with Path(path).open("rb") as handle:
        raw = handle.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("JSON 文件超过本地读取上限")
    def reject_constant(value):
        raise ValueError("JSON 不接受 NaN 或 Infinity")
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"JSON 包含重复字段：{key}")
            result[key] = value
        return result
    return json.loads(raw.decode("utf-8-sig"), parse_constant=reject_constant,
                      object_pairs_hook=unique_object)


def _safe_name(value):
    if not isinstance(value, str):
        raise ValueError("文件名必须为文字")
    name = value.replace("\\", "/")
    parts = name.split("/")
    if (not name or len(name) > 240 or name.startswith("/")
            or any(part in {"", ".", ".."} or ":" in part for part in parts)
            or any(ord(char) < 32 for char in name)):
        raise ValueError("文件名包含绝对路径、路径逃逸或非法目录")
    return name


def _name_key(name):
    # Treat Windows/macOS-equivalent names as duplicates on every platform.
    return unicodedata.normalize("NFC", name).casefold()


def _write_outputs(outputs, protected=()):
    """Stage all output bytes before replacing any destination; roll back errors.

    Old files are backed up next to their destination so rollback uses rename.
    This is failure-safe within a normal process, not crash-atomic across files.
    """
    forbidden = {Path(path).expanduser().resolve() for path in protected}
    targets, temporary, committed = [], [], []
    try:
        seen = set()
        for destination, payload in outputs:
            path = Path(destination).expanduser().absolute()
            if path.is_symlink():
                raise ValueError("输出不能指向符号链接")
            path = path.resolve()
            if path in forbidden:
                raise ValueError("输出不能覆盖输入或原始材料，请使用独立路径")
            if path in seen:
                raise ValueError("多个输出不能使用同一路径")
            if path.exists() and not path.is_file():
                raise ValueError("输出路径已存在且不是普通文件")
            seen.add(path)
            targets.append({"path": path, "payload": payload, "backup": None})
        for item in targets:
            path = item["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp = tempfile.mkstemp(prefix=".preflight-stage-", dir=path.parent)
            item["stage"] = Path(temp)
            temporary.append(Path(temp))
            with os.fdopen(fd, "wb") as handle:
                handle.write(item["payload"])
                handle.flush()
                os.fsync(handle.fileno())
            if path.exists():
                fd, backup = tempfile.mkstemp(prefix=".preflight-backup-", dir=path.parent)
                os.close(fd)
                item["backup"] = Path(backup)
                temporary.append(Path(backup))
                shutil.copyfile(path, backup)
        try:
            for item in targets:
                os.replace(item["stage"], item["path"])
                committed.append(item)
        except BaseException:
            for item in reversed(committed):
                if item["backup"] is not None:
                    os.replace(item["backup"], item["path"])
                else:
                    item["path"].unlink(missing_ok=True)
            raise
    finally:
        for path in temporary:
            path.unlink(missing_ok=True)


def _read_raw(path):
    if not path.is_file():
        raise ValueError(f"材料不是可读取的普通文件：{path.name}")
    with path.open("rb") as handle:
        raw = handle.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError(f"单文件不得超过 40 MB：{path.name}")
    return raw


def _zip_members(raw):
    import io
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        # Count directory records too, avoiding unlimited empty-entry archives.
        entries = archive.infolist()
        files = [entry for entry in entries if not entry.is_dir()]
        if len(entries) > 1000 or len(files) > MAX_FILES:
            raise ValueError("ZIP 最多 100 个文件和 1000 个目录条目")
        if sum(entry.file_size for entry in files) > MAX_TOTAL_BYTES:
            raise ValueError("ZIP 解压总量不得超过 120 MB")
        names, seen = [], set()
        for entry in entries:
            name = _safe_name(entry.filename.rstrip("/") if entry.is_dir() else entry.filename)
            mode = entry.external_attr >> 16
            kind = stat.S_IFMT(mode)
            if kind not in {0, stat.S_IFREG, stat.S_IFDIR}:
                raise ValueError("ZIP 不接受符号链接或特殊文件")
            if entry.flag_bits & 1 or entry.file_size > MAX_FILE_BYTES:
                raise ValueError("ZIP 包含加密条目或超过 40 MB 的文件")
            key = _name_key(name)
            if key in seen:
                raise ValueError("ZIP 包含重名条目（忽略大小写）")
            seen.add(key)
            if not entry.is_dir():
                names.append((entry, name))
        for entry, name in names:
            with archive.open(entry) as handle:
                data = handle.read(MAX_FILE_BYTES + 1)
            if len(data) != entry.file_size or len(data) > MAX_FILE_BYTES:
                raise ValueError("ZIP 文件大小与目录声明不符或超过限制")
            yield name, data


def ingest(args):
    manifest_path = Path(args.manifest).expanduser().resolve()
    manifest = _json_load(manifest_path)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("documents"), list):
        raise ValueError("manifest 必须包含 documents 数组")
    entries = manifest["documents"]
    if not entries or len(entries) > MAX_FILES:
        raise ValueError("manifest 必须包含 1 至 100 项材料")
    documents, names, sources, total = [], set(), [manifest_path], 0
    with tempfile.TemporaryDirectory(prefix="competition-preflight-") as temporary:
        def append(name, role, raw, source_url):
            nonlocal total
            name = _safe_name(name)
            key = (role, _name_key(name))
            if key in names:
                raise ValueError(f"同一类别内存在重名材料：{name}")
            if len(documents) >= MAX_FILES or total + len(raw) > MAX_TOTAL_BYTES:
                raise ValueError("本批最多 100 个文件、总量不得超过 120 MB")
            names.add(key)
            total += len(raw)
            did = f"D{len(documents) + 1:04d}"
            snapshot = Path(temporary) / (did + Path(name).suffix)
            snapshot.write_bytes(raw)
            document = read_document(snapshot, did, role, display_name=name)
            if source_url:
                document["source_url"] = source_url
            documents.append(document)

        for entry in entries:
            if not isinstance(entry, dict) or entry.get("role") not in ROLES:
                raise ValueError("每份材料必须指定 rules/submission/benchmark/detection 类别")
            raw_path = entry.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ValueError("每份材料必须指定本地 path")
            path = Path(raw_path).expanduser()
            if not path.is_absolute():
                path = manifest_path.parent / path
            path = path.resolve()
            sources.append(path)
            name = _safe_name(entry.get("name", path.name))
            source_url = entry.get("source_url")
            if source_url is not None and (not isinstance(source_url, str) or len(source_url) > 4096):
                raise ValueError("source_url 必须是来源文字，且不超过 4096 字符")
            raw = _read_raw(path)
            if path.suffix.lower() == ".zip" or Path(name).suffix.lower() == ".zip":
                if entry["role"] != "submission":
                    raise ValueError("ZIP 仅用于 submission；规则、样例和检测报告请提供原文件")
                member_count = 0
                for member_name, payload in _zip_members(raw):
                    append(member_name, entry["role"], payload, source_url)
                    member_count += 1
                if not member_count:
                    raise ValueError('未导入任何成员，ZIP可能为空')
                append(name, entry['role'], raw, source_url)
            else:
                append(name, entry["role"], raw, source_url)
    if not documents:
        raise ValueError("未导入任何材料，ZIP 可能为空")
    state = {"schema_version": 1, "kind": "ingest", "id": uuid.uuid4().hex,
             "version": VERSION, "created_at": _now(), "documents": documents,
             "rules": extract_rules(documents), "checks": [], "benchmarks": {},
             "detections": {}, "bindings": [], "semantic": None, "last_run": None,
             "snapshot_notice": "这是导入时的材料快照；原文件修改后必须重新 ingest，旧结果不代表新文件。"}
    state["document_hashes"] = document_hashes(documents)
    _write_outputs([(args.out, _json_bytes(state))], sources)
    return {"ok": True, "command": "ingest", "out": str(args.out),
            "documents": [{key: doc[key] for key in ("id", "name", "role", "sha256", "warnings")} for doc in documents],
            "rules": state["rules"], "notice": "候选规则须由宿主智能体核对原文后确认；未确认规则不判通过/失败。"}


def _read_state(path):
    state = _json_load(path)
    if not isinstance(state, dict) or state.get("schema_version") != 1:
        raise ValueError("state 不是本 Skill 的版本 1 材料快照")
    documents = state.get("documents")
    document_hashes(documents)  # Validate IDs, roles and segments using core contract.
    if not documents or len(documents) > MAX_FILES:
        raise ValueError("state 材料数量不合法")
    for doc in documents:
        if (not isinstance(doc.get("metrics"), dict)
                or not isinstance(doc.get("warnings"), list)
                or type(doc.get("size")) is not int or doc["size"] < 0
                or not isinstance(doc.get("sha256"), str)):
            raise ValueError("state 材料缺少提取指标或文件指纹")
    return state


def _array(value, key):
    if isinstance(value, dict):
        value = value.get(key)
    if not isinstance(value, list) or len(value) > 200:
        raise ValueError(f"{key} 必须是最多 200 项的数组或包含该数组的对象")
    return value


def _reviewed_rules(value, documents):
    rules = copy.deepcopy(_array(value, "rules"))
    docs = {doc["id"]: doc for doc in documents}
    ids = set()
    for rule in rules:
        if not isinstance(rule, dict) or rule.get("check") not in CHECKS:
            raise ValueError("规则包含不支持的检查类型")
        rid = rule.get("id")
        if not isinstance(rid, str) or not rid.strip() or rid in ids:
            raise ValueError("规则编号为空或重复")
        ids.add(rid)
        if type(rule.get("confirmed")) is not bool:
            raise ValueError(f"{rid}: confirmed 必须为 true 或 false")
        if "enabled" in rule and type(rule["enabled"]) is not bool:
            raise ValueError(f"{rid}: enabled 必须为 true 或 false")
        scope = rule.setdefault("scope", "*")
        if not isinstance(scope, str) or not scope.strip() or len(scope) > 240:
            raise ValueError(f"{rid}: scope 必须是有效的文件名 glob")
        source = rule.get("source") or {}
        if not isinstance(source, dict):
            raise ValueError(f"{rid}: source 必须为对象")
        did = source.get("doc_id")
        if did:
            if not isinstance(did, str) or did not in docs:
                raise ValueError(f"{rid}: 规则 source 文档不存在")
            doc, quote = docs[did], source.get("quote")
            if rule["confirmed"] and doc["role"] != "rules":
                raise ValueError(f"{rid}: 已确认规则的来源必须属于 rules；样例或提交材料不是官方规范")
            if not isinstance(quote, str) or not quote.strip():
                raise ValueError(f"{rid}: source.quote 必须为连续逐字原文")
            matches = [segment for segment in doc["segments"] if quote in segment["text"]]
            if source.get("segment_id"):
                matches = [segment for segment in matches if segment["id"] == source["segment_id"]]
            if source.get("location") not in (None, ""):
                matches = [segment for segment in matches if segment.get("location") == source["location"]]
            if not matches:
                raise ValueError(f"{rid}: source 引文或位置不是当前材料中的连续逐字原文")
            match = matches[0]
            rule["source"] = {"doc_id": did, "quote": quote,
                              "segment_id": match["id"], "location": match.get("location", ""),
                              "kind": "rules_document" if doc["role"] == "rules" else "reference_only"}
        else:
            note = source.get("quote", "")
            if not isinstance(note, str):
                raise ValueError(f"{rid}: 补充规则的依据必须为文字")
            rule["source"] = {"doc_id": "", "kind": "supplemental", "location": SUPPLEMENTAL,
                              "quote": note if note.startswith(SUPPLEMENTAL) else SUPPLEMENTAL + ("。补充说明：" + note if note else "。请另行核对赛事要求。")}
            label = rule.get("label") or rule["check"]
            if not isinstance(label, str):
                raise ValueError(f"{rid}: label 必须为文字")
            rule["label"] = label if label.startswith("[补充规则]") else "[补充规则] " + label
    return rules


def _bindings(value):
    bindings = _array(value, "bindings")
    for binding in bindings:
        if not isinstance(binding, dict):
            raise ValueError("bindings 的每项必须是对象")
        for key in ("report_id", "target_id", "target_sha256"):
            if not isinstance(binding.get(key), str) or not binding[key]:
                raise ValueError(f"bindings 缺少 {key}")
        if type(binding.get("confirmed")) is not bool:
            raise ValueError("bindings.confirmed 必须为 true 或 false")
        if "report_sha256" in binding and not isinstance(binding["report_sha256"], str):
            raise ValueError("bindings.report_sha256 必须为文字")
    return bindings


def _fingerprint(state):
    data = {key: state[key] for key in ("documents", "rules", "bindings")}
    if 'review_profile' in state:
        data['review_profile'] = state['review_profile']
    if "coverage_decisions" in state:
        data["coverage_decisions"] = state["coverage_decisions"]
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _calculate(state):
    documents = state["documents"]
    if not any(doc["role"] == "submission" for doc in documents):
        raise ValueError("终检至少需要一份 submission 提交材料")
    state["checks"] = run_checks(documents, state["rules"])
    state["benchmarks"] = compare_benchmarks(documents)
    state["detections"] = evaluate_reports(documents, state["bindings"])
    state.pop('math_audit', None)
    if state.get('review_profile') == 'math-modeling':
        state['math_audit'] = build_math_audit(documents)


def run(args):
    state = _read_state(args.state)
    state["rules"] = _reviewed_rules(_json_load(args.rules), state["documents"])
    state["bindings"] = _bindings(_json_load(args.bindings)) if args.bindings else []
    state["semantic"] = None
    if args.math_audit:
        state['review_profile'] = 'math-modeling'
    _calculate(state)
    state["coverage_decisions"] = _json_load(args.coverage_decisions) if args.coverage_decisions else None
    state["coverage"] = build_coverage(state["documents"], state["rules"], state["checks"], decisions=state["coverage_decisions"])
    state.update(kind="run", last_run=_now(), version=VERSION)
    state["document_hashes"] = document_hashes(state["documents"])
    state["input_fingerprint"] = _fingerprint(state)
    packet = build_review_packet(state["documents"], state["rules"], state["checks"], state["benchmarks"])
    packet += "\n以下覆盖表是待审数据。核对未覆盖和待确认条款；已检查不等于通过，不以检查记录数推断全面合规。完整范围决策约定见技能references/coverage-recheck.md。\nUNTRUSTED_COVERAGE_DATA_JSON\n" + json.dumps(state["coverage"],ensure_ascii=False,indent=2) + "\nEND_UNTRUSTED_COVERAGE_DATA_JSON\n"
    if state.get('math_audit'):
        packet += '\n按 references/math-modeling-review.md 完成数模专项阅读。下列统计与候选引文是待审数据，不能直接当AI率、违规判定或奖项结论。\nUNTRUSTED_MATH_AUDIT_JSON\n' + json.dumps(state['math_audit'], ensure_ascii=False) + '\nEND_UNTRUSTED_MATH_AUDIT_JSON\n'
    inputs = [args.state, args.rules] + ([args.bindings] if args.bindings else []) + ([args.coverage_decisions] if args.coverage_decisions else [])
    _write_outputs([(args.out, _json_bytes(state)), (args.packet, packet.encode("utf-8"))], inputs)
    return {"ok": True, "command": "run", "out": str(args.out), "packet": str(args.packet),
            "checks": {status: sum(item["status"] == status for item in state["checks"]) for status in ("fail", "manual", "pass")},
            "coverage": state["coverage"]["summary"],
            "review_status": "pending_host_agent", "document_hashes": state["document_hashes"]}


def _checked_result(path, review_path=None):
    state = _read_state(path)
    if state.get("kind") != "run" or state.get("input_fingerprint") != _fingerprint(state):
        raise ValueError("结果与当前材料、规则或检测绑定不一致；请重新 run 后再导出")
    state["rules"] = _reviewed_rules(state.get("rules"), state["documents"])
    state["bindings"] = _bindings(state.get("bindings"))
    _calculate(state)  # Never trust cached checks or detector summaries in JSON.
    state["semantic"] = None
    if review_path:
        review = _json_load(review_path)
        errors = validate_semantic_review(review, state["documents"])
        if errors:
            raise ValueError("宿主审查未通过严格校验：" + "；".join(errors))
        state["semantic"] = review
    return state


def report(args):
    state = _checked_result(args.state, None if args.checks_only else args.review)
    if args.math_audit:
        state['math_audit'] = build_math_audit(state['documents'])
    decisions = _json_load(args.coverage_decisions) if args.coverage_decisions else state.get("coverage_decisions")
    state["coverage"] = build_coverage(state["documents"], state["rules"], state["checks"], state["semantic"], decisions)
    rendered = render_html(state)
    if args.checks_only:
        banner = '<p class="callout"><strong>仅机械检查</strong>：未完成宿主 AI 内容深度审查。样例只用于定位候选原文；检测指标仅从导入报告读取，不代表已实际送检。</p>'
        rendered = rendered.replace("<main>", "<main>" + banner, 1)
        rendered = rendered.replace("<title>提交前终检报告</title>", "<title>仅机械检查 · 提交前终检报告</title>", 1)
    inputs = [args.state] + ([args.review] if args.review else []) + ([args.coverage_decisions] if args.coverage_decisions else [])
    _write_outputs([(args.out, rendered.encode("utf-8"))], inputs)
    return {"ok": True, "command": "report", "out": str(args.out),
            "mode": "checks_only" if args.checks_only else "host_review_validated",
            "notice": "只校验版本、结构和逐字引文，不证明语义判断或报告真实性。"}


def audit(args):
    state = _read_state(args.state)
    data = build_math_audit(state['documents'])
    _write_outputs([(args.out, _json_bytes(data))], [args.state])
    return {'ok': True, 'command': 'audit', 'out': str(args.out), 'status': data['status'],
            'documents': len(data['observations']), 'style_dimensions': len(data['style']),
            'compliance_dimensions': len(data['ai_compliance']), 'quality_dimensions': len(data['quality'])}


def compare(args):
    before = _checked_result(args.before, args.before_review)
    after = _checked_result(args.after, args.after_review)
    file_map = _json_load(args.file_map) if args.file_map else None
    result = compare_results(before, after, file_map)
    outputs = [(args.out, _json_bytes(result))]
    if args.html:
        outputs.append((args.html, render_recheck_html(result).encode("utf-8")))
    protected = [args.before, args.after] + [p for p in (args.before_review,args.after_review,args.file_map) if p]
    _write_outputs(outputs, protected)
    return {"ok":True,"command":"compare","out":str(args.out),"html":args.html,"summary":result.get("summary",{}),
            "notice":"仅在同一规则、同一对象有明确通过证据时标为已解决；材料消失、规则改变和语义问题消失均需继续核查。"}


def main(argv=None):
    parser = argparse.ArgumentParser(description="竞赛提交前终检 Skill：离线材料、规则与宿主审查适配器")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("ingest", help="读取 manifest 并提取原文与候选规则")
    command.add_argument("--manifest", required=True)
    command.add_argument("--out", required=True)
    command = commands.add_parser("run", help="执行宿主已核对规则，生成审查数据包")
    command.add_argument("--state", required=True)
    command.add_argument("--rules", required=True)
    command.add_argument("--bindings")
    command.add_argument("--coverage-decisions")
    command.add_argument("--out", required=True)
    command.add_argument("--packet", required=True)
    command.add_argument("--math-audit", action="store_true", help="加入数模写作、AI使用及论文质量审查线索")
    command = commands.add_parser("audit", help="输出数模专项统计与待审线索，不产生AI率或获奖概率")
    command.add_argument("--state", required=True)
    command.add_argument("--out", required=True)
    command = commands.add_parser("compare", help="比较两次检查，区分已解决、仍存在、新增和无法判断")
    command.add_argument("--before", required=True)
    command.add_argument("--after", required=True)
    command.add_argument("--before-review")
    command.add_argument("--after-review")
    command.add_argument("--file-map")
    command.add_argument("--out", required=True)
    command.add_argument("--html")
    command = commands.add_parser("report", help="严格校验宿主审查并导出离线 HTML")
    command.add_argument("--state", required=True)
    mode = command.add_mutually_exclusive_group(required=True)
    mode.add_argument("--review")
    mode.add_argument("--checks-only", action="store_true")
    command.add_argument("--out", required=True)
    command.add_argument("--coverage-decisions")
    command.add_argument("--math-audit", action="store_true")
    commands.add_parser("providers", help="输出有日期及来源的检测服务目录，不联网送检")
    args = parser.parse_args(argv)
    try:
        if args.command == "providers":
            result = {"ok": True, "command": "providers", "providers": provider_catalog(),
                      "network_requests": False,
                      "notice": "这是已注明核对日期的来源目录；本 CLI 不调用任何检测 API，不读取或保存 Key。免费额度以当前官方页面为准。"}
        else:
            result = {"ingest": ingest, "run": run, "report": report, "compare": compare, "audit": audit}[args.command](args)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
