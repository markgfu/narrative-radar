"""Bounded official DeepSeek Search/Fetch, independent of desktop tooling.

Only the two official API endpoints receive the bearer token. Source URLs are
data sent to Fetch, never local HTTP destinations. Each task directory freezes
its budgets, discovered URLs, raw responses and failures; replay is read-only.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import ipaddress
import json
from pathlib import Path
import re
import threading
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit, urlunsplit
from urllib.request import Request, build_opener
from uuid import uuid4

from backend.adapters.xueqiu_source import NoRedirect

VERSION = "deepseek-web-v1"
BASE_URL = "https://api.deepseek.com"
ENDPOINTS = {"search": BASE_URL + "/v1/tools/search", "fetch": BASE_URL + "/v1/tools/fetch"}
CN = timezone(timedelta(hours=8))
MAX_RESPONSE_BYTES = 4_000_000
MAX_CONTENT_CHARS = 500_000
MAX_STATE_BYTES = 24_000_000
HARD_SEARCH_LIMIT = 12
HARD_FETCH_LIMIT = 18
HTTP_STATUSES = {401: "auth_required", 402: "insufficient_balance", 403: "access_denied",
                 404: "page_unavailable", 408: "request_timeout", 429: "rate_limited"}
STOP_STATUSES = {"auth_required", "insufficient_balance", "rate_limited"}


def digest(value):
    return sha256(value.encode("utf8") if isinstance(value, str) else value).hexdigest()


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def load_config(path):
    """Read only the existing official credentials; never write or expose them."""
    result = {}
    path = Path(path)
    if not path.is_file():
        return result
    if path.stat().st_size > 100_000:
        raise ValueError("本地模型配置文件超过读取范围")
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "=" not in line:
            raise ValueError("本地模型配置格式不完整")
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if key not in {"DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL"}:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result[key] = value
    return result


def configuration_status(config):
    config = config if isinstance(config, dict) else {}
    key = config.get("DEEPSEEK_API_KEY")
    key_ok = isinstance(key, str) and bool(key.strip()) and not any(ord(c) < 32 for c in key)
    endpoint_ok = config.get("DEEPSEEK_BASE_URL", BASE_URL) == BASE_URL
    missing = ([] if key_ok else ["DEEPSEEK_API_KEY"]) + ([] if endpoint_ok else ["DEEPSEEK_BASE_URL"])
    return {"configured": key_ok and endpoint_ok, "api_key_configured": key_ok,
            "official_endpoint_configured": endpoint_ok, "missing_keys": missing}


def safe_public_url(value):
    """Permit public article URLs; reject credentials, private targets and tokens."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 8192
            or "\\" in value or any(c.isspace() or ord(c) < 32 for c in value)):
        return None
    try:
        p = urlsplit(value)
        if (p.scheme not in {"http", "https"} or p.username or p.password or not p.hostname
                or p.fragment or p.port not in (None, 443 if p.scheme == "https" else 80)):
            return None
        host = p.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        if host != p.hostname.lower() or host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
            return None
        try:
            address = ipaddress.ip_address(host)
            if not address.is_global:
                return None
            # Public numeric hosts add no useful news coverage and complicate
            # alternate IPv4/IPv6 representations, so keep domain names only.
            return None
        except ValueError:
            pass
        if (not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", host)
                or re.search(r"(?:^|\.)0x[0-9a-f]+(?:\.|$)", host)):
            return None
        for name, _ in parse_qsl(p.query, keep_blank_values=True):
            compact = re.sub(r"[^a-z0-9]", "", name.lower())
            if (re.search(r"(?:^|[_-])(token|auth|authorization|password|passwd|cookie|session|secret|signature|api[_-]?key)(?:$|[_-])", name, re.I)
                    or compact.endswith("token") or compact in {"key", "apikey", "authkey", "authorization", "sessionid", "sessionkey", "sign", "signature", "ct0"}):
                return None
        return urlunsplit((p.scheme, host, p.path or "/", p.query, ""))
    except (ValueError, UnicodeError):
        return None


