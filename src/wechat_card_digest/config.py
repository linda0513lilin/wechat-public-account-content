from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class PathsConfig:
    work_dir: Path
    reports_dir: Path
    message_dir: Path | None = None
    encrypted_source: Path | None = None
    key_file: Path | None = None
    key_name: str = "message/biz_message_0.db"

    @property
    def database(self) -> Path:
        return self.work_dir / "cards.db"

    @property
    def cards_jsonl(self) -> Path:
        return self.work_dir / "cards.jsonl"

    @property
    def mirror_dir(self) -> Path:
        return self.work_dir / "mirror"

    @property
    def mirror_database(self) -> Path:
        return self.mirror_dir / "biz_message_0.db"

    @property
    def refresh_state(self) -> Path:
        return self.mirror_dir / "refresh_state.json"


@dataclass(frozen=True)
class DiscoveryConfig:
    encrypted_page_size: int = 4096
    encrypted_reserve_size: int = 80
    max_decompressed_bytes: int = 64 * 1024 * 1024
    account_allowlist: tuple[str, ...] = ()


@dataclass(frozen=True)
class FetchConfig:
    timeout_seconds: int = 30
    delay_seconds: float = 1.5
    min_content_chars: int = 200
    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )


@dataclass(frozen=True)
class CollectConfig:
    lookback_hours: int = 168
    max_articles: int = 50
    retry_errors: bool = False


@dataclass(frozen=True)
class SelectionConfig:
    lookback_hours: int = 36
    max_articles: int = 8
    min_articles: int = 1
    same_source_limit: int = 1
    high_value_keywords: tuple[str, ...] = (
        "政策",
        "发布",
        "启动",
        "试点",
        "中标",
        "采购",
        "融资",
        "开源",
        "大模型",
        "智能体",
    )
    downrank_keywords: tuple[str, ...] = ("报名", "直播预告", "活动预告", "招聘", "日历")


@dataclass(frozen=True)
class LLMConfig:
    enabled: bool = True
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4.1-mini"
    api_key_env: str = "OPENAI_API_KEY"
    temperature: float = 0.2
    timeout_seconds: int = 180


@dataclass(frozen=True)
class DeliveryConfig:
    webhook_provider: str = "none"
    webhook_url_env: str = "DIGEST_WEBHOOK_URL"
    dingtalk_secret_env: str = "DINGTALK_SECRET"


@dataclass(frozen=True)
class PDFConfig:
    enabled: bool = False
    font_regular: Path | None = None
    font_bold: Path | None = None


