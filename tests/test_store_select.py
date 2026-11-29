from __future__ import annotations

import time

from wechat_card_digest.config import SelectionConfig
from wechat_card_digest.select import select_articles
from wechat_card_digest.store import Store


def test_store_is_idempotent_and_source_balanced(tmp_path) -> None:
    store = Store(tmp_path / "cards.db")
    store.initialize()
    now = int(time.time())
    cards = [
        {
            "url": f"https://mp.weixin.qq.com/s/a-{index}",
            "title": f"Policy launch {index}",
            "biz": "MDEyMzQ1Njc4OQ==",
            "account_name": "Source A",
            "publish_time": now - index,
            "digest": "policy launch",
        }
        for index in range(4)
    ] + [
        {
            "url": "https://mp.weixin.qq.com/s/b-1",
            "title": "Open model released",
            "biz": "OTg3NjU0MzIxMA==",
            "account_name": "Source B",
            "publish_time": now,
            "digest": "open source model",
        }
    ]
    first = store.upsert_cards(cards)
    second = store.upsert_cards(cards)
    assert first["inserted"] == 5
    assert second["unchanged"] == 5
    candidates = store.candidates(since_ts=now - 3600)
    selected, _ = select_articles(
        candidates,
        config=SelectionConfig(max_articles=8, same_source_limit=1),
        now_ts=now,
    )
    accounts = [row["account_name"] for row in selected]
    assert accounts.count("Source A") == 1
    assert accounts.count("Source B") == 1
