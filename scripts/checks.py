"""Evidence-based local submission checks. No macros, network or model calls.

Public API: read_document, extract_rules, run_checks.  PDF page numbers are
physical pages; DOCX locations are paragraphs, never guessed page numbers.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import math
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_BYTES = 40 * 1024 * 1024
MAX_EXPANDED = 80 * 1024 * 1024
MAX_TEXT = 500_000
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = {"w": W[1:-1], "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
FONT_SIZES = {"初号": 42, "小初": 36, "一号": 26, "小一": 24, "二号": 22,
              "小二": 18, "三号": 16, "小三": 15, "四号": 14, "小四": 12,
              "五号": 10.5, "小五": 9, "六号": 7.5, "小六": 6.5}
FONT_NAMES = ["Times New Roman", "Arial", "仿宋_GB2312", "楷体_GB2312", "微软雅黑", "宋体", "黑体", "仿宋", "楷体"]
ALIASES = {"simsun": "宋体", "nsimsun": "宋体", "songti": "宋体", "songtisc": "宋体",
           "stsong": "宋体", "stsonglight": "宋体", "simhei": "黑体", "heiti": "黑体",
           "kaiti": "楷体", "simkai": "楷体", "fangsong": "仿宋", "simfang": "仿宋",
           "microsoftyahei": "微软雅黑", "timesnewromanpsmt": "timesnewroman",
           "timesnewromanpsboldmt": "timesnewroman", "arialmt": "arial"}


def _sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _val(element, attribute="val"):
    return None if element is None else element.get(W + attribute)


def _xml(z, name):
    info = z.getinfo(name)
    if info.file_size > MAX_EXPANDED:
        raise ValueError("Office XML 超过读取上限")
    raw = z.read(name)
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("不读取带 DTD 或实体声明的 XML")
    return ET.fromstring(raw)


def _office(path):
    z = zipfile.ZipFile(path)
    if sum(i.file_size for i in z.infolist()) > MAX_EXPANDED:
        z.close()
        raise ValueError("Office 解压大小超过 80MB")
    if len(z.infolist()) > 5000:
        z.close()
        raise ValueError("Office 部件数量超过读取上限")
    return z


def _font_properties(pr):
    if pr is None:
        return {}
    result = {}
    fonts = pr.find("w:rFonts", NS)
    if fonts is not None:
        for source, target in [("eastAsia", "font_east_asia"), ("ascii", "font_latin"), ("hAnsi", "font_latin")]:
            if _val(fonts, source) and target not in result:
                result[target] = _val(fonts, source)
        # A theme reference is not a font name. Do not pretend it was resolved.
        if _val(fonts, "eastAsiaTheme") and not _val(fonts, "eastAsia"):
            result["font_east_asia"] = None
            result["theme_unresolved"] = True
        if (_val(fonts, "asciiTheme") or _val(fonts, "hAnsiTheme")) and not (_val(fonts, "ascii") or _val(fonts, "hAnsi")):
            result["font_latin"] = None
            result["theme_unresolved"] = True
    size = _number(_val(pr.find("w:sz", NS)))
    if size is not None:
        result["size_pt"] = size / 2
    return result


def _paragraph_properties(pr):
    if pr is None:
        return {}
    result = {}
    spacing = pr.find("w:spacing", NS)
    if spacing is not None:
        n = _number(_val(spacing, "line"))
        mode = _val(spacing, "lineRule") or "auto"
        if n is not None:
            result["line_spacing"] = n / (240 if mode == "auto" else 20)
            result["line_spacing_mode"] = "multiple" if mode == "auto" else mode
    outline = _val(pr.find("w:outlineLvl", NS))
    if outline is not None:
        result["outline_level"] = outline
    return result


def _docx(path, result):
    with _office(path) as z:
        root = _xml(z, "word/document.xml")
        body = root.find("w:body", NS)
        if body is None:
            raise ValueError("DOCX 缺少正文")
        styles_root = _xml(z, "word/styles.xml") if "word/styles.xml" in z.namelist() else ET.Element("styles")
        styles = {s.get(W + "styleId"): s for s in styles_root.findall("w:style", NS)}
        default_style = next((sid for sid, s in styles.items() if s.get(W + "type") == "paragraph" and s.get(W + "default") == "1"), None)
        default_r = _font_properties(styles_root.find("w:docDefaults/w:rPrDefault/w:rPr", NS))
        default_p = _paragraph_properties(styles_root.find("w:docDefaults/w:pPrDefault/w:pPr", NS))
        cache = {}

        def resolve(sid, seen=None):
            if not sid or sid not in styles:
                return ({}, {}, "")
            if sid in cache:
                return cache[sid]
            seen = set() if seen is None else set(seen)
            if sid in seen:
                return ({}, {}, "")
            seen.add(sid)
            element = styles[sid]
            parent = _val(element.find("w:basedOn", NS))
            rp, pp, _ = resolve(parent, seen)
            rp = {**rp, **_font_properties(element.find("w:rPr", NS))}
            pp = {**pp, **_paragraph_properties(element.find("w:pPr", NS))}
            name = _val(element.find("w:name", NS)) or sid
            pp["heading_style"] = pp.get("heading_style", False) or bool(re.search(r"heading|标题|title|subtitle|caption|题注|toc|目录", sid + " " + name, re.I))
            cache[sid] = (rp, pp, name)
            return cache[sid]

        for paragraph_no, p in enumerate(body.findall(".//w:p", NS), 1):
            # Deleted/revision text is not silently accepted as final.
            text = "".join(t.text or "" for t in p.findall(".//w:t", NS)).strip()
            if not text:
                continue
            loc = f"正文段落 {paragraph_no}"
            result["segments"].append({"location": loc, "text": text})
            ppr = p.find("w:pPr", NS)
            sid = _val(ppr.find("w:pStyle", NS)) if ppr is not None else None
            style_r, style_p, style_name = resolve(sid or default_style)
            properties = {**default_p, **style_p, **_paragraph_properties(ppr)}
            heading = properties.get("heading_style", False) or properties.get("outline_level") not in (None, "9")
            heading = heading or bool(re.match(r"^(?:第[一二三四五六七八九十\d]+[章节]|\d+(?:\.\d+){0,3}[、.\s])", text) and len(text) <= 60)
            # Short stand-alone lines might be titles even if not styled; avoid certifying them as body.
            is_body = not heading and len(re.sub(r"\s", "", text)) >= 15
            result["metrics"]["paragraphs"].append({"location": loc, "text": text, "style": style_name, "heading": heading, "body": is_body})
            if not is_body:
                continue
            para_r = _font_properties(ppr.find("w:rPr", NS)) if ppr is not None else {}
            for run in p.findall(".//w:r", NS):
                rtext = "".join(t.text or "" for t in run.findall(".//w:t", NS))
                if not rtext.strip():
                    continue
                rpr = run.find("w:rPr", NS)
                char_sid = _val(rpr.find("w:rStyle", NS)) if rpr is not None else None
                char_r, _, _ = resolve(char_sid)
                props = {**default_r, **style_r, **para_r, **char_r, **_font_properties(rpr), **properties}
                font = props.get("font_east_asia") if re.search(r"[\u3400-\u9fff]", rtext) else props.get("font_latin")
                result["metrics"]["body_runs"].append({**props, "font": font, "text": rtext,
                                                       "location": loc, "style": style_name, "confidence": "style"})
        for i, sect in enumerate(body.findall(".//w:sectPr", NS), 1):
            data = {"section": i, "location": f"第 {i} 节"}
            size = sect.find("w:pgSz", NS)
            for attr, key in [("w", "width_mm"), ("h", "height_mm")]:
                n = _number(_val(size, attr))
                if n is not None:
                    data[key] = round(n * 25.4 / 1440, 3)
            margin = sect.find("w:pgMar", NS)
            for side in ["top", "right", "bottom", "left"]:
                n = _number(_val(margin, side))
                if n is not None:
                    data["margin_" + side + "_cm"] = round(n * 2.54 / 1440, 4)
            result["metrics"]["sections"].append(data)
        hidden_parts = [name for name in z.namelist() if re.fullmatch(r'word/(?:header|footer)\d+\.xml', name)]
        headers = sum('/header' in name for name in hidden_parts)
        footers = sum('/footer' in name for name in hidden_parts)
        result['segments'].append({'location': 'DOCX包部件清单',
                                   'text': f'页眉部件数：{headers}；页脚部件数：{footers}。'})
        for name in hidden_parts:
            part = _xml(z, name)
            for number, p in enumerate(part.findall('.//w:p', NS), 1):
                text = ''.join(t.text or '' for t in p.findall('.//w:t', NS)).strip()
                if text:
                    result['segments'].append({'location': f'{name} · 段落 {number}', 'text': text})
        if 'docProps/core.xml' in z.namelist():
            core = _xml(z, 'docProps/core.xml')
            for key in ('creator', 'lastModifiedBy', 'title', 'subject', 'description', 'keywords'):
                values = [''.join(item.itertext()).strip() for item in core if item.tag.rsplit('}', 1)[-1] == key]
                result['segments'].append({'location': '文档属性 / ' + key,
                                           'text': key + '：' + ('；'.join(values).strip() or '（空）')})
        result["warnings"].append("DOCX 位置为正文段落或包内部件，非排版页码；页数需提供最终 PDF。页眉、页脚及主要文档属性已提取；其他隐藏部件、缩略图仍需补查。正文格式只检查可识别的正文段落，标题、短行、图表、公式和文本框仍需人工核对。")
        if root.findall(".//w:ins", NS) or root.findall(".//w:del", NS):
            result["warnings"].append("存在修订标记；请核对接受修订后的最终提交版本。")
            result["metrics"]["revisions"] = True
        if root.findall(".//w:txbxContent", NS):
            result["warnings"].append("存在文本框；其排版未独立核验。")


def _pdf(path, result):
    try:
        import fitz
    except ImportError:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("PDF 已加密")
        if len(reader.pages) > 500:
            raise ValueError("PDF 超过 500 页，请拆分")
        result["metrics"]["page_count"] = len(reader.pages)
        for i, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            result["segments"].append({"location": f"PDF 第 {i} 页", "text": text, "page": i})
            result["metrics"]["pages"].append({"number": i, "width_mm": float(page.mediabox.width) * 25.4 / 72,
                                               "height_mm": float(page.mediabox.height) * 25.4 / 72})
            if len(re.sub(r"\s", "", text)) < 15:
                result["warnings"].append(f"PDF 第 {i} 页文字层不足，可能是扫描页；未执行 OCR，内容检查不能视为完成。")
                result["metrics"]["extraction_complete"] = False
        result["warnings"].append("未安装 PyMuPDF，只读取 PDF 文字和页面尺寸；无法核对字体字号。")
        return
    with fitz.open(str(path)) as doc:
        if doc.needs_pass and not doc.authenticate(""):
            raise ValueError("PDF 已加密，请提供可读取副本")
        if len(doc) > 500:
            raise ValueError("PDF 超过 500 页，请拆分")
        result["metrics"]["page_count"] = len(doc)
        for i, page in enumerate(doc, 1):
            page_text = page.get_text("text", sort=True)
            result["metrics"]["pages"].append({"number": i, "width_mm": round(page.rect.width * 25.4 / 72, 3),
                                               "height_mm": round(page.rect.height * 25.4 / 72, 3), "rotation": page.rotation})
            if len(re.sub(r"\s", "", page_text)) < 15:
                result["warnings"].append(f"PDF 第 {i} 页文字层不足，可能是扫描页或空白页；未执行 OCR，内容检查不能视为完成。")
                result["metrics"]["extraction_complete"] = False
            # Do not inflate image payloads merely to read the text spans.
            blocks = page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES, sort=True)["blocks"]
            block_no = 0
            for block in blocks:
                if block.get("type") != 0:
                    continue
                block_no += 1
                text = "\n".join("".join(s.get("text", "") for s in line.get("spans", [])) for line in block.get("lines", []))
                loc = f"PDF 第 {i} 页，文字块 {block_no}"
                if text.strip():
                    result["segments"].append({"location": loc, "text": text.strip(), "page": i, "bbox": list(block["bbox"])})
                for line in block.get("lines", []):
                    line_text = "".join(s.get("text", "") for s in line.get("spans", []))
                    is_body = len(re.sub(r"\s", "", line_text)) >= 18 and not re.match(r"^\s*(?:第[一二三四五六七八九十\d]+[章节]|\d+(?:\.\d+){0,3}[、.\s])", line_text)
                    result["metrics"]["paragraphs"].append({"location": loc, "text": line_text, "heading": not is_body, "body": is_body})
                    if is_body:
                        for span in line.get("spans", []):
                            if span.get("text", "").strip():
                                result["metrics"]["body_runs"].append({"location": loc, "text": span["text"], "font": span.get("font"),
                                                                       "size_pt": span.get("size"), "bbox": list(span["bbox"]),
                                                                       "page": i, "confidence": "heuristic"})
    result["warnings"].append("PDF 页码为物理页序；字体字号来自文字层，正文范围为启发式识别，须与页面视觉复核。PDF 无法还原 Word 的原始行距和页边距设置。")


def _pptx(path, result):
    import posixpath
    with _office(path) as z:
        pres = _xml(z, "ppt/presentation.xml")
        relationships = _xml(z, "ppt/_rels/presentation.xml.rels")
        targets = {e.get("Id"): e.get("Target") for e in relationships if e.get("TargetMode") != "External"}
        slides = pres.findall("p:sldIdLst/p:sldId", NS)
        result["metrics"]["page_count"] = len(slides)
        for i, item in enumerate(slides, 1):
            target = targets.get(item.get("{" + NS["r"] + "}id"), "")
            name = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("ppt", target))
            if not name.startswith("ppt/slides/"):
                raise ValueError("PPTX 幻灯片关系异常")
            root = _xml(z, name)
            text = "\n".join("".join(t.text or "" for t in p.findall(".//a:t", NS)) for p in root.findall(".//a:p", NS))
            if text.strip():
                result["segments"].append({"location": f"幻灯片 {i}", "text": text.strip(), "page": i})
    result["warnings"].append("PPTX 仅提取可读取文字与幻灯片数；未检查图片、视频、动画、备注和版式。")


def read_document(path, doc_id, role, display_name=None):
    """Read one local document; failures are represented, not silently dropped."""
    path = Path(path)
    result = {"id": str(doc_id), "name": display_name or path.name, "role": role,
              "size": 0, "sha256": "", "text": "", "segments": [], "warnings": [],
              "metrics": {"type": Path(display_name or path.name).suffix.lower(), "extraction_complete": True,
                          "page_count": None, "pages": [], "sections": [], "body_runs": [], "paragraphs": []}}
    try:
        if not path.is_file():
            raise ValueError("本地文件不存在或不是普通文件")
        result["size"] = path.stat().st_size
        if result["size"] > MAX_BYTES:
            raise ValueError("文件超过 40MB 读取上限；仍记录名称与大小，请拆分后重试")
        result["sha256"] = _sha(path)
        ext = result["metrics"]["type"]
        if ext in {".txt", ".md", ".csv"}:
            text = path.read_text(encoding="utf-8-sig")
            for n, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    result["segments"].append({"location": f"第 {n} 行", "text": line.strip()})
            result["warnings"].append("文本按行读取；外部链接、图片和附件未自动读取。")
        elif ext == ".docx":
            _docx(path, result)
        elif ext == ".pdf":
            _pdf(path, result)
        elif ext == '.zip':
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                if len(entries) > 1000:
                    raise ValueError('ZIP目录条目超过读取上限')
                result['segments'].append({'location': 'ZIP本体', 'text': f'压缩包文件名：{result["name"]}；字节数：{result["size"]}。'})
                for number, member in enumerate(entries, 1):
                    result['segments'].append({'location': f'ZIP目录条目 {number}',
                                               'text': f'条目：{member.filename}；解压字节数：{member.file_size}。'})
            result['warnings'].append('ZIP本体索引包名、字节数和目录；成员内容见展开材料，目录存在不代表内容有效。')
        elif ext == ".pptx":
            _pptx(path, result)
        else:
            result["metrics"]["extraction_complete"] = False
            result["warnings"].append(f"{ext or '无扩展名'} 附件只核对名称、大小与存在性；未检查其内容或可播放性。")
        if sum(len(s["text"]) for s in result["segments"]) > MAX_TEXT:
            raise ValueError("文档文字超过 50 万字符读取上限，请拆分；本次内容检查未完成")
        for i, seg in enumerate(result["segments"], 1):
            seg["id"] = f"{doc_id}-S{i:04d}"
        result["text"] = "\n".join(s["text"] for s in result["segments"])
        if not result["text"].strip():
            result["metrics"]["extraction_complete"] = False
    except Exception as exc:
        result["metrics"]["extraction_complete"] = False
        result["metrics"]["read_error"] = str(exc)
        result["warnings"].append("读取未完成：" + str(exc))
        result["segments"] = []
        result["text"] = ""
    return result


def _scope(text, check=None):
    # Explicit file formats constrain applicability before document nicknames.
    # Otherwise "PDF说明书" could accidentally apply to its DOCX source too.
    if re.search(r"PDF", text, re.I):
        return "*.pdf"
    if re.search(r"DOCX|Word", text, re.I):
        return "*.docx"
    if "说明书" in text:
        return "*说明书*"
    if "论文" in text:
        return "*论文*"
    if "报告" in text and "检测报告" not in text:
        return "*报告*"
    if re.search(r"PPT|幻灯片|演示文稿", text, re.I):
        return "*.pptx"
    return "*"


def _template_pattern(value):
    value = re.sub(r"[｛{][^{}｛｝]+[｝}]|[（(](?:队伍|作品|学校|学院|参赛|姓名|编号)[^()（）]*[）)]", "*", value)
    value = re.sub(r"(?:队伍编号|参赛编号|团队编号|作品名称|作品名|学校名称|学校名|队伍名称|团队名称|姓名)", "*", value)
    return value


def extract_rules(documents):
    """Extract only recognizable rule candidates, each needing user confirmation.

    This is intentionally a transparent pattern extractor, not a semantic model.
    Unrecognized requirements remain in the source for agent/manual review.
    """
    rules = []
    seen = set()

    def add(check, value, scope, source, label):
        key = (check, json.dumps(value, ensure_ascii=False, sort_keys=True), scope, source["doc_id"], source["quote"])
        if key in seen:
            return
        seen.add(key)
        rules.append({"id": f"R{len(rules) + 1:03d}", "check": check, "value": value, "scope": scope,
                      "source": dict(source), "confirmed": False, "label": label})

    for doc in documents:
        if doc.get("role") != "rules":
            continue
        for segment in doc.get("segments", []):
            for raw in re.split(r"[\n；;。]", segment["text"]):
                quote = raw.strip()
                if not quote:
                    continue
                source = {"doc_id": doc["id"], "quote": quote, "location": segment["location"]}
                scope = _scope(quote)
                # Suggestions are not promoted to mandatory automatic checks.
                if re.search(r"建议|推荐|可选|非强制|不作(?:为)?强制", quote) and not re.search(r"必须|须|不得", quote):
                    continue
                for match in re.finditer(r"(?:不(?:得)?超过|不得多于|最多|上限(?:为)?|≤|<=)\s*(\d+)\s*页", quote):
                    add("max_pages", int(match.group(1)), scope, source, f"页数不超过 {match.group(1)} 页")
                for match in re.finditer(r"(?:不(?:得)?超过|不大于|不得大于|最大|上限(?:为)?|≤|<=)\s*(\d+(?:\.\d+)?)\s*(MB|GB|KB|M|兆)", quote, re.I):
                    size = float(match.group(1))
                    unit = match.group(2).upper()
                    size *= 1024 if unit == "GB" else 1 / 1024 if unit == "KB" else 1
                    add("max_size_mb", size, scope, source, f"文件不超过 {size:g} MB")
                if re.search(r"A4", quote, re.I) and re.search(r"纸|页|尺寸|格式|采用|使用|应|须", quote):
                    add("page_size", "A4", scope, source, "页面尺寸为 A4")
                if "正文" in quote:
                    for font in FONT_NAMES:
                        if font.lower() in quote.lower():
                            add("body_font", font, scope, source, f"正文使用 {font}")
                            break
                    match = re.search(r"(\d+(?:\.\d+)?)\s*(?:pt|磅)(?:字|号|\b)", quote, re.I)
                    if match:
                        add("body_font_size", float(match.group(1)), scope, source, f"正文字号 {match.group(1)} 磅")
                    else:
                        for name, pt in FONT_SIZES.items():
                            if name in quote:
                                add("body_font_size", pt, scope, source, f"正文字号 {name}（{pt:g} 磅）")
                                break
                match = re.search(r"(?:行距(?:为|采用|设置为|：|:)?\s*(\d+(?:\.\d+)?)\s*倍|(\d+(?:\.\d+)?)\s*倍(?:的)?行距)", quote)
                if match:
                    spacing = float(match.group(1) or match.group(2))
                    add("line_spacing", spacing, scope, source, f"正文 {spacing:g} 倍行距")
                if "页边距" in quote:
                    directional = False
                    for label, side in [("上", "top"), ("下", "bottom"), ("左", "left"), ("右", "right")]:
                        match = re.search(label + r"(?:页边距|边距)?\s*(?:为|：|:)?\s*(\d+(?:\.\d+)?)\s*(cm|厘米|mm|毫米)", quote, re.I)
                        if match:
                            cm = float(match.group(1)) / (10 if match.group(2).lower() in {"mm", "毫米"} else 1)
                            add("margin_" + side, cm, scope, source, f"{label}页边距 {cm:g} 厘米")
                            directional = True
                    if not directional:
                        match = re.search(r"页边距[^\d]{0,10}(\d+(?:\.\d+)?)\s*(cm|厘米|mm|毫米)", quote, re.I)
                        if match:
                            cm = float(match.group(1)) / (10 if match.group(2).lower() in {"mm", "毫米"} else 1)
                            for label, side in [("上", "top"), ("下", "bottom"), ("左", "left"), ("右", "right")]:
                                add("margin_" + side, cm, scope, source, f"{label}页边距 {cm:g} 厘米")
                if re.search(r"命名|文件名", quote):
                    match = re.search(r"[“\"「]([^”\"」]+\.(?:pdf|docx|pptx|zip|mp4))[”\"」]", quote, re.I)
                    if not match:
                        match = re.search(r"(?:命名(?:格式)?|文件名)(?:应|须|必须|统一|格式|为|采用|设置为|：|:|\s)*([^，,；;\s]+\.(?:pdf|docx|pptx|zip|mp4))", quote, re.I)
                    if match:
                        pattern = _template_pattern(match.group(1))
                        add("filename_pattern", pattern, scope if scope != "*" else "*" + Path(pattern).suffix.lower(), source,
                            "文件名符合 " + match.group(1))
                if re.search(r"(?:必须|须|应|需要)提交|提交材料(?:包括|包含|为|：|:)", quote):
                    for token in ["说明书", "演示视频", "测试记录", "报名表", "承诺书", "源代码", "答辩PPT", "项目摘要"]:
                        if token in quote:
                            pattern = "*.mp4" if token == "演示视频" else "*.pptx" if token == "答辩PPT" else "*" + token + "*"
                            # Keep a mandated format: having the DOCX source is
                            # not evidence that the required PDF is present.
                            # Limit format lookup to the same listed item.
                            item = next((part for part in re.split(r"[、，,和及]", quote) if token in part), quote)
                            if token != "演示视频":
                                if re.search(r"PDF", item, re.I):
                                    pattern = "*.pdf"
                                elif re.search(r"DOCX|Word", item, re.I):
                                    pattern = "*.docx"
                            add("required_file", pattern, "*", source, "提交" + token + "（匹配规则需核对）")
                if re.search(r"(?:说明书|报告|论文).*(?:须|应|必须|需要|要求|结构|包含|包括)", quote):
                    section_tokens = ["摘要", "研究背景", "技术方案", "实验方法", "测试方法", "实验结果", "结论", "参考文献"]
                    if re.search(r"(?:包含|包括).*(?:章节|部分)", quote):
                        tail = re.split(r"包含|包括", quote, maxsplit=1)[-1]
                        section_tokens += re.findall(r'[“"「『]([^”"」』]{1,40})[”"」』]', tail)
                    for token in section_tokens:
                        if token in quote and re.search(r"包含|包括|章节|章节结构|组成", quote):
                            add("required_section", token, scope, source, "包含章节：" + token)
    grouped = {}
    for rule in rules:
        if rule["check"] not in {"required_file", "required_section"}:
            grouped.setdefault((rule["check"], rule["scope"]), []).append(rule)
    for group in grouped.values():
        if len({json.dumps(r["value"], sort_keys=True) for r in group}) > 1:
            for rule in group:
                rule["conflict"] = [r["id"] for r in group if r["value"] != rule["value"]]
    return rules


def _matches(name, pattern):
    name = name.replace("\\", "/")
    pattern = str(pattern or "*").replace("\\", "/")
    return fnmatch.fnmatchcase(name.lower(), pattern.lower()) or fnmatch.fnmatchcase(name.rsplit("/", 1)[-1].lower(), pattern.lower())


def _font_name(font):
    name = re.sub(r"^[A-Z]{6}\+", "", str(font or ""))
    name = re.sub(r"[\s_\-]", "", name).lower()
    return ALIASES.get(name, name)


def _finding(rule, doc, status, title, actual, expected, action, location="", category=None):
    file = doc.get("name", "") if doc else "提交包"
    rid = str(rule.get("id", ""))
    identity = json.dumps([rid, file, location, title], ensure_ascii=False)
    return {"id": "F" + hashlib.sha256(identity.encode()).hexdigest()[:12], "rule_id": rid,
            "category": category or ("文件" if rule.get("check") in {"required_file", "filename_pattern", "max_size_mb"} else "格式"),
            "severity": "blocker" if status == "fail" else "warning" if status == "manual" else "info",
            "status": status, "title": title, "file": file, "location": location,
            "actual": actual, "expected": expected, "action": action, "source": rule.get("source", {})}


def _finite_positive(value):
    number = _number(value)
    return number if number is not None and number > 0 else None


def run_checks(documents, rules):
    """Execute confirmed rules only; uncertainty always yields manual, never pass."""
    submissions = [d for d in documents if d.get("role") == "submission"]
    by_id = {d.get("id"): d for d in documents}
    enabled = [r for r in rules if r.get("enabled", True)]
    conflicts = {}
    for rule in enabled:
        if rule.get("confirmed") and rule.get("check") not in {"required_file", "required_section"}:
            conflicts.setdefault((rule.get("check"), rule.get("scope", "*")), set()).add(json.dumps(rule.get("value"), sort_keys=True))
    findings = []
    for rule in enabled:
        check, value, scope = rule.get("check"), rule.get("value"), rule.get("scope", "*")
        if not rule.get("confirmed"):
            findings.append(_finding(rule, None, "manual", "规则尚未确认", "未执行", value, "先核对规则原文、适用文件和提取值，再确认规则。", category="规则"))
            continue
        if len(conflicts.get((check, scope), set())) > 1:
            findings.append(_finding(rule, None, "manual", "规则值存在冲突", "同一检查与范围有不同值", value, "核对通知日期与适用范围，禁用失效规则或修改范围后重新检查。", category="规则"))
            continue
        source = rule.get("source") or {}
        if source.get("doc_id") and source.get("quote"):
            original = by_id.get(source["doc_id"])
            if original is None or source["quote"] not in original.get("text", ""):
                findings.append(_finding(rule, None, "manual", "规则引文无法对应当前材料", "原文不存在或已更换", source["quote"], "重新导入对应规则并核对来源。", category="规则"))
                continue
        if check == "required_file":
            if not isinstance(value, str) or not value.strip():
                findings.append(_finding(rule, None, "manual", "必交文件匹配规则为空", "未执行", value,
                                         "填写需要匹配的文件名或通配符。", category="规则"))
                continue
            matching = [d["name"] for d in submissions if _matches(d["name"], value)]
            findings.append(_finding(rule, None, "pass" if matching else "fail", "必交文件匹配" if matching else "未找到匹配的必交文件",
                                     "、".join(matching) if matching else "未找到", str(value),
                                     "已按文件名匹配；文件内容与有效性仍须核对。" if matching else "补齐文件，或核对命名规则是否正确覆盖实际文件。", category="文件"))
            continue
        selected = [d for d in submissions if _matches(d["name"], scope)]
        if not selected:
            findings.append(_finding(rule, None, "manual", "没有匹配规则范围的文件", "未匹配：" + str(scope), value,
                                     "选择正确的文件范围；不能因未匹配而视为通过。", category="规则"))
            continue
        for doc in selected:
            metrics = doc.get("metrics", {})
            def emit(status, title, actual, expected=value, action="", location="", category=None):
                findings.append(_finding(rule, doc, status, title, actual, expected, action, location, category))
            if check == "filename_pattern":
                if not isinstance(value, str) or not value.strip():
                    emit("manual", "文件命名规则为空", "未执行", action="填写需要匹配的文件命名规则。")
                else:
                    match = _matches(doc["name"], value)
                    emit("pass" if match else "fail", "文件名符合规则" if match else "文件名不符合规则", doc["name"],
                         action="核对占位符所对应的编号和作品名称；通配符匹配不核验身份信息。" if match else "按已确认的官方命名规则重命名副本后复查。")
            elif check == "max_size_mb":
                bound = _finite_positive(value)
                if bound is None:
                    emit("manual", "文件大小规则值无效", "无法比较", action="输入大于 0 的 MB 数值。")
                else:
                    actual = doc.get("size", 0) / 1024 / 1024
                    emit("pass" if actual <= bound else "fail", "文件大小检查", f"{actual:.3f} MB（按 1024² 字节）",
                         action="如规则采用十进制 MB，需另行核对；超限时压缩媒体或按规定拆分。")
            elif check == "max_pages":
                bound, count = _finite_positive(value), metrics.get("page_count")
                if bound is None or count is None:
                    emit("manual", "页数无法自动核对", "无可靠的最终页数", action="提供最终 PDF；DOCX 文档属性中的页数可能过期，本工具不据此判定。")
                else:
                    emit("pass" if count <= bound else "fail", "页数检查", f"{count} 页", action="按规则确认封面、目录和附录是否计入总页数；本工具统计物理页数。")
            elif check == "page_size":
                target = {"A4": (210, 297), "A3": (297, 420), "LETTER": (215.9, 279.4)}.get(str(value).upper())
                pages = metrics.get("pages") or metrics.get("sections")
                if not target or not pages:
                    emit("manual", "页面尺寸无法自动核对", "缺少可读取的页面设置", action="提供 PDF 或 DOCX，并确认支持的尺寸（A4/A3/Letter）。")
                else:
                    for p in pages:
                        loc = "PDF 第 %s 页" % p["number"] if "number" in p else p["location"]
                        w, h = p.get("width_mm"), p.get("height_mm")
                        if w is None or h is None:
                            emit("manual", "页面尺寸缺失", "未读取到尺寸", location=loc, action="人工查看页面设置。")
                        else:
                            actual = sorted([w, h])
                            matches = all(abs(a - b) <= 1 for a, b in zip(actual, target))
                            emit("pass" if matches else "fail", "页面尺寸检查", f"{w:.1f} × {h:.1f} mm", location=loc,
                                 action="允许横向或纵向；如官方指定方向，请另行核对。")
            elif check.startswith("margin_"):
                bound = _finite_positive(value)
                sections = metrics.get("sections") or []
                if bound is None or not sections:
                    emit("manual", "页边距设置需要复核", "PDF 无法还原原始页边距设置，或缺少 DOCX 分节设置", action="提供 DOCX；根据其分节设置核对，最终 PDF 再做视觉复核。")
                else:
                    for section in sections:
                        margin = section.get(check + "_cm")
                        if margin is None:
                            emit("manual", "页边距设置缺失", "未读取到显式设置", location=section["location"], action="在 Word 页面设置中人工确认。")
                        else:
                            emit("pass" if abs(margin - bound) <= .03 else "fail", "页边距检查", f"{margin:g} 厘米", location=section["location"],
                                 action="按当前节核对；修正后同时检查最终 PDF。")
            elif check in {"body_font", "body_font_size", "line_spacing"}:
                runs = metrics.get("body_runs") or []
                if check == "body_font":
                    wants_chinese = bool(re.search(r"[\u3400-\u9fff]", str(value)))
                    runs = [r for r in runs if bool(re.search(r"[\u3400-\u9fff]", r.get("text", ""))) == wants_chinese]
                if not runs:
                    emit("manual", "正文格式需要复核", "未识别到可核对的正文样式", action="提供带样式的 DOCX；扫描页、短行、图片中的文字需人工核对。")
                    continue
                key = {"body_font": "font", "body_font_size": "size_pt", "line_spacing": "line_spacing"}[check]
                expected = _font_name(value) if check == "body_font" else _finite_positive(value)
                groups = {}
                for run in runs:
                    actual = run.get(key)
                    if check == "line_spacing" and run.get("line_spacing_mode") != "multiple":
                        actual = None
                    if actual is None or expected is None:
                        status = "manual"
                    else:
                        equal = _font_name(actual) == expected if check == "body_font" else abs(actual - expected) <= (.15 if check == "body_font_size" else .03)
                        # PDF body selection is heuristic: surface mismatches without declaring a hard violation.
                        status = "manual" if run.get("confidence") == "heuristic" else "pass" if equal else "fail"
                    group = (run["location"], str(actual), status)
                    groups.setdefault(group, {"actual": actual, "text": ""})["text"] += run.get("text", "")
                for (location, _, status), data in groups.items():
                    title = {"body_font": "正文字体", "body_font_size": "正文字号", "line_spacing": "正文行距"}[check] + "检查"
                    actual = data["actual"] if data["actual"] is not None else "未解析到对应设置"
                    emit(status, title, str(actual) + "；片段：" + data["text"][:90], location=location,
                         action="核对该段落及样式继承后修改；PDF 中的正文识别须视觉确认。" if status != "pass" else "此可识别正文片段符合；不涵盖标题、图表与未识别文字。")
                emit("manual", "正文格式检查范围需确认", f"已检查 {len(runs)} 个可识别文字片段", "其余文字及最终版式",
                     "标题、短行、公式、文本框等未全部纳入正文；请核对官方模板与最终页面。")
            elif check == "required_section":
                if not doc.get("text") or not metrics.get("extraction_complete", False):
                    emit("manual", "必要章节无法完整核对", "文字读取不完整", action="补充可读取的文档或 OCR 结果，再核对章节。", category="内容")
                    continue
                found = None
                phrase = str(value).strip()
                for segment in doc.get("segments", []):
                    for line in segment["text"].splitlines():
                        clean = re.sub(r"^[\s#\d.、（()）一二三四五六七八九十百章节]+", "", line).strip()
                        if clean == phrase or re.fullmatch(re.escape(phrase) + r"\s*[：:]?", clean):
                            found = segment
                            break
                    if found:
                        break
                if found:
                    emit("pass", "找到必要章节标题", phrase, location=found["location"], action="只确认标题存在，章节内容充分性需结合评分要求审查。", category="内容")
                elif phrase in doc.get("text", ""):
                    emit("manual", "提到关键词但未确认章节标题", phrase, action="核对是否有独立章节，避免把正文引用或目录文字当作完整内容。", category="内容")
                else:
                    emit("fail", "未找到必要章节标题", "未见：" + phrase, action="核对提取结果；按规则补充章节及实际内容。", category="内容")
            else:
                emit("manual", "暂不支持此项自动检查", str(check), action="由智能体或人工依据规则原文核查。", category="规则")
    return findings
