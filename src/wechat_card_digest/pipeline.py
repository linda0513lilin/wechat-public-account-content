from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from .config import Config
from .digest import assemble_report, generate_with_llm, render_extractive
from .extract import discover_cards
from .fetch import fetch_article
from .mirror import refresh_mirror
from .pdf import generate_pdf
from .select import select_articles
from .store import Store
from .util import atomic_write_text, local_now
from .webhook import send_webhook


class PipelineError(RuntimeError):
    pass


def load_cards_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def discover(config: Config, *, force: bool = False) -> dict[str, Any]:
    config.ensure_directories()
    store = Store(config.paths.database)
    store.initialize()
    mirror_result: dict[str, Any] | None = None
    if config.paths.message_dir:
        message_dir = config.paths.message_dir
    else:
        mirror_result = refresh_mirror(config, force=force)
        message_dir = config.paths.mirror_dir
    extracted = discover_cards(
        message_dir,
        config.paths.cards_jsonl,
        max_decompressed_bytes=config.discovery.max_decompressed_bytes,
        account_allowlist=config.discovery.account_allowlist,
    )
    cards = load_cards_jsonl(config.paths.cards_jsonl)
    stored = store.upsert_cards(cards)
    return {
        "status": "success",
        "mirror": mirror_result,
        "extract": extracted,
        "store": stored,
        "database": str(config.paths.database),
        "integrity_check": store.integrity_check(),
    }


