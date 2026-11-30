import re
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urlparse

import requests
from bs4 import BeautifulSoup

from .extract import within_lookback
from .models import Discovery


def discover(cfg: dict) -> list[Discovery]:
    search = cfg["search"]
    seen: set[str] = set()
    results: list[Discovery] = []

    for index, spec in enumerate(search["queries"]):
        if index and search["provider"] == "gdelt":
            time.sleep(search["gdelt_delay"])
        hits, relaxed = _run_provider(spec["query"], search)
        for hit in hits:
            url = hit.url.split("#", 1)[0]
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            if not relaxed and not _allowed(url, search["domains"]):
                continue
            window = search["fallback_lookback_hours"] if relaxed else search["lookback_hours"]
            if not within_lookback(hit.published, window):
                continue
            seen.add(url)
            results.append(Discovery(url, hit.title, hit.snippet, spec["category"], hit.published))

    print(f"[info] {len(results)} treff fra søk")
    return results


def _allowed(url: str, domains: list[str]) -> bool:
    if not domains:
        return True
    host = urlparse(url).netloc.lower().removeprefix("www.")
    return any(host == d or host.endswith("." + d) for d in domains)


def _run_provider(query: str, search: dict) -> tuple[list[Discovery], bool]:
    provider = search["provider"]
    if provider == "gdelt":
        try:
            hits = _gdelt(query, search)
        except requests.RequestException as exc:
            print(f"[warn] GDELT feilet ({exc}), faller tilbake til Bing News uten domenefilter")
            return _fallback(query, search), True
        if hits:
            return hits, False
        print("[warn] GDELT ga 0 treff, prøver Bing News uten domenefilter")
        return _fallback(query, search), True
    try:
        if provider == "bing_news":
            return _bing_news(query, search), False
        if provider == "brave":
            return _brave(query, search), False
        if provider == "serper":
            return _serper(query, search), False
        if provider == "google":
            return _google(query, search), False
        return _duckduckgo(query, search), False
    except Exception as exc:
        print(f"[warn] søk feilet ({provider}): {exc}")
        return [], False


def _fallback(query: str, search: dict) -> list[Discovery]:
    try:
        return _bing_news(query, search)
    except Exception as exc:
        print(f"[warn] Bing News feilet også ({exc}), hopper over spørringen")
        return []


def _get(url: str, search: dict, headers: dict | None = None, retries: int = 1, **kwargs) -> requests.Response:
    base_headers = {"User-Agent": search.get("user_agent", "Mozilla/5.0 (X11; Linux x86_64; rv:136.0) Gecko/20100101 Firefox/136.0")}
    if headers:
        base_headers.update(headers)
    for attempt in range(retries + 1):
        try:
            response = requests.get(
                url,
                headers=base_headers,
                timeout=search["timeout"],
                **kwargs,
            )
            response.raise_for_status()
            return response
        except (requests.Timeout, requests.ConnectionError) as exc:
            if attempt >= retries:
                raise
            print(f"[warn] nettverksfeil ({exc}), prøver igjen")
            time.sleep(5)


def _duckduckgo(query: str, search: dict) -> list[Discovery]:
    html = _get(
        "https://html.duckduckgo.com/html/",
        search,
        params={"q": query, "df": "d", "kl": "no-no"},
    ).text
    soup = BeautifulSoup(html, "html.parser")
    results = []
    for link in soup.select("a.result__a", limit=search["results_per_query"]):
        href = link.get("href", "")
        if "uddg=" in href:
            href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
        snippet = link.find_parent(class_="result").select_one(".result__snippet")
        results.append(Discovery(href, link.get_text(" ", strip=True), snippet.get_text(" ", strip=True) if snippet else "", ""))
    return results


def _gdelt(query: str, search: dict) -> list[Discovery]:
    query = re.sub(r"site:([^\s]+)", r"domain:\1", query)
    params = {
        "query": query,
        "mode": "artlist",
        "format": "json",
        "timespan": f"{search['lookback_hours']}h",
        "sort": "datedesc",
        "maxrecords": search["results_per_query"],
    }
    for attempt in range(2):
        try:
            response = _get(
                "https://api.gdeltproject.org/api/v2/doc/doc",
                {**search, "timeout": search.get("gdelt_timeout", 40)},
                params=params,
                retries=0,
            )
            break
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 429 and attempt == 0:
                time.sleep(5)
                continue
            raise
    data = response.json()
    results = []
    for item in data.get("articles", []):
        raw_date = item.get("seendate", "")
        try:
            published = datetime.strptime(raw_date, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            published = ""
        title = _tidy(item.get("title", ""))
        results.append(Discovery(item.get("url", ""), title, title[:300], "", published))
    return results


def _tidy(title: str) -> str:
    import re

    return re.sub(r"\s+([.,;:!?])", r"\1", " ".join(title.split()))


def _bing_news(query: str, search: dict) -> list[Discovery]:
    response = _get(
        "https://www.bing.com/news/search",
        search,
        params={"q": query, "format": "rss", "qft": 'interval="7"'},
    )
    soup = BeautifulSoup(response.content, "lxml-xml")
    results = []
    for item in soup.find_all("item", limit=search["results_per_query"]):
        link = item.link.text if item.link else ""
        url = parse_qs(urlparse(link).query).get("url", [link])[0]
        description = BeautifulSoup(item.description.text, "html.parser").get_text(" ", strip=True) if item.description else ""
        published = item.pubDate.text if item.pubDate else ""
        results.append(Discovery(url, item.title.text if item.title else "", description[:300], "", published))
    return results


def _brave(query: str, search: dict) -> list[Discovery]:
    if not search["api_key"]:
        print("[warn] SEARCH_API_KEY mangler for Brave")
        return []
    data = _get(
        "https://api.search.brave.com/res/v1/web/search",
        search,
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": search["api_key"],
        },
        params={"q": query, "freshness": "pd", "count": search["results_per_query"]},
    ).json()
    return [
        Discovery(item.get("url", ""), item.get("title", ""), item.get("description", ""), "")
        for item in data.get("web", {}).get("results", [])
    ]


def _serper(query: str, search: dict) -> list[Discovery]:
    if not search["api_key"]:
        print("[warn] SEARCH_API_KEY mangler for Serper")
        return []
    response = requests.post(
        "https://google.serper.dev/search",
        headers={"X-API-KEY": search["api_key"], "Content-Type": "application/json", "User-Agent": search.get("user_agent", "Mozilla/5.0 (X11; Linux x86_64; rv:136.0) Gecko/20100101 Firefox/136.0")},
        json={"q": query, "tbs": "qdr:d", "num": search["results_per_query"]},
        timeout=search["timeout"],
    )
    response.raise_for_status()
    return [
        Discovery(item.get("link", ""), item.get("title", ""), item.get("snippet", ""), "")
        for item in response.json().get("organic", [])
    ]


def _google(query: str, search: dict) -> list[Discovery]:
    if not search["api_key"] or not search["cx"]:
        print("[warn] SEARCH_API_KEY / SEARCH_CX mangler for Google")
        return []
    data = _get(
        "https://www.googleapis.com/customsearch/v1",
        search,
        params={
            "q": query,
            "key": search["api_key"],
            "cx": search["cx"],
            "dateRestrict": "d1",
            "num": min(search["results_per_query"], 10),
        },
    ).json()
    return [
        Discovery(item.get("link", ""), item.get("title", ""), item.get("snippet", ""), "")
        for item in data.get("items", [])
    ]