@dataclass(frozen=True)
class Config:
    path: Path
    paths: PathsConfig
    discovery: DiscoveryConfig = field(default_factory=DiscoveryConfig)
    collect: CollectConfig = field(default_factory=CollectConfig)
    fetch: FetchConfig = field(default_factory=FetchConfig)
    selection: SelectionConfig = field(default_factory=SelectionConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    delivery: DeliveryConfig = field(default_factory=DeliveryConfig)
    pdf: PDFConfig = field(default_factory=PDFConfig)

    @classmethod
    def load(cls, path: str | Path) -> Config:
        config_path = Path(path).expanduser().resolve()
        if not config_path.is_file():
            raise ConfigError(f"config file not found: {config_path}")
        try:
            raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"invalid TOML: {exc}") from exc
        base = config_path.parent

        def section(name: str) -> dict[str, Any]:
            value = raw.get(name, {})
            if not isinstance(value, dict):
                raise ConfigError(f"[{name}] must be a table")
            return value

        def path_value(value: Any, *, required: bool = False) -> Path | None:
            text = str(value or "").strip()
            if not text:
                if required:
                    raise ConfigError("required path is empty")
                return None
            result = Path(text).expanduser()
            if not result.is_absolute():
                result = base / result
            return result.resolve()

        path_raw = section("paths")
        work_dir = path_value(path_raw.get("work_dir", "./data"), required=True)
        reports_raw = path_raw.get("reports_dir")
        reports_dir = (
            path_value(reports_raw, required=True)
            if reports_raw
            else work_dir / "reports"
        )
        assert work_dir is not None and reports_dir is not None
        paths = PathsConfig(
            work_dir=work_dir,
            reports_dir=reports_dir,
            message_dir=path_value(path_raw.get("message_dir")),
            encrypted_source=path_value(path_raw.get("encrypted_source")),
            key_file=path_value(path_raw.get("key_file")),
            key_name=str(path_raw.get("key_name", "message/biz_message_0.db")),
        )
        if not paths.message_dir and not (paths.encrypted_source and paths.key_file):
            raise ConfigError(
                "configure either paths.message_dir or both "
                "paths.encrypted_source and paths.key_file"
            )

        discovery_raw = section("discovery")
        discovery = DiscoveryConfig(
            encrypted_page_size=int(discovery_raw.get("encrypted_page_size", 4096)),
            encrypted_reserve_size=int(
                discovery_raw.get("encrypted_reserve_size", 80)
            ),
            max_decompressed_bytes=int(
                discovery_raw.get("max_decompressed_bytes", 64 * 1024 * 1024)
            ),
            account_allowlist=tuple(
                str(item).strip()
                for item in discovery_raw.get("account_allowlist", [])
                if str(item).strip()
            ),
        )

        fetch_raw = section("fetch")
        fetch = FetchConfig(
            timeout_seconds=int(fetch_raw.get("timeout_seconds", 30)),
            delay_seconds=float(fetch_raw.get("delay_seconds", 1.5)),
            min_content_chars=int(fetch_raw.get("min_content_chars", 200)),
            user_agent=str(fetch_raw.get("user_agent", FetchConfig.user_agent)),
        )

        collect_raw = section("collect")
        collect = CollectConfig(
            lookback_hours=int(collect_raw.get("lookback_hours", 168)),
            max_articles=int(collect_raw.get("max_articles", 50)),
            retry_errors=bool(collect_raw.get("retry_errors", False)),
        )

        selection_raw = section("selection")
        selection = SelectionConfig(
            lookback_hours=int(selection_raw.get("lookback_hours", 36)),
            max_articles=int(selection_raw.get("max_articles", 8)),
            min_articles=int(selection_raw.get("min_articles", 1)),
            same_source_limit=int(selection_raw.get("same_source_limit", 1)),
            high_value_keywords=tuple(
                str(item).strip()
                for item in selection_raw.get(
                    "high_value_keywords", SelectionConfig.high_value_keywords
                )
                if str(item).strip()
            ),
            downrank_keywords=tuple(
                str(item).strip()
                for item in selection_raw.get(
                    "downrank_keywords", SelectionConfig.downrank_keywords
                )
                if str(item).strip()
            ),
        )

        llm_raw = section("llm")
        llm = LLMConfig(
            enabled=bool(llm_raw.get("enabled", True)),
            base_url=str(llm_raw.get("base_url", "https://api.openai.com/v1")),
            model=str(llm_raw.get("model", "gpt-4.1-mini")),
            api_key_env=str(llm_raw.get("api_key_env", "OPENAI_API_KEY")),
            temperature=float(llm_raw.get("temperature", 0.2)),
            timeout_seconds=int(llm_raw.get("timeout_seconds", 180)),
        )

        delivery_raw = section("delivery")
        delivery = DeliveryConfig(
            webhook_provider=str(delivery_raw.get("webhook_provider", "none")),
            webhook_url_env=str(
                delivery_raw.get("webhook_url_env", "DIGEST_WEBHOOK_URL")
            ),
            dingtalk_secret_env=str(
                delivery_raw.get("dingtalk_secret_env", "DINGTALK_SECRET")
            ),
        )

        pdf_raw = section("pdf")
        pdf = PDFConfig(
            enabled=bool(pdf_raw.get("enabled", False)),
            font_regular=path_value(pdf_raw.get("font_regular")),
            font_bold=path_value(pdf_raw.get("font_bold")),
        )
        return cls(
            path=config_path,
            paths=paths,
            discovery=discovery,
            collect=collect,
            fetch=fetch,
            selection=selection,
            llm=llm,
            delivery=delivery,
            pdf=pdf,
        )

    def ensure_directories(self) -> None:
        self.paths.work_dir.mkdir(parents=True, exist_ok=True)
        self.paths.reports_dir.mkdir(parents=True, exist_ok=True)
