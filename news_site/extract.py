import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from .models import Discovery, RawItem

_DATE_KEYS = ("article:published_time", "datePublished", "datepublished", "pubdate")
_LICENSE_HINT = re.compile(r"cc0|cc by|creative commons|public domain|royalty.free", re.I)


def fetch_item(discovery: Discovery, cfg: dict) -> RawItem | None:
    timeout = cfg["search"]["timeout"]
    try:
        response = requests.get(
            discovery.url,
            headers={"User-Agent": cfg["site"]["user_agent"]},
            timeout=timeout,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        print(f"[warn] {discovery.url}: {exc}")
        return None

    soup = BeautifulSoup(response.text, "html.parser")
    title = _meta(soup, "og:title") or _text(soup.find("h1")) or (soup.title.string if soup.title else "")
    if not title:
        return None

    node = soup.find("article") or soup.find("main") or soup.body
    paragraphs = [
        p.get_text(" ", strip=True)
        for p in (node.find_all("p") if node else [])
        if len(p.get_text(" ", strip=True)) > 60
    ]
    text = " ".join(paragraphs)[: cfg["llm"]["max_chars"]]
    if len(text) < 200:
        return None

    image = _meta(soup, "og:image") or _meta(soup, "twitter:image")
    if not image and node:
        img = node.find("img", src=True)
        image = urljoin(discovery.url, img["src"]) if img else ""

    meta_blob = _metadata_blob(soup)
    return RawItem(
        source=urlparse(discovery.url).netloc.lower().removeprefix("www."),
        category=discovery.category,
        original_url=discovery.url,
        original_title=title.strip(),
        text=text,
        published=_published(soup, meta_blob),
        image_url=image,
        author=_author(soup, meta_blob),
        license=_license(soup, meta_blob),
        meta_blob=meta_blob,
    )


def _meta(soup: BeautifulSoup, key: str) -> str:
    tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
    return (tag.get("content") or "").strip() if tag else ""


def _text(tag) -> str:
    return tag.get_text(" ", strip=True) if tag else ""


def _published(soup: BeautifulSoup, meta_blob: str) -> str:
    for key in _DATE_KEYS:
        value = _meta(soup, key)
        if value:
            return value
    tag = soup.find("time", attrs={"datetime": True})
    if tag:
        return tag["datetime"]
    match = re.search(r'"datePublished"\s*:\s*"([^"]+)"', meta_blob, re.I)
    return match.group(1) if match else ""


def _author(soup: BeautifulSoup, meta_blob: str) -> str:
    for key in ("author", "article:author", "byl", "creator"):
        value = _meta(soup, key)
        if value:
            return value[:120]
    tag = soup.find(attrs={"itemprop": "author"})
    if tag:
        name = tag.find(attrs={"itemprop": "name"})
        return _text(name or tag)[:120]
    match = re.search(r'"author"\s*:\s*\{[^}]*"name"\s*:\s*"([^"]+)"', meta_blob, re.I)
    return match.group(1)[:120] if match else ""


def _license(soup: BeautifulSoup, meta_blob: str) -> str:
    link = soup.find("link", rel=lambda value: value and "license" in value)
    if link and link.get("href"):
        return link["href"][:160]
    value = _meta(soup, "license") or _meta(soup, "image:license")
    if value:
        return value[:160]
    match = _LICENSE_HINT.search(meta_blob)
    if match:
        start = max(0, match.start() - 30)
        return " ".join(meta_blob[start : match.end() + 40].split())[:160]
    return ""


def _metadata_blob(soup: BeautifulSoup) -> str:
    parts: list[str] = []
    for meta in soup.find_all("meta"):
        content = meta.get("content")
        if content:
            parts.append(f"{meta.get('property') or meta.get('name') or ''} {content}")
    for link in soup.find_all("link", href=True):
        if "license" in str(link.get("rel", "")):
            parts.append(link["href"])
    for script in soup.find_all("script", type="application/ld+json"):
        parts.append(script.get_text(" ", strip=True)[:3000])
    for figure in soup.find_all("figcaption"):
        parts.append(_text(figure)[:300])
    return " ".join(parts)[:6000].lower()


def within_lookback(published: str, hours: int) -> bool:
    if not published:
        return True
    try:
        value = datetime.fromisoformat(published.replace("Z", "+00:00"))
    except ValueError:
        try:
            from email.utils import parsedate_to_datetime

            value = parsedate_to_datetime(published)
        except (TypeError, ValueError):
            return True
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - value).total_seconds() <= hours * 3600
