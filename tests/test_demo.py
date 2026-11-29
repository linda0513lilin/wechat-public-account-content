from __future__ import annotations

import json
from pathlib import Path

from wechat_card_digest.pipeline import create_demo


def test_offline_demo(tmp_path) -> None:
    result = create_demo(tmp_path / "demo")
    assert result["status"] == "success"
    assert result["articles"] == 2
    content = Path(result["content"]).read_text(encoding="utf-8").splitlines()
    assert len(content) == 2
    assert json.loads(content[0])["content"]
    report = Path(result["report"]).read_text(encoding="utf-8")
    assert "## Daily Brief" in report
    assert "## Sources" in report
