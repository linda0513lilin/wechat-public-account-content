from __future__ import annotations

import time

from wechat_card_digest.config import Config
from wechat_card_digest.pipeline import generate_report
from wechat_card_digest.store import Store


def test_config_and_offline_generate_pipeline(tmp_path) -> None:
    message_dir = tmp_path / "message"
    message_dir.mkdir()
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[paths]
work_dir = "./data"
reports_dir = "./reports"
message_dir = "{message_dir}"

[llm]
enabled = false

[delivery]
webhook_provider = "none"
""".strip()
        + "\n",
        encoding="utf-8",
    )
    config = Config.load(config_path)
    config.ensure_directories()
    store = Store(config.paths.database)
    store.initialize()
    now = int(time.time())
    store.upsert_cards(
        [
            {
                "url": "https://mp.weixin.qq.com/s/config-test",
                "title": "Pipeline test article",
                "biz": "MDEyMzQ1Njc4OQ==",
                "account_name": "Synthetic Source",
                "publish_time": now,
                "digest": "Synthetic summary",
            }
        ]
    )
    article = store.candidates(since_ts=now - 3600)[0]
    store.update_content(
        article["id"], content="Synthetic body " * 30, status="success"
    )
    result = generate_report(config, extractive=True, deliver=False)
    assert result["status"] == "success"
    assert result["usable_after_fetch"] == 1
    assert result["delivery"]["status"] == "skipped"
