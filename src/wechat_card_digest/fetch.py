from __future__ import annotations

import re
import time
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import FetchConfig


class FetchError(RuntimeError):
    pass


@dataclass(frozen=True)
class Article:
    title: str
    author: str
    content: str
    url: str


class _MetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "meta":
            return
        values = {key.lower(): value or "" for key, value in attrs}
        marker = (values.get("property") or values.get("name") or "").lower()
        content = values.get("content", "").strip()
        if marker and content:
            self.meta.setdefault(marker, content)


class _ArticleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta = _MetaParser()
        self.in_content = False
        self.content_depth = 0
        self.skip_depth = 0
        self.content_parts: list[str] = []
        self.h1_parts: list[str] = []
        self.in_activity_name = False
        self.in_name = False
        self.name_parts: list[str] = []
        self.title_parts: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {key.lower(): value or "" for key, value in attrs}
        self.meta.handle_starttag(tag, attrs)
        if tag in {"script", "style", "noscript"}:
            self.skip_depth += 1
            return
        if tag == "title":
            self.in_title = True
        if tag == "h1" and values.get("id") == "activity-name":
            self.in_activity_name = True
        if tag in {"a", "strong"} and values.get("id") == "js_name":
            self.in_name = True
        if not self.in_content and values.get("id") == "js_content":
            self.in_content = True
            self.content_depth = 1
        elif self.in_content and tag not in {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }:
            self.content_depth += 1

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript"}:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if tag == "title":
            self.in_title = False
        if tag == "h1":
            self.in_activity_name = False
        if tag in {"a", "strong"}:
            self.in_name = False
        if self.in_content:
            self.content_depth -= 1
            if self.content_depth <= 0:
                self.in_content = False

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        if self.in_title:
            self.title_parts.append(data)
        if self.in_activity_name:
            self.h1_parts.append(data)
        if self.in_name:
            self.name_parts.append(data)
        if self.in_content:
            self.content_parts.append(data)


def _charset(content_type: str, body: bytes) -> str:
    match = re.search(r"charset=[\"']?([\w.-]+)", content_type or "", re.I)
    if match:
        return match.group(1)
    head = body[:4096].decode("ascii", errors="ignore")
    match = re.search(r"<meta[^>]+charset=[\"']?([\w.-]+)", head, re.I)
    return match.group(1) if match else "utf-8"


def _clean(parts: list[str]) -> str:
    return re.sub(r"\s+", " ", unescape(" ".join(parts))).strip()


def _js_string_var(html: str, name: str) -> str:
    pattern = re.compile(
        r"\bvar\s+"
        + re.escape(name)
        + r"\s*=\s*(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')",
        re.S,
    )
    match = pattern.search(html)
    if not match:
        return ""
    value = match.group(1)[1:-1]
    value = value.replace(r"\/", "/").replace(r"\"", '"').replace(r"\'", "'")
    try:
        value = value.encode("utf-8").decode("unicode_escape")
    except UnicodeDecodeError:
        pass
    return unescape(value).strip()


def parse_article_html(html: str, url: str) -> Article:
    parser = _ArticleParser()
    parser.feed(html)
    content = _clean(parser.content_parts)
    title = (
        _clean(parser.h1_parts)
        or _js_string_var(html, "msg_title")
        or parser.meta.meta.get("og:title", "")
        or _clean(parser.title_parts)
    )
    author = (
        _clean(parser.name_parts)
        or parser.meta.meta.get("author", "")
        or _js_string_var(html, "nickname")
    )
    return Article(title=title, author=author, content=content, url=url)


def fetch_article(url: str, config: FetchConfig) -> Article:
    request = Request(
        url,
        headers={
            "User-Agent": config.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
            "Connection": "close",
        },
    )
    try:
        with urlopen(request, timeout=config.timeout_seconds) as response:
            status = int(getattr(response, "status", response.getcode()))
            content_type = response.headers.get("Content-Type", "")
            body = response.read()
    except HTTPError as exc:
        raise FetchError(f"HTTP {exc.code}") from exc
    except URLError as exc:
        raise FetchError(f"network error: {exc.reason}") from exc
    except TimeoutError as exc:
        raise FetchError("request timed out") from exc
    if status < 200 or status >= 300:
        raise FetchError(f"HTTP {status}")
    html = body.decode(_charset(content_type, body), errors="replace")
    parsed = parse_article_html(html, url)
    if "当前环境异常" in html and len(parsed.content) < config.min_content_chars:
        raise FetchError("WeChat returned an environment warning page")
    if len(parsed.content) < config.min_content_chars:
        raise FetchError(
            f"content too short: {len(parsed.content)} < {config.min_content_chars}"
        )
    if not parsed.title:
        raise FetchError("article title was not found")
    return parsed


def fetch_with_delay(urls: list[str], config: FetchConfig) -> list[tuple[str, Article | None, str]]:
    results: list[tuple[str, Article | None, str]] = []
    for index, url in enumerate(urls):
        try:
            results.append((url, fetch_article(url, config), ""))
        except Exception as exc:  # noqa: BLE001
            results.append((url, None, f"{type(exc).__name__}: {exc}"))
        if index + 1 < len(urls) and config.delay_seconds > 0:
            time.sleep(config.delay_seconds)
    return results
