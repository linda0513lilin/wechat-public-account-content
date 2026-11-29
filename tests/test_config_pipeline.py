from __future__ import annotations

import json
import time
from types import SimpleNamespace

from wechat_card_digest.config import Config
from wechat_card_digest.pipeline import collect_content, export_content, generate_report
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


def test_collect_and_export_content_without_report(tmp_path, monkeypatch) -> None:
    message_dir = tmp_path / "message"
    message_dir.mkdir()
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[paths]
work_dir = "./data"
message_dir = "{message_dir}"

[fetch]
delay_seconds = 0

[collect]
lookback_hours = 24
max_articles = 10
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
                "url": "https://mp.weixin.qq.com/s/collect-test",
                "title": "Third-party source article",
                "biz": "MDEyMzQ1Njc4OQ==",
                "account_name": "External Source",
                "publish_time": now,
                "digest": "Synthetic summary",
            }
        ]
    )
    monkeypatch.setattr(
        "wechat_card_digest.pipeline.discover", lambda config, force=False: {"status": "success"}
    )
    monkeypatch.setattr(
        "wechat_card_digest.pipeline.fetch_article",
        lambda url, fetch_config: SimpleNamespace(
            content="Collected third-party article body " * 10
        ),
    )
    collected = collect_content(config)
    assert collected["status"] == "success"
    assert collected["content_success"] == 1
    assert collected["attempted"] == 1

    output = tmp_path / "export.jsonl"
    exported = export_content(config, output=output, since_hours=24)
    assert exported["articles"] == 1
    row = json.loads(output.read_text(encoding="utf-8").strip())
    assert row["account_name"] == "External Source"
    assert row["content"].startswith("Collected third-party article body")
