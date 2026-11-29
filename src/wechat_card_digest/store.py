from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .util import iso_timestamp

SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
    account_key TEXT PRIMARY KEY,
    account_name TEXT NOT NULL,
    biz TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS articles (
    id TEXT PRIMARY KEY,
    account_key TEXT NOT NULL REFERENCES feeds(account_key),
    title TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    digest TEXT NOT NULL DEFAULT '',
    cover TEXT NOT NULL DEFAULT '',
    publish_time INTEGER NOT NULL,
    publish_at TEXT NOT NULL,
    wechat_message_time INTEGER NOT NULL DEFAULT 0,
    wechat_server_id TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    content_status TEXT NOT NULL DEFAULT 'pending',
    content_error TEXT NOT NULL DEFAULT '',
    fetched_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_articles_publish_time
ON articles(publish_time DESC);

CREATE INDEX IF NOT EXISTS idx_articles_account_time
ON articles(account_key, publish_time DESC);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    report_date TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    report_path TEXT,
    article_count INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}'
);
"""


def account_key_for_biz(biz: str) -> str:
    digits = ""
    try:
        decoded = base64.b64decode(
            biz + "=" * (-len(biz) % 4), validate=True
        ).decode("ascii")
        if decoded.isdigit():
            digits = decoded
    except (ValueError, UnicodeDecodeError):
        pass
    if not digits:
        digits = "".join(ch for ch in biz if ch.isdigit())
    if digits:
        return f"account-{digits}"
    return "account-" + hashlib.sha256(biz.encode("utf-8")).hexdigest()[:20]


class Store:
    def __init__(self, path: Path):
        self.path = path

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    def integrity_check(self) -> str:
        with self.connect() as conn:
            return str(conn.execute("PRAGMA integrity_check").fetchone()[0])

    def upsert_cards(self, cards: Iterable[dict[str, Any]]) -> dict[str, int]:
        inserted = updated = unchanged = skipped = 0
        now = iso_timestamp()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for card in cards:
                url = str(card.get("url") or "").strip()
                title = str(card.get("title") or "").strip()
                biz = str(card.get("biz") or "").strip()
                if not url or not title or not biz:
                    skipped += 1
                    continue
                account_name = str(card.get("account_name") or "Unknown account").strip()
                publish_time = int(card.get("publish_time") or 0)
                if publish_time <= 0:
                    publish_time = int(time.time())
                account_key = account_key_for_biz(biz)
                conn.execute(
                    """
                    INSERT INTO feeds(account_key, account_name, biz, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(account_key) DO UPDATE SET
                        account_name = excluded.account_name,
                        biz = excluded.biz,
                        updated_at = excluded.updated_at
                    """,
                    (account_key, account_name, biz, now, now),
                )
                existing = conn.execute(
                    "SELECT id, title, digest, cover FROM articles WHERE url = ?", (url,)
                ).fetchone()
                article_id = "card-" + hashlib.sha256(url.encode("utf-8")).hexdigest()
                digest = str(card.get("digest") or "")
                cover = str(card.get("cover") or "")
                if existing:
                    if (
                        str(existing["title"]) == title
                        and str(existing["digest"]) == digest
                        and str(existing["cover"]) == cover
                    ):
                        unchanged += 1
                    else:
                        conn.execute(
                            """
                            UPDATE articles SET title = ?, digest = ?, cover = ?,
                                account_key = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (title, digest, cover, account_key, now, existing["id"]),
                        )
                        updated += 1
                    continue
                conn.execute(
                    """
                    INSERT INTO articles(
                        id, account_key, title, url, digest, cover,
                        publish_time, publish_at, wechat_message_time,
                        wechat_server_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        article_id,
                        account_key,
                        title,
                        url,
                        digest,
                        cover,
                        publish_time,
                        str(card.get("publish_at") or iso_timestamp(publish_time)),
                        int(card.get("wechat_message_time") or 0),
                        str(card.get("wechat_server_id") or ""),
                        now,
                        now,
                    ),
                )
                inserted += 1
            conn.commit()
        return {
            "received": inserted + updated + unchanged + skipped,
            "inserted": inserted,
            "updated": updated,
            "unchanged": unchanged,
            "skipped": skipped,
        }

    def candidates(
        self,
        *,
        since_ts: int,
        account_allowlist: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT a.*, f.account_name
            FROM articles a
            JOIN feeds f ON f.account_key = a.account_key
            WHERE a.publish_time >= ?
        """
        params: list[Any] = [since_ts]
        if account_allowlist:
            placeholders = ",".join("?" for _ in account_allowlist)
            sql += f" AND f.account_name IN ({placeholders})"
            params.extend(account_allowlist)
        sql += " ORDER BY a.publish_time DESC, a.title ASC"
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def collection_candidates(
        self,
        *,
        since_ts: int,
        account_allowlist: tuple[str, ...] = (),
        limit: int = 50,
        retry_errors: bool = False,
    ) -> list[dict[str, Any]]:
        """Return recent articles whose public body still needs to be collected."""
        sql = """
            SELECT a.*, f.account_name
            FROM articles a
            JOIN feeds f ON f.account_key = a.account_key
            WHERE a.publish_time >= ?
              AND a.content_status != 'success'
        """
        params: list[Any] = [since_ts]
        if not retry_errors:
            sql += " AND a.content_status != 'error'"
        if account_allowlist:
            placeholders = ",".join("?" for _ in account_allowlist)
            sql += f" AND f.account_name IN ({placeholders})"
            params.extend(account_allowlist)
        sql += " ORDER BY a.publish_time DESC, a.title ASC LIMIT ?"
        params.append(max(1, int(limit)))
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def export_articles(
        self,
        *,
        since_ts: int,
        account_allowlist: tuple[str, ...] = (),
        success_only: bool = True,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT a.*, f.account_name
            FROM articles a
            JOIN feeds f ON f.account_key = a.account_key
            WHERE a.publish_time >= ?
        """
        params: list[Any] = [since_ts]
        if success_only:
            sql += " AND a.content_status = 'success'"
        if account_allowlist:
            placeholders = ",".join("?" for _ in account_allowlist)
            sql += f" AND f.account_name IN ({placeholders})"
            params.extend(account_allowlist)
        sql += " ORDER BY a.publish_time DESC, a.title ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(max(1, int(limit)))
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def update_content(
        self,
        article_id: str,
        *,
        content: str,
        status: str,
        error: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE articles SET content = ?, content_status = ?, content_error = ?,
                    fetched_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (content, status, error, iso_timestamp(), iso_timestamp(), article_id),
            )

    def stats(self) -> dict[str, Any]:
        with self.connect() as conn:
            feeds = int(conn.execute("SELECT COUNT(*) FROM feeds").fetchone()[0])
            articles = int(conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0])
            content_ok = int(
                conn.execute(
                    "SELECT COUNT(*) FROM articles WHERE content_status = 'success'"
                ).fetchone()[0]
            )
            recent = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT title, url, account_name, publish_at, content_status
                    FROM articles a JOIN feeds f USING(account_key)
                    ORDER BY publish_time DESC LIMIT 10
                    """
                ).fetchall()
            ]
        return {
            "feeds": feeds,
            "articles": articles,
            "content_success": content_ok,
            "recent": recent,
        }

    def begin_run(self, run_id: str, report_date: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO runs(id, report_date, started_at, status)
                VALUES (?, ?, ?, 'running')
                """,
                (run_id, report_date, iso_timestamp()),
            )

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        report_path: str = "",
        article_count: int = 0,
        error: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE runs SET finished_at = ?, status = ?, report_path = ?,
                    article_count = ?, error = ?, details_json = ?
                WHERE id = ?
                """,
                (
                    iso_timestamp(),
                    status,
                    report_path,
                    article_count,
                    error,
                    json.dumps(details or {}, ensure_ascii=False),
                    run_id,
                ),
            )
