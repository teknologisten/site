import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if value.startswith("#"):
            value = ""
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        os.environ.setdefault(key.strip(), value)


def _get(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def _int(key: str, default: int) -> int:
    try:
        return int(_get(key, str(default)))
    except ValueError:
        return default


def _float(key: str, default: float) -> float:
    try:
        return float(_get(key, str(default)))
    except ValueError:
        return default


def _bool(key: str, default: bool = False) -> bool:
    return _get(key, str(default)).lower() in {"1", "true", "yes", "on"}


def _list(key: str) -> list[str]:
    return [item.strip() for item in _get(key).split(",") if item.strip()]


def _path(key: str, default: Path) -> Path:
    value = _get(key)
    if not value:
        return default
    path = Path(value).expanduser()
    return path if path.is_absolute() else (ROOT / path).resolve()


def _default_data() -> Path:
    sibling = ROOT.parent / "data"
    return sibling if sibling.exists() else ROOT / "data"


def _review_chain() -> list[dict]:
    chain = []
    for entry in _list("REVIEW_CHAIN"):
        parts = [part.strip() for part in entry.split("|")]
        provider = parts[0].lower() if parts else ""
        if not provider:
            continue
        model = parts[1] if len(parts) > 1 else ""
        key = parts[2] if len(parts) > 2 else ""
        base_url = parts[3] if len(parts) > 3 else ""
        if not key:
            key = _get(f"{provider.upper()}_API_KEY")
        if not key:
            key = _get("REVIEW_API_KEY")
        if not key and provider == _get("LLM_PROVIDER", "").lower():
            key = _get("LLM_API_KEY")
        chain.append(
            {
                "provider": provider,
                "api_key": key,
                "base_url": base_url,
                "model": model,
                "models": [],
                "timeout": _int("REVIEW_TIMEOUT", 90),
                "temperature": _float("REVIEW_TEMPERATURE", 0.1),
                "max_chars": _int("LLM_MAX_CHARS", 12000),
                "min_interval": _float("LLM_MIN_INTERVAL_SECONDS", 15.0),
            }
        )
    if chain:
        return chain
    provider = _get("REVIEW_PROVIDER", "gemini").lower()
    return [
        {
            "provider": provider,
            "api_key": _get("REVIEW_API_KEY")
            or _get(f"{provider.upper()}_API_KEY")
            or _get("LLM_API_KEY"),
            "base_url": _get("REVIEW_BASE_URL"),
            "model": _get("REVIEW_MODEL", "gemini-3.1-flash-lite"),
            "models": [],
            "timeout": _int("REVIEW_TIMEOUT", 90),
            "temperature": _float("REVIEW_TEMPERATURE", 0.1),
            "max_chars": _int("LLM_MAX_CHARS", 12000),
            "min_interval": _float("LLM_MIN_INTERVAL_SECONDS", 15.0),
        }
    ]


def _queries() -> list[dict]:
    queries = []
    for entry in _list("SEARCH_QUERIES"):
        parts = entry.split("|", 1)
        queries.append(
            {
                "query": parts[0].strip(),
                "category": parts[1].strip() if len(parts) > 1 else "teknologi",
            }
        )
    return queries


def load_config() -> dict:
    _load_dotenv(ROOT / ".env")
    return {
        "paths": {
            "data": _path("DATA_DIR", _default_data()),
            "output": _path("OUTPUT_DIR", ROOT / "site"),
        },
        "site": {
            "name": _get("SITE_NAME", "Nyheter"),
            "base_url": _get("SITE_BASE_URL", "http://localhost:8000").rstrip("/"),
            "language": _get("SITE_LANGUAGE", "nb"),
            "description": _get("SITE_DESCRIPTION"),
            "owner": _get("SITE_OWNER", _get("SITE_NAME", "Nyheter")),
            "user_agent": _get("USER_AGENT", "Mozilla/5.0 (X11; Linux x86_64; rv:136.0) Gecko/20100101 Firefox/136.0"),
        },
        "llm": {
            "provider": _get("LLM_PROVIDER", "groq").lower(),
            "api_key": _get("LLM_API_KEY"),
            "api_keys": _list("LLM_API_KEYS"),
            "base_url": _get("LLM_BASE_URL"),
            "model": _get("LLM_MODEL"),
            "models": _list("LLM_MODELS"),
            "timeout": _int("LLM_TIMEOUT", 90),
            "temperature": _float("LLM_TEMPERATURE", 0.2),
            "max_chars": _int("LLM_MAX_CHARS", 12000),
            "min_interval": _float("LLM_MIN_INTERVAL_SECONDS", 15.0),
        },
        "search": {
            "user_agent": _get("USER_AGENT", "Mozilla/5.0 (X11; Linux x86_64; rv:136.0) Gecko/20100101 Firefox/136.0"),
            "provider": _get("SEARCH_PROVIDER", "duckduckgo").lower(),
            "api_key": _get("SEARCH_API_KEY"),
            "cx": _get("SEARCH_CX"),
            "queries": _queries(),
            "domains": _list("SOURCE_DOMAINS"),
            "topic_keywords": _list("TOPIC_KEYWORDS"),
            "min_topic_hits": _int("MIN_TOPIC_HITS", 1),
            "lookback_hours": _int("LOOKBACK_HOURS", 6),
            "fallback_lookback_hours": _int("FALLBACK_LOOKBACK_HOURS", 24),
            "results_per_query": _int("RESULTS_PER_QUERY", 8),
            "gdelt_delay": _float("GDELT_DELAY_SECONDS", 2.0),
            "timeout": _int("REQUEST_TIMEOUT", 25),
            "gdelt_timeout": _int("GDELT_TIMEOUT", 40),
        },
        "limits": {
            "max_workers": _int("MAX_FETCH_WORKERS", 6),
        },
        "images": {
            "user_agent": _get("IMAGE_USER_AGENT", "Mozilla/5.0 (X11; Linux x86_64; rv:136.0) Gecko/20100101 Firefox/136.0"),
            "api_user_agent": _get("API_USER_AGENT", "Mozilla/5.0 (X11; Linux x86_64; rv:136.0) Gecko/20100101 Firefox/136.0"),
            "stock_enabled": _bool("IMAGE_STOCK_ENABLED", True),
            "stock_licenses": _get("IMAGE_STOCK_LICENSES", "cc0,pdm,by,by-sa"),
            "ai_enabled": _bool("IMAGE_AI_ENABLED", True),
            "pixabay_key": _get("PIXABAY_API_KEY"),
            "unsplash_key": _get("UNSPLASH_ACCESS_KEY"),
            "timeout": _int("IMAGE_TIMEOUT", 25),
            "max_width": _int("IMAGE_MAX_WIDTH", 1200),
            "max_height": _int("IMAGE_MAX_HEIGHT", 630),
            "min_source_width": _int("IMAGE_MIN_SOURCE_WIDTH", 900),
            "min_source_height": _int("IMAGE_MIN_SOURCE_HEIGHT", 500),
            "quality": _int("IMAGE_JPEG_QUALITY", 88),
            "compress_after_days": _int("IMAGE_COMPRESS_AFTER_DAYS", 30),
            "compress_quality": _int("IMAGE_COMPRESS_QUALITY", 68),
            "compress_max_width": _int("IMAGE_COMPRESS_MAX_WIDTH", 1100),
            "compress_min_bytes": _int("IMAGE_COMPRESS_MIN_BYTES", 60000),
        },
        "review": {
            "enabled": _bool("REVIEW_ENABLED", True),
            "chain": _review_chain(),
        },
        "analytics": {
            "goatcounter_site": _get("GOATCOUNTER_SITE"),
            "goatcounter_token": _get("GOATCOUNTER_TOKEN"),
            "most_read_days": _int("MOST_READ_DAYS", 7),
            "most_read_count": _int("MOST_READ_COUNT", 10),
        },
        "pagination": {"page_size": _int("PAGE_SIZE", 8)},
        "schedule": {
            "min_hours": _float("SCHEDULE_MIN_HOURS", 3.0),
            "max_hours": _float("SCHEDULE_MAX_HOURS", 9.0),
            "articles_min": _int("ARTICLES_MIN_PER_RUN", 2),
            "articles_max": _int("ARTICLES_MAX_PER_RUN", 6),
            "daily_min": _int("ARTICLES_MIN_PER_DAY", 5),
            "daily_max": _int("ARTICLES_MAX_PER_DAY", 20),
        },
        "ads": {
            "enabled": _bool("ADS_ENABLED", True),
            # Public AdSense client ID; empty env values fall back to it.
            "client_id": _get("ADS_CLIENT_ID") or "ca-pub-6747370407596175",
            "slots": {
                "header": _get("ADS_SLOT_HEADER"),
                "sidebar": _get("ADS_SLOT_SIDEBAR"),
                "in_article_top": _get("ADS_SLOT_IN_ARTICLE_TOP"),
                "in_article": _get("ADS_SLOT_IN_ARTICLE"),
                "footer": _get("ADS_SLOT_FOOTER"),
            },
        },
    }