def _select_for_window(
    config: Config,
    store: Store,
    *,
    now_ts: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    current = int(time.time()) if now_ts is None else now_ts
    since_ts = current - config.selection.lookback_hours * 3600
    candidates = store.candidates(
        since_ts=since_ts,
        account_allowlist=config.discovery.account_allowlist,
    )
    selected, rejected = select_articles(
        candidates, config=config.selection, now_ts=current
    )
    return selected, rejected, len(candidates)


def fetch_selected_content(
    config: Config,
    store: Store,
    selected: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    ready: list[dict[str, Any]] = []
    for index, article in enumerate(selected):
        content = str(article.get("content") or "")
        content_is_ready = (
            article.get("content_status") == "success"
            and len(content) >= config.fetch.min_content_chars
        )
        if content_is_ready:
            ready.append(article)
            continue
        try:
            fetched = fetch_article(str(article["url"]), config.fetch)
        except Exception as exc:  # noqa: BLE001
            store.update_content(
                str(article["id"]),
                content="",
                status="error",
                error=f"{type(exc).__name__}: {exc}",
            )
            article["content_status"] = "error"
            article["content_error"] = f"{type(exc).__name__}: {exc}"
        else:
            store.update_content(
                str(article["id"]), content=fetched.content, status="success"
            )
            article["content"] = fetched.content
            article["content_status"] = "success"
            article["content_error"] = ""
            if fetched.title:
                article["fetched_title"] = fetched.title
            ready.append(article)
        if index + 1 < len(selected) and config.fetch.delay_seconds > 0:
            time.sleep(config.fetch.delay_seconds)
    return ready


def collect_content(
    config: Config,
    *,
    force_discovery: bool = False,
    lookback_hours: int | None = None,
    limit: int | None = None,
    retry_errors: bool | None = None,
) -> dict[str, Any]:
    """Collect third-party article bodies without selection, an LLM, or delivery."""
    discovery = discover(config, force=force_discovery)
    store = Store(config.paths.database)
    current = int(time.time())
    lookback = config.collect.lookback_hours if lookback_hours is None else lookback_hours
    max_articles = config.collect.max_articles if limit is None else limit
    should_retry = config.collect.retry_errors if retry_errors is None else retry_errors
    articles = store.collection_candidates(
        since_ts=current - lookback * 3600,
        account_allowlist=config.discovery.account_allowlist,
        limit=max_articles,
        retry_errors=should_retry,
    )
    succeeded = 0
    failed = 0
    outcomes: list[dict[str, Any]] = []
    for index, article in enumerate(articles):
        try:
            fetched = fetch_article(str(article["url"]), config.fetch)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            error = f"{type(exc).__name__}: {exc}"
            store.update_content(
                str(article["id"]), content="", status="error", error=error
            )
            outcomes.append(
                {
                    "title": article["title"],
                    "account_name": article["account_name"],
                    "status": "error",
                    "error": error,
                }
            )
        else:
            succeeded += 1
            store.update_content(
                str(article["id"]), content=fetched.content, status="success"
            )
            outcomes.append(
                {
                    "title": article["title"],
                    "account_name": article["account_name"],
                    "status": "success",
                    "content_chars": len(fetched.content),
                }
            )
        if index + 1 < len(articles) and config.fetch.delay_seconds > 0:
            time.sleep(config.fetch.delay_seconds)
    return {
        "status": "success" if failed == 0 else "partial",
        "discovery": discovery,
        "attempted": len(articles),
        "content_success": succeeded,
        "content_failed": failed,
        "lookback_hours": lookback,
        "limit": max_articles,
        "retry_errors": should_retry,
        "database": str(config.paths.database),
        "articles": outcomes,
    }


def write_articles_jsonl(path: Path, articles: list[dict[str, Any]]) -> int:
    text = "".join(json.dumps(article, ensure_ascii=False) + "\n" for article in articles)
    atomic_write_text(path, text)
    return len(articles)


def export_content(
    config: Config,
    *,
    output: Path | None = None,
    since_hours: int = 168,
    include_pending: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Export collected content as portable JSONL for arbitrary downstream consumers."""
    config.ensure_directories()
    store = Store(config.paths.database)
    store.initialize()
    output_path = (output or config.paths.work_dir / "articles.jsonl").expanduser().resolve()
    articles = store.export_articles(
        since_ts=int(time.time()) - since_hours * 3600,
        account_allowlist=config.discovery.account_allowlist,
        success_only=not include_pending,
        limit=limit,
    )
    count = write_articles_jsonl(output_path, articles)
    return {
        "status": "success",
        "output": str(output_path),
        "articles": count,
        "since_hours": since_hours,
        "include_pending": include_pending,
        "bytes": output_path.stat().st_size,
    }


def generate_report(
    config: Config,
    *,
    extractive: bool = False,
    report_date: date | None = None,
    deliver: bool = True,
) -> dict[str, Any]:
    config.ensure_directories()
    store = Store(config.paths.database)
    store.initialize()
    run_id = f"run-{uuid.uuid4().hex[:12]}"
    day = report_date or local_now().date()
    store.begin_run(run_id, day.isoformat())
    try:
        selected, rejected, candidate_count = _select_for_window(config, store)
        ready = fetch_selected_content(config, store, selected)
        if len(ready) < config.selection.min_articles:
            raise PipelineError(
                f"not enough usable articles: {len(ready)} < {config.selection.min_articles}"
            )
        if extractive or not config.llm.enabled:
            report = render_extractive(ready, report_date=day)
            mode = "extractive"
        else:
            body = generate_with_llm(ready, report_date=day, config=config.llm)
            report = assemble_report(body, ready, report_date=day)
            mode = "llm"

        markdown_path = config.paths.reports_dir / f"{day.isoformat()}.md"
        atomic_write_text(markdown_path, report)
        pdf_path: Path | None = None
        if config.pdf.enabled:
            pdf_path = config.paths.reports_dir / f"{day.isoformat()}.pdf"
            generate_pdf(report, pdf_path, config.pdf)

        delivery: dict[str, Any] = {"status": "skipped", "reason": "delivery disabled"}
        if deliver:
            delivery = send_webhook(
                config, markdown=report, title=f"Industry Daily {day.isoformat()}"
            )
        details = {
            "mode": mode,
            "candidates": candidate_count,
            "selected": len(selected),
            "usable_after_fetch": len(ready),
            "rejected": len(rejected),
            "delivery": delivery,
            "pdf": str(pdf_path) if pdf_path else "",
        }
        store.finish_run(
            run_id,
            status="success",
            report_path=str(markdown_path),
            article_count=len(ready),
            details=details,
        )
        return {
            "status": "success",
            "run_id": run_id,
            "report": str(markdown_path),
            "pdf": str(pdf_path) if pdf_path else None,
            "report_length": len(report),
            **details,
        }
    except Exception as exc:
        store.finish_run(run_id, status="failed", error=f"{type(exc).__name__}: {exc}")
        raise


def run_once(
    config: Config,
    *,
    force_discovery: bool = False,
    extractive: bool = False,
    deliver: bool = True,
) -> dict[str, Any]:
    discovery = discover(config, force=force_discovery)
    report = generate_report(config, extractive=extractive, deliver=deliver)
    return {"status": "success", "discovery": discovery, "report": report}


def create_demo(output_dir: Path) -> dict[str, Any]:
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    db_path = output_dir / "demo.db"
    if db_path.exists():
        raise FileExistsError(f"demo database already exists: {db_path}")
    store = Store(db_path)
    store.initialize()
    now = int(time.time())
    biz_a = "MDEyMzQ1Njc4OQ=="
    biz_b = "OTg3NjU0MzIxMA=="
    cards = [
        {
            "url": "https://mp.weixin.qq.com/s/demo-policy",
            "title": "Example policy update launches a new pilot program",
            "biz": biz_a,
            "account_name": "Example Policy Source",
            "publish_time": now - 3600,
            "digest": "A synthetic policy source for testing the local selection pipeline.",
        },
        {
            "url": "https://mp.weixin.qq.com/s/demo-ai",
            "title": "Example AI project releases an open model",
            "biz": biz_b,
            "account_name": "Example Technology Source",
            "publish_time": now - 1800,
            "digest": "A synthetic technology item used only for the offline demo.",
        },
    ]
    store.upsert_cards(cards)
    candidates = store.candidates(since_ts=now - 86400)
    for article in candidates:
        body = (
            f"Synthetic body for {article['title']}. "
            "This offline fixture demonstrates third-party public-account content collection. "
            * 4
        )
        store.update_content(article["id"], content=body, status="success")
    collected = store.export_articles(since_ts=now - 86400)
    content_path = output_dir / "articles.jsonl"
    write_articles_jsonl(content_path, collected)
    report = render_extractive(candidates, report_date=local_now().date())
    report_path = output_dir / f"{local_now().date().isoformat()}.md"
    atomic_write_text(report_path, report)
    return {
        "status": "success",
        "database": str(db_path),
        "content": str(content_path),
        "report": str(report_path),
        "articles": len(candidates),
        "sha256": hashlib.sha256(report.encode("utf-8")).hexdigest(),
    }
