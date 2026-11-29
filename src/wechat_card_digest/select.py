from __future__ import annotations

import re
import time
from collections import Counter
from typing import Any

from .config import SelectionConfig


def _normalized_title(title: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", title).lower()


def score_article(
    article: dict[str, Any],
    *,
    now_ts: int,
    config: SelectionConfig,
) -> float:
    title = str(article.get("title") or "")
    digest = str(article.get("digest") or "")
    text = f"{title} {digest}"
    score = 0.0
    for keyword in config.high_value_keywords:
        if keyword and keyword in title:
            score += 6.0
        elif keyword and keyword in text:
            score += 2.0
    for keyword in config.downrank_keywords:
        if keyword and keyword in title:
            score -= 4.0
    publish_time = int(article.get("publish_time") or 0)
    age_hours = max(0.0, (now_ts - publish_time) / 3600)
    score += max(0.0, 12.0 - min(age_hours, 48.0) * 0.25)
    score += min(len(digest), 240) / 240
    return round(score, 3)


def rank_candidates(
    candidates: list[dict[str, Any]],
    *,
    config: SelectionConfig,
    now_ts: int | None = None,
) -> list[dict[str, Any]]:
    current = int(time.time()) if now_ts is None else now_ts
    ranked: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for article in candidates:
        normalized = _normalized_title(str(article.get("title") or ""))
        if normalized and normalized in seen_titles:
            continue
        seen_titles.add(normalized)
        item = dict(article)
        item["score"] = score_article(item, now_ts=current, config=config)
        ranked.append(item)
    ranked.sort(
        key=lambda item: (
            float(item.get("score") or 0),
            int(item.get("publish_time") or 0),
            str(item.get("url") or ""),
        ),
        reverse=True,
    )
    return ranked


def select_articles(
    candidates: list[dict[str, Any]],
    *,
    config: SelectionConfig,
    now_ts: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ranked = rank_candidates(candidates, config=config, now_ts=now_ts)
    selected: list[dict[str, Any]] = []
    source_counts: Counter[str] = Counter()
    selected_urls: set[str] = set()

    for cap in range(1, max(1, config.same_source_limit) + 1):
        for article in ranked:
            if len(selected) >= config.max_articles:
                break
            url = str(article.get("url") or "")
            source = str(article.get("account_name") or article.get("account_key") or "")
            if not url or url in selected_urls or source_counts[source] >= cap:
                continue
            selected.append(article)
            selected_urls.add(url)
            source_counts[source] += 1
        if len(selected) >= config.max_articles:
            break

    selected.sort(
        key=lambda item: (
            -float(item.get("score") or 0),
            -int(item.get("publish_time") or 0),
        )
    )
    rejected = [item for item in ranked if str(item.get("url") or "") not in selected_urls]
    return selected, rejected
