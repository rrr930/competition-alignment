"""Explicit, single-request adapter for Tencent's documented Zhuque endpoint.

Call only after the user selects a document and confirms sending its text. This
module never reads a key from disk/environment, never logs it, and never retries
or changes provider. It cannot verify an account's plan or remaining allowance.
"""
from __future__ import annotations

import hashlib
import json
import math
from urllib import error, request


ENDPOINT = "https://ai-gateway.edgeone.link/v1/providers/zhuque-text/classify"
SOURCE_URL = "https://cloud.tencent.com/document/product/1552/137539"
BILLING_URL = "https://edgeone.ai/zh/document/226480969995264000"
MAX_CHARACTERS = 20_000  # Local acceptance-version cap, not a claimed provider limit.
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
TIMEOUT_SECONDS = 45


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a bearer credential to a redirected host.
        return None


def _default_transport(req, timeout):
    opener = request.build_opener(_NoRedirect())
    with opener.open(req, timeout=timeout) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
        return response.status, body


def _redact(value, secret):
    if isinstance(value, str):
        return value.replace(secret, "[密钥已隐藏]") if secret else value
    if isinstance(value, dict):
        return {_redact(k, secret): _redact(v, secret) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v, secret) for v in value]
    return value


def _fail(code, message, http_status=None):
    return {"ok": False, "status": "error", "provider": "腾讯朱雀 API",
            "error": {"code": code, "message": message, "http_status": http_status},
            "source_url": SOURCE_URL, "retry_performed": False}


def _http_failure(status):
    messages = {
        400: ("bad_request", "服务端拒绝当前文本或参数；请在官网核对文本要求。"),
        401: ("invalid_key", "API Key 缺失或未通过认证，请核对 EdgeOne Makers 密钥。"),
        403: ("permission_denied", "当前密钥或账户无此接口权限，请在官方控制台核对开通状态。"),
        413: ("too_large", "服务端认为文本过长；本次没有自动截断或拆分送检。"),
        429: ("quota_or_rate_limit", "服务端限制本次请求，可能为额度或频率限制；请查看官方控制台，本次未重试。"),
    }
    if 300 <= status < 400:
        return _fail("redirect_refused", "服务端要求跳转，已停止以避免向其他地址发送密钥。", status)
    code, message = messages.get(status, ("service_error", "检测服务返回错误，本次未自动重试或切换服务商。"))
    return _fail(code, message, status)


