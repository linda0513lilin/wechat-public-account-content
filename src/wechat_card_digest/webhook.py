from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

from .config import Config


def _post_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        raise RuntimeError(f"webhook HTTP {exc.code}") from exc
    except URLError as exc:
        raise RuntimeError(f"webhook network error: {exc.reason}") from exc
    try:
        return json.loads(body) if body else {}
    except ValueError:
        return {"raw_response": body[:500]}


def send_webhook(config: Config, *, markdown: str, title: str) -> dict[str, Any]:
    provider = config.delivery.webhook_provider.lower().strip()
    if provider in {"", "none", "disabled"}:
        return {"status": "skipped", "reason": "webhook disabled"}
    webhook_url = os.environ.get(config.delivery.webhook_url_env, "").strip()
    if not webhook_url:
        raise RuntimeError(
            f"environment variable {config.delivery.webhook_url_env} is not set"
        )
    if provider == "generic":
        response = _post_json(webhook_url, {"title": title, "text": markdown})
        return {"status": "sent", "response": response}
    if provider == "dingtalk":
        secret = os.environ.get(config.delivery.dingtalk_secret_env, "").strip()
        url = webhook_url
        if secret:
            timestamp = str(int(time.time() * 1000))
            string_to_sign = f"{timestamp}\n{secret}".encode()
            digest = hmac.new(secret.encode("utf-8"), string_to_sign, hashlib.sha256).digest()
            sign = quote_plus(base64.b64encode(digest).decode("utf-8"))
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}timestamp={timestamp}&sign={sign}"
        response = _post_json(
            url,
            {
                "msgtype": "markdown",
                "markdown": {"title": title, "text": markdown},
            },
        )
        if int(response.get("errcode", 0)) != 0:
            raise RuntimeError(f"DingTalk rejected message: errcode={response.get('errcode')}")
        return {"status": "sent", "response": response}
    raise RuntimeError(f"unsupported webhook provider: {provider}")
