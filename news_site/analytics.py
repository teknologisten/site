import re
from datetime import datetime, timedelta, timezone

import requests

ARTICLE_REF = re.compile(r"^/artikkel/([^/]+)/?$")


def top(cfg: dict, titles: dict[str, str]) -> list[dict]:
    """Most read articles over the rolling window, from GoatCounter."""
    settings = cfg.get("analytics", {})
    site = str(settings.get("goatcounter_site", "")).strip()
    token = str(settings.get("goatcounter_token", "")).strip()
    if not site or not token:
        return []
    days = settings.get("most_read_days", 7)
    limit = settings.get("most_read_count", 10)
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    try:
        response = requests.get(
            f"https://{site}/api/v0/stats/toprefs",
            params={
                "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "path": "/artikkel",
                "limit": 100,
            },
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": cfg["site"]["user_agent"],
            },
            timeout=20,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        print(f"[warn] GoatCounter: {exc}")
        return []
    ranked = []
    for row in response.json().get("refs", []):
        match = ARTICLE_REF.match(str(row.get("ref", "")))
        if not match:
            continue
        slug = match.group(1)
        title = titles.get(slug)
        if not title:
            continue
        ranked.append({"slug": slug, "title": title, "count": int(row.get("count", 0))})
    return ranked[:limit]
