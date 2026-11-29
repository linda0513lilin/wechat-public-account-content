from __future__ import annotations

import json
import os
import re
from datetime import date
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import LLMConfig


class DigestError(RuntimeError):
    pass


def _source(article: dict[str, Any]) -> str:
    return str(article.get("account_name") or article.get("account_key") or "Unknown source")


def render_sources(articles: list[dict[str, Any]]) -> str:
    lines = ["## Sources", ""]
    for article in articles:
        title = str(article.get("title") or "Untitled").strip()
        url = str(article.get("url") or "").strip()
        source = _source(article)
        if url:
            lines.append(f"- [{title}]({url}) — {source}")
        else:
            lines.append(f"- {title} — {source}")
    return "\n".join(lines).strip() + "\n"


def render_extractive(
    articles: list[dict[str, Any]],
    *,
    report_date: date,
) -> str:
    lines = [f"# Industry Daily — {report_date.isoformat()}", "", "## Daily Brief", ""]
    for index, article in enumerate(articles, 1):
        title = str(article.get("title") or "Untitled").strip()
        summary = str(article.get("digest") or article.get("content") or "").strip()
        summary = re.sub(r"\s+", " ", summary)
        if len(summary) > 360:
            summary = summary[:357].rstrip() + "..."
        lines.append(f"{index}. **{title}**")
        if summary:
            lines.append(summary)
        lines.append(f"   Source: {_source(article)}")
        lines.append("")
    lines.append(render_sources(articles).rstrip())
    return "\n".join(lines).rstrip() + "\n"


def build_prompt(articles: list[dict[str, Any]], *, report_date: date) -> str:
    blocks: list[str] = []
    for index, article in enumerate(articles, 1):
        title = str(article.get("title") or "").strip()
        source = _source(article)
        content = str(article.get("content") or article.get("digest") or "").strip()
        content = re.sub(r"\s+", " ", content)[:6000]
        blocks.append(
            f"[ARTICLE {index}]\n"
            f"TITLE: {title}\n"
            f"SOURCE: {source}\n"
            f"CONTENT: {content}\n"
        )
    articles_text = "\n".join(blocks)
    return f"""You are writing a concise industry daily digest for {report_date.isoformat()}.

Use only the supplied articles. Do not invent facts, dates, sources, quotes, or links.
If a detail is unclear, omit it. Produce Chinese prose unless every source is clearly
English. The article selection has already been made; do not add or remove topics.

Structure requirements:
- Start with a level-2 heading: ## Daily Brief
- Write 5-10 short items, in descending importance.
- Each item must use this form: N. **One-sentence headline**, followed by one
  concise explanatory paragraph.
- End with: ## What to Watch, followed by one short forward-looking paragraph
  grounded in the supplied material.
- Do not add a Sources section. The program appends verified links separately.
- Do not write a top-level title. Do not use tables or code blocks.

ARTICLES:
{articles_text}
"""


def generate_with_llm(
    articles: list[dict[str, Any]],
    *,
    report_date: date,
    config: LLMConfig,
) -> str:
    api_key = os.environ.get(config.api_key_env, "").strip()
    if not api_key:
        raise DigestError(f"environment variable {config.api_key_env} is not set")
    endpoint = config.base_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    payload = json.dumps(
        {
            "model": config.model,
            "messages": [
                {
                    "role": "user",
                    "content": build_prompt(articles, report_date=report_date),
                }
            ],
            "temperature": config.temperature,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    request = Request(
        endpoint,
        data=payload,
        method="POST",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=config.timeout_seconds) as response:
            body = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        raise DigestError(f"LLM HTTP {exc.code}") from exc
    except URLError as exc:
        raise DigestError(f"LLM network error: {exc.reason}") from exc
    try:
        data = json.loads(body)
        content = str(data["choices"][0]["message"]["content"]).strip()
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise DigestError("LLM returned an unexpected response shape") from exc
    if not content:
        raise DigestError("LLM returned empty content")
    return content


def assemble_report(
    body: str,
    articles: list[dict[str, Any]],
    *,
    report_date: date,
) -> str:
    body = body.strip()
    body = re.sub(r"^#\s+[^\n]+\n+", "", body)
    if not body.startswith("## "):
        body = "## Daily Brief\n\n" + body
    title = f"# Industry Daily — {report_date.isoformat()}"
    return f"{title}\n\n{body}\n\n{render_sources(articles)}"