class DeepSeekWebClient:
    """One explicit task, at most 12 searches and 18 fetch attempts by default.

    Injected transport(endpoint, payload, headers) returns response bytes or a
    (status, bytes) tuple. Production always posts to a fixed official endpoint.
    Constructing, reading status or replaying a receipt never accesses a network.
    """
    def __init__(self, config, output_dir, transport=None, *, max_searches=12, max_fetches=18, clock=None):
        if (type(max_searches) is not int or not 0 <= max_searches <= HARD_SEARCH_LIMIT
                or type(max_fetches) is not int or not 0 <= max_fetches <= HARD_FETCH_LIMIT):
            raise ValueError("网页工具额度超出本阶段限定范围")
        if not isinstance(config, dict):
            raise ValueError("网页工具需要本地模型配置")
        self._config = dict(config)
        self.output_dir = Path(output_dir).resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.output_dir / "requests.json"
        self.transport = transport
        self.clock = clock or (lambda: datetime.now(CN).isoformat())
        self.opener = build_opener(NoRedirect())
        self.lock = threading.RLock()
        self.limits = {"search": max_searches, "fetch": max_fetches}
        if self.path.exists():
            blob = self.path.read_bytes()
            if len(blob) > MAX_STATE_BYTES:
                raise ValueError("网页工具回执超过读取范围")
            outer = json.loads(blob)
            self.state = outer.get("state")
            if (not isinstance(self.state, dict) or outer.get("sha256") != digest(pack(self.state))
                    or self.state.get("schema_version") != VERSION or self.state.get("limits") != self.limits):
                raise ValueError("已保存网页工具回执或额度校验失败")
            if not isinstance(self.state.get("operations"), dict) or not isinstance(self.state.get("discovered"), dict):
                raise ValueError("已保存网页工具回执结构不完整")
            self._recover()
        else:
            self.state = {"schema_version": VERSION, "limits": self.limits,
                "used": {"search": 0, "fetch": 0}, "operations": {}, "discovered": {}, "stopped": None}
            self._save()

    def _save(self):
        raw = pack({"state": self.state, "sha256": digest(pack(self.state))})
        if len(raw.encode("utf8")) > MAX_STATE_BYTES:
            raise ValueError("网页工具回执超过保存范围")
        temp = self.output_dir / (".requests-" + uuid4().hex + ".tmp")
        temp.write_text(raw, encoding="utf8")
        temp.replace(self.path)

    def _recover(self):
        for key, operation in list(self.state["operations"].items()):
            if operation.get("record_file") is None:
                receipt = operation["receipt"]
                receipt.update(status="interrupted_no_automatic_retry", captured_at=self.clock())
                self._finish(key, receipt, b"", {})

    def status(self):
        with self.lock:
            return {"configuration": configuration_status(self._config), "limits": dict(self.limits),
                "used": dict(self.state["used"]), "stopped": self.state["stopped"],
                "discovered_url_count": len(self.state["discovered"]), "automatic_retry": False}

    def configuration_status(self):
        return configuration_status(self._config)

    def _cached(self, operation):
        try:
            name = operation["record_file"]
            if not re.fullmatch(r"records/\d{3}\.json", name):
                raise ValueError()
            raw = (self.output_dir / name).read_bytes()
            if digest(raw) != operation["record_sha256"]:
                raise ValueError()
            result = json.loads(raw)
            receipt = result["receipt"]
            raw_name = receipt["private_response_file"]
            if not re.fullmatch(r"raw/\d{3}\.json", raw_name):
                raise ValueError()
            response = (self.output_dir / raw_name).read_bytes()
            if digest(response) != receipt["raw_response_sha256"]:
                raise ValueError()
            if result.get("raw_response_text") is not None and result["raw_response_text"].encode("utf8") != response:
                raise ValueError()
            page = result.get("result")
            if isinstance(page, dict):
                md = page["private_content_file"]
                if not re.fullmatch(r"content/\d{3}\.md", md):
                    raise ValueError()
                content = (self.output_dir / md).read_bytes()
                if digest(content) != page["content_sha256"] or content != page["content"].encode("utf8"):
                    raise ValueError()
            result["cache_reused"] = True
            return result
        except (OSError, KeyError, TypeError, ValueError):
            raise ValueError("已保存网页工具原文或哈希校验失败；未自动重新访问") from None

    def _finish(self, key, receipt, raw, data):
        sequence = receipt["sequence"]
        response_name = f"raw/{sequence:03d}.json"
        target = self.output_dir / response_name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        receipt.update(private_response_file=response_name, raw_response_sha256=digest(raw), response_bytes=len(raw))
        try:
            raw_text = raw.decode("utf8")
        except UnicodeDecodeError:
            raw_text = None
        result = {"status": receipt["status"], "receipt": receipt, **data,
                  "raw_response_text": raw_text, "raw_response_sha256": digest(raw), "cache_reused": False}
        if "result" in result and isinstance(result["result"], dict):
            content_name = f"content/{sequence:03d}.md"
            page = result["result"]
            content_path = self.output_dir / content_name
            content_path.parent.mkdir(parents=True, exist_ok=True)
            content_path.write_bytes(page["content"].encode("utf8"))
            page.update(private_content_file=content_name, raw_response_sha256=digest(raw), raw_response_text=raw_text)
        name = f"records/{sequence:03d}.json"
        record = pack(result).encode("utf8")
        path = self.output_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(record)
        self.state["operations"][key] = {"record_file": name, "record_sha256": digest(record), "receipt": receipt}
        self._save()
        return json.loads(pack(result))

    def _send(self, operation, payload):
        headers = {"Authorization": "Bearer " + self._config["DEEPSEEK_API_KEY"],
                   "Content-Type": "application/json", "Accept": "application/json"}
        if self.transport is not None:
            value = self.transport(ENDPOINTS[operation], dict(payload), dict(headers))
            status, raw = value if isinstance(value, tuple) else (200, value)
            if type(status) is not int or not isinstance(raw, bytes):
                raise ValueError("Injected transport must return HTTP status and bytes")
            return status, raw
        request = Request(ENDPOINTS[operation], data=pack(payload).encode("utf8"), headers=headers, method="POST")
        try:
            with self.opener.open(request, timeout=30) as response:
                return response.status, response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            return exc.code, exc.read(MAX_RESPONSE_BYTES + 1)

    def _operation(self, operation, payload, context=None):
        with self.lock:
            key = digest(pack({"operation": operation, "payload": payload}))
            previous = self.state["operations"].get(key)
            if previous:
                return self._cached(previous)
            if len(self.state["operations"]) >= sum(self.limits.values()) + 40:
                raise ValueError("本轮网页工具本地拒绝回执已达上限")
            receipt = {"sequence": len(self.state["operations"]) + 1, "operation": operation,
                "endpoint": ENDPOINTS[operation], "request_payload": payload,
                "request_payload_sha256": digest(pack(payload)), "requested_at": self.clock(),
                "captured_at": None, "http_status": None, "status": "request_in_progress",
                "network_requested": False, "automatic_retry": False}
            self.state["operations"][key] = {"receipt": receipt, "record_file": None}
            refusal = ("configuration_missing" if not configuration_status(self._config)["configured"]
                else "skipped_after_provider_failure" if self.state["stopped"]
                else operation + "_budget_exhausted" if self.state["used"][operation] >= self.limits[operation] else None)
            if refusal:
                receipt.update(status=refusal, captured_at=self.clock())
                return self._finish(key, receipt, b"", {"results": []} if operation == "search" else {"result": None})
            self.state["used"][operation] += 1
            receipt["network_requested"] = True
            self._save()  # Durable reservation: interrupted calls are never resubmitted.
            raw, data = b"", {"results": []} if operation == "search" else {"result": None}
            try:
                status, raw = self._send(operation, payload)
                receipt["http_status"] = status
                secret = self._config["DEEPSEEK_API_KEY"].encode("utf8")
                if secret in raw:
                    raw = b""
                    receipt["status"] = "response_discarded_sensitive_value"
                elif len(raw) > MAX_RESPONSE_BYTES:
                    raw = raw[:MAX_RESPONSE_BYTES]
                    receipt["status"] = "response_size_exceeded"
                elif status != 200:
                    receipt["status"] = HTTP_STATUSES.get(status, "redirect_not_followed" if 300 <= status < 400 else "http_error_no_retry")
                else:
                    decoded = json.loads(raw)
                    if not isinstance(decoded, dict) or decoded.get("error") is not None:
                        raise ValueError("Invalid provider response")
                    receipt["status"] = "ok"
                    if operation == "search":
                        data = self._search_result(decoded, payload, receipt)
                    else:
                        data = self._fetch_result(decoded, context, receipt)
            except Exception as exc:
                receipt["status"] = "invalid_" + operation + "_schema" if isinstance(exc, (ValueError, TypeError, KeyError)) else "transport_error_no_retry"
                receipt["error_type"] = type(exc).__name__
            receipt["captured_at"] = self.clock()
            if isinstance(data.get("result"), dict):
                data["result"]["captured_at"] = receipt["captured_at"]
            if receipt["status"] in STOP_STATUSES:
                self.state["stopped"] = receipt["status"]
            return self._finish(key, receipt, raw, data)

    def _search_result(self, decoded, payload, receipt):
        rows = decoded.get("results")
        if not isinstance(rows, list) or len(rows) > payload["count"]:
            raise ValueError("Invalid bounded search results")
        results, rejected, seen = [], 0, set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid search item")
            url = safe_public_url(row.get("url"))
            title, snippet = row.get("title"), row.get("snippet", "")
            if not url or not isinstance(title, str) or len(title) > 1000 or not isinstance(snippet, str) or len(snippet) > 10_000:
                rejected += 1
                continue
            identity = "deepseek-result-" + digest(url)[:32]
            if identity in seen:
                continue
            seen.add(identity)
            item = {"id": identity, "title": title, "url": url, "provider_url": row["url"],
                "snippet": snippet, "provider_date": row.get("date") if isinstance(row.get("date"), str) and len(row["date"]) <= 100 else None,
                "site_name": row.get("site_name") if isinstance(row.get("site_name"), str) and len(row["site_name"]) <= 200 else None,
                "provider_date_verified": False, "source_kind": "search_candidate_not_original_text",
                "search_sequence": receipt["sequence"]}
            results.append(item)
            self.state["discovered"].setdefault(identity, json.loads(pack(item)))
        receipt.update(provider_result_count=len(rows), accepted_result_count=len(results), rejected_result_count=rejected)
        return {"results": results}

    def _fetch_result(self, decoded, candidate, receipt):
        title, content = decoded.get("title"), decoded.get("content")
        if not isinstance(title, str) or len(title) > 1000 or not isinstance(content, str) or len(content) > MAX_CONTENT_CHARS:
            raise ValueError("Invalid bounded fetched page")
        if not content.strip():
            receipt["status"] = "empty_page_content"
            return {"result": None}
        return {"result": {"result_id": candidate["id"], "title": title, "url": candidate["url"],
            "content": content, "content_sha256": digest(content), "captured_at": None,
            "provider_date": candidate.get("provider_date"), "provider_date_verified": False,
            "source_kind": "deepseek_fetch_markdown", "body_complete": False,
            "body_scope": "provider_extracted_markdown_completeness_unverified",
            "publication_date_verified": False}}

    def search(self, query, count=5):
        if (not isinstance(query, str) or not 1 <= len(query) <= 128 or not query.strip()
                or any(ord(c) < 32 for c in query) or type(count) is not int or not 1 <= count <= 50):
            raise ValueError("搜索需要1至128字关键词和1至50条有界结果")
        secret = self._config.get("DEEPSEEK_API_KEY")
        if isinstance(secret, str) and secret and secret in query:
            raise ValueError("搜索关键词不能包含本地凭证")
        return self._operation("search", {"query": query, "count": count, "need_content": False})

    def fetch(self, result_or_url):
        if not isinstance(result_or_url, str):
            raise ValueError("读取需要本轮搜索发现的来源身份")
        with self.lock:
            candidate = self.state["discovered"].get(result_or_url)
            if candidate is None:
                url = safe_public_url(result_or_url)
                candidate = next((item for item in self.state["discovered"].values() if url is not None and item["url"] == url), None)
            if candidate is None or safe_public_url(candidate.get("url")) != candidate.get("url"):
                raise ValueError("只允许读取本轮搜索已发现的安全公开来源")
            secret = self._config.get("DEEPSEEK_API_KEY")
            if isinstance(secret, str) and secret and secret in candidate["url"]:
                raise ValueError("来源链接不能包含本地凭证")
            return self._operation("fetch", {"url": candidate["url"]}, candidate)