def _fraction(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("invalid fraction")
    return float(value)


def _count(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def normalize_response(payload):
    """Normalize the official response, preserving distinct reported meanings."""
    if not isinstance(payload, dict):
        return _fail("invalid_response", "返回结果不是预期的 JSON 对象，无法读取检测结果。")
    if payload.get("status") != "success":
        return _fail("provider_error", "服务端未返回检测成功状态；未生成检测百分比，请到官方控制台核对。")
    labels = payload.get("labels_ratio")
    if not isinstance(labels, dict) or not labels:
        return _fail("missing_measurement", "成功响应中缺少 labels_ratio 占比字段，不能生成 AI 百分比。")
    try:
        ratios = {str(key): _fraction(value) for key, value in labels.items() if str(key) in {"0", "1", "2"}}
        risk = _fraction(payload["ratio_confidence"]) if payload.get("ratio_confidence") is not None else None
        confidence = _fraction(payload["softmax_confidence"]) if payload.get("softmax_confidence") is not None else None
    except ValueError:
        return _fail("invalid_measurement", "服务端占比或置信度超出文档范围，已停止转换，请核对原始服务结果。")
    if not ratios:
        return _fail("missing_measurement", "未找到文档定义的人工、AI 或疑似 AI 占比，不能生成结果。")
    warnings = ["这是腾讯朱雀对本次发送文本的检测结果，不是违规判定；未核实赛事是否认可此服务。",
                "本地程序无法读取账号套餐和剩余额度；当前免费条件与使用量以官方控制台为准。"]
    missing = [key for key in ["0", "1", "2"] if key not in ratios]
    if missing:
        warnings.append("部分类型占比未返回，缺失项保持为空，未补成 0。")
    elif not math.isclose(sum(ratios.values()), 1, abs_tol=0.02):
        warnings.append("三类返回占比之和偏离 1，保留原值，未强制归一化；请核对服务报告。")
    if risk is None or confidence is None:
        warnings.append("整体疑似风险占比或整体置信度未返回；未用其他字段替代。")
    raw_usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    makers_usage = payload.get("makers_models_usage") if isinstance(payload.get("makers_models_usage"), dict) else {}
    segments = []
    for part in payload.get("segment_labels", []) if isinstance(payload.get("segment_labels"), list) else []:
        if not isinstance(part, dict):
            continue
        # Whitelist documented fields. Unexpected echo/auth fields never survive.
        item = {}
        if isinstance(part.get("text"), str):
            item["text"] = part["text"][:MAX_CHARACTERS]
        if type(part.get("label")) is int and part["label"] in {0, 1, 2}:
            item["label"] = part["label"]
        if type(part.get("order")) is int:
            item["order"] = part["order"]
        if isinstance(part.get("position"), list) and len(part["position"]) == 2 and all(type(n) is int and n >= 0 for n in part["position"]):
            item["position"] = part["position"]
        if part.get("conf") is not None:
            try:
                item["conf"] = _fraction(part["conf"])
            except ValueError:
                item["conf"] = None
        segments.append(item)
    return {
        "ok": True, "status": "success", "provider": "腾讯朱雀 API",
        "source_url": SOURCE_URL, "billing_source_url": BILLING_URL,
        "labels_ratio": ratios,
        "human_percent": ratios["0"] * 100 if "0" in ratios else None,
        "ai_percent": ratios["1"] * 100 if "1" in ratios else None,
        "suspected_ai_percent": ratios["2"] * 100 if "2" in ratios else None,
        "ratio_confidence": risk, "softmax_confidence": confidence,
        "segment_labels": segments,
        "usage": {"total_tokens": _count(raw_usage.get("total_tokens"))},
        "makers_models_usage": {"total_tokens": _count(makers_usage.get("total_tokens"))},
        "definitions": {
            "labels_ratio": "0=人工内容占比；1=AI内容占比；2=疑似AI内容占比，原值0至1。三类分别展示。",
            "ratio_confidence": "整体疑似风险内容占比，保留服务商原字段，未当作 labels_ratio['1']。",
            "softmax_confidence": "整体置信度；置信度不等于文档中AI文字占比。",
            "usage.total_tokens": "朱雀模型自身用量统计，不用于核算 Makers 免费额度。",
            "makers_models_usage.total_tokens": "本次实际扣减 Makers 免费额度的 token 数；不是账号剩余额度。"
        },
        "measurement_complete": not missing, "warnings": warnings,
        "retry_performed": False,
    }


def classify_text(text, api_key, transport=None):
    """Submit exactly once to the documented endpoint after UI confirmation.

    ``transport`` is an optional test callable ``(urllib Request, timeout) ->
    (http_status, body)``; body may be JSON bytes/string or an already decoded
    dictionary. Tests use this interface and never send real content.
    """
    if not isinstance(text, str) or not text.strip():
        return _fail("empty_text", "请先选择包含可读正文的文件。")
    if len(text) > MAX_CHARACTERS:
        return _fail("local_text_limit", f"验收版单次上限为 {MAX_CHARACTERS:,} 字符；未自动截断、分段或发送。")
    if not isinstance(api_key, str) or not api_key.strip():
        return _fail("missing_key", "请提供你自己的 EdgeOne Makers API Key；本地不会保存密钥。")
    key = api_key.strip()
    if len(key) > 4096 or any(ord(ch) < 33 or ord(ch) > 126 for ch in key):
        return _fail("invalid_key_format", "API Key 格式无效，请在官方控制台核对后重新输入。")
    body = json.dumps({"text": text, "is_merge": True}, ensure_ascii=False).encode("utf-8")
    req = request.Request(ENDPOINT, data=body, method="POST", headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "Accept": "application/json"})
    try:
        status, response_body = (transport or _default_transport)(req, TIMEOUT_SECONDS)
    except error.HTTPError as exc:
        status = exc.code
        exc.close()
        return _http_failure(status)
    except (error.URLError, TimeoutError, OSError):
        return _fail("network_error", "未收到可确认的检测结果；服务端可能已收到请求，本次不自动重试，以免重复送检。")
    except Exception:
        # Do not include exception strings: transports may embed authorization.
        return _fail("transport_error", "检测请求未完成；错误详情可能含凭据，因此不写入报告。本次未重试。")
    if type(status) is not int:
        return _fail("invalid_response", "未收到有效 HTTP 状态，无法确认检测结果。")
    if status < 200 or status >= 300:
        return _http_failure(status)
    if isinstance(response_body, (str, bytes)):
        if len(response_body) > MAX_RESPONSE_BYTES:
            return _fail("response_too_large", "服务响应超过本地安全读取上限，未生成检测结果。")
        try:
            payload = json.loads(response_body)
        except (ValueError, UnicodeError):
            return _fail("invalid_response", "服务未返回可读取的 JSON，不能生成检测百分比。")
    else:
        payload = response_body
    result = normalize_response(payload)
    if result["ok"]:
        result["request"] = {"characters": len(text), "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "is_merge": True}
    return _redact(result, key)
