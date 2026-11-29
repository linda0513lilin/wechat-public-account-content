from __future__ import annotations

import json
import sqlite3

import zstandard

from wechat_card_digest.extract import discover_cards, parse_article_items

SAMPLE_XML = """<msg>
  <appmsg appid="">
    <title>Fallback title</title>
    <sources><source><name>Example Source</name></source></sources>
    <item>
      <title>Example article</title>
      <url>https://mp.weixin.qq.com/s/example?__biz=MDEyMzQ1Njc4OQ==&amp;mid=1</url>
      <pub_time>1790000000</pub_time>
      <digest>Example digest</digest>
      <cover>https://example.com/cover.jpg</cover>
    </item>
  </appmsg>
</msg>"""


def test_parse_article_items() -> None:
    rows = parse_article_items(SAMPLE_XML, 1790000100, "server-1")
    assert len(rows) == 1
    row = rows[0]
    assert row["title"] == "Example article"
    assert row["account_name"] == "Example Source"
    assert row["biz"] == "MDEyMzQ1Njc4OQ=="
    assert row["publish_time"] == 1790000000


def test_discover_cards_from_zstd_message_database(tmp_path) -> None:
    message_dir = tmp_path / "message"
    message_dir.mkdir()
    db_path = message_dir / "biz_message_0.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE Msg_0123456789abcdef0123456789abcdef(
          local_id INTEGER,
          server_id INTEGER,
          create_time INTEGER,
          message_content BLOB,
          WCDB_CT_message_content INTEGER
        )
        """
    )
    compressed = zstandard.ZstdCompressor().compress(SAMPLE_XML.encode("utf-8"))
    conn.execute(
        "INSERT INTO Msg_0123456789abcdef0123456789abcdef VALUES(1, 2, 1790000100, ?, 4)",
        (compressed,),
    )
    conn.commit()
    conn.close()

    output = tmp_path / "cards.jsonl"
    result = discover_cards(
        message_dir, output, max_decompressed_bytes=1024 * 1024
    )
    assert result["articles"] == 1
    row = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
    assert row["title"] == "Example article"
