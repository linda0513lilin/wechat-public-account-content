from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
import sys
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from xml.etree import ElementTree as ET

import zstandard

from .util import atomic_write_text

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
MSG_TABLE_RE = re.compile(r"^Msg_[0-9a-f]{32}$", re.I)
ARTICLE_URL_PREFIX = "https://mp.weixin.qq.com/"


def _local_iso(ts: int) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def decode_content(
    blob: object,
    compression_flag: object,
    *,
    max_decompressed_bytes: int = 64 * 1024 * 1024,
) -> str:
    if isinstance(blob, memoryview):
        blob = bytes(blob)
    if isinstance(blob, str):
        return blob
    if not isinstance(blob, (bytes, bytearray)):
        return ""
    data = bytes(blob)
    if data.startswith(ZSTD_MAGIC) or str(compression_flag) == "4":
        data = zstandard.ZstdDecompressor().decompress(
            data, max_output_size=max_decompressed_bytes
        )
    return data.decode("utf-8", "replace")


def _text(node: ET.Element | None, default: str = "") -> str:
    if node is None or node.text is None:
        return default
    return html.unescape(node.text).strip()


def _source_names(item: ET.Element) -> list[str]:
    names: list[str] = []
    for source in item.findall(".//source"):
        value = _text(source.find("./name"))
        if value and value not in names:
            names.append(value)
    return names


def _normalize_url(value: str) -> str:
    value = html.unescape(value).strip()
    if value.startswith("http://mp.weixin.qq.com/"):
        value = "https://" + value[len("http://") :]
    return value


def parse_article_items(xml_text: str, message_ts: int, server_id: str) -> list[dict[str, Any]]:
    if not xml_text.lstrip().startswith("<"):
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    articles: list[dict[str, Any]] = []
    root_sources = _source_names(root)
    for item in root.iter("item"):
        url_node = item.find("./url")
        if url_node is None:
            continue
        url = _normalize_url(_text(url_node))
        if not url.startswith(ARTICLE_URL_PREFIX):
            continue
        title = _text(item.find("./title")) or _text(item.find("./title_v2"))
        if not title:
            continue
        pub_raw = _text(item.find("./pub_time"))
        try:
            publish_time = int(pub_raw)
        except (TypeError, ValueError):
            publish_time = int(message_ts or 0)
        query = parse_qs(urlparse(url).query)
        biz = (query.get("__biz") or [""])[0]
        sources = _source_names(item) or root_sources
        articles.append(
            {
                "id": hashlib.sha256(url.encode("utf-8")).hexdigest(),
                "title": title,
                "url": url,
                "biz": biz,
                "account_name": sources[0] if sources else "",
                "source_names": sources,
                "publish_time": publish_time,
                "publish_at": _local_iso(publish_time),
                "digest": _text(item.find("./digest")) or _text(item.find("./summary")),
                "cover": _text(item.find("./cover")) or _text(item.find("./cover_235_1")),
                "wechat_message_time": int(message_ts or 0),
                "wechat_server_id": server_id or "",
            }
        )
    return articles


def extract_from_db(
    path: Path,
    *,
    max_decompressed_bytes: int,
) -> tuple[list[dict[str, Any]], int]:
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    articles: list[dict[str, Any]] = []
    failures = 0
    try:
        tables = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
            if MSG_TABLE_RE.match(str(row[0]))
        ]
        for table in tables:
            columns = {
                str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")')
            }
            if not {"local_id", "server_id", "create_time", "message_content"}.issubset(
                columns
            ):
                continue
            flag_column = (
                "WCDB_CT_message_content"
                if "WCDB_CT_message_content" in columns
                else "NULL"
            )
            sql = (
                "SELECT local_id, server_id, create_time, message_content, "
                f'{flag_column} AS compression_flag FROM "{table}" '
                "ORDER BY create_time DESC"
            )
            for row in conn.execute(sql):
                try:
                    content = decode_content(
                        row["message_content"],
                        row["compression_flag"],
                        max_decompressed_bytes=max_decompressed_bytes,
                    )
                    articles.extend(
                        parse_article_items(
                            content,
                            int(row["create_time"] or 0),
                            str(row["server_id"] or ""),
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    failures += 1
                    print(
                        f"decode warning db={path.name} table={table} "
                        f"local_id={row['local_id']}: {type(exc).__name__}",
                        file=sys.stderr,
                    )
    finally:
        conn.close()
    return articles, failures


def discover_cards(
    message_dir: Path,
    output: Path,
    *,
    max_decompressed_bytes: int,
    account_allowlist: tuple[str, ...] = (),
) -> dict[str, Any]:
    if not message_dir.is_dir():
        raise FileNotFoundError(f"message directory not found: {message_dir}")
    databases = sorted(message_dir.glob("biz_message_*.db"))
    if not databases:
        raise FileNotFoundError(f"no biz_message_*.db under {message_dir}")
    all_rows: list[dict[str, Any]] = []
    failures = 0
    for database in databases:
        rows, database_failures = extract_from_db(
            database, max_decompressed_bytes=max_decompressed_bytes
        )
        all_rows.extend(rows)
        failures += database_failures
    if account_allowlist:
        allowed = set(account_allowlist)
        all_rows = [row for row in all_rows if row.get("account_name") in allowed]
    deduped: OrderedDict[str, dict[str, Any]] = OrderedDict()
    for row in sorted(
        all_rows,
        key=lambda item: (int(item.get("publish_time") or 0), item.get("url", "")),
    ):
        deduped[str(row["url"])] = row
    final_rows = sorted(
        deduped.values(),
        key=lambda item: (int(item.get("publish_time") or 0), item.get("url", "")),
        reverse=True,
    )
    text = "".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        for row in final_rows
    )
    atomic_write_text(output, text)
    return {
        "status": "success",
        "databases": len(databases),
        "articles": len(final_rows),
        "decode_failures": failures,
        "output": str(output),
        "accounts": sorted({str(row.get("account_name") or "") for row in final_rows}),
    }
