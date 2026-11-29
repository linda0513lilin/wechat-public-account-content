from __future__ import annotations

from datetime import date

from wechat_card_digest.digest import assemble_report, render_extractive
from wechat_card_digest.fetch import parse_article_html

HTML = """
<html><head>
<meta property="og:title" content="Meta title">
</head><body>
<h1 id="activity-name">Article title</h1>
<a id="js_name">Example Source</a>
<div id="js_content"><p>First paragraph.</p><p>Second paragraph.</p></div>
</body></html>
"""


def test_parse_article_html() -> None:
    article = parse_article_html(HTML, "https://mp.weixin.qq.com/s/example")
    assert article.title == "Article title"
    assert article.author == "Example Source"
    assert article.content == "First paragraph. Second paragraph."


def test_extractive_report_has_deterministic_sources() -> None:
    articles = [
        {
            "title": "Example headline",
            "digest": "Example summary",
            "account_name": "Example Source",
            "url": "https://mp.weixin.qq.com/s/example",
        }
    ]
    report = render_extractive(articles, report_date=date(2026, 1, 2))
    assert "# Industry Daily — 2026-01-02" in report
    assert "[Example headline](https://mp.weixin.qq.com/s/example)" in report
    body = assemble_report(
        "## Daily Brief\n\n1. **Item**\n\nDetails.",
        articles,
        report_date=date(2026, 1, 2),
    )
    assert body.count("## Sources") == 1
