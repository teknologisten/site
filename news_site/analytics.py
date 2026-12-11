import re
from datetime import datetime, timedelta, timezone

import requests

ARTICLE_REF = re.compile(r"^/artikkel/([^/]+?)(?:/index\.html)?/?$")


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
            f"https://{site}/api/v0/stats/hits",
            params={
                "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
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
    counts: dict[str, int] = {}
    for row in response.json().get("hits", []):
        path = str(row.get("path", "")).split("?", 1)[0]
        match = ARTICLE_REF.match(path)
        if not match:
            continue
        slug = match.group(1)
        if slug not in titles:
            continue
        # The same article can be recorded as both /slug/ and /slug/index.html.
        counts[slug] = counts.get(slug, 0) + int(row.get("count") or 0)
    ranked = [
        {"slug": slug, "title": titles[slug], "count": count}
        for slug, count in sorted(counts.items(), key=lambda item: item[1], reverse=True)
    ]
    return ranked[:limit]
