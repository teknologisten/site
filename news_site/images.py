import hashlib
import re
import time
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, urlparse

import requests
from PIL import Image, ImageOps

MAX_BYTES = 5 * 1024 * 1024
ALLOWED = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
_last_ai_call = 0.0
_used_images: set[str] = set()
_image_cfg: dict | None = None
_image_user_agent: str | None = None
_last_api_call = 0.0
_used_credits: dict[str, int] = {}

OFFTOPIC = re.compile(
    r"\b(newspaper|magazine|printed|print|document|paper|page|sign|poster|banner|"
    r"protest|demonstration|portrait|selfie|wedding|food|recipe|craft|diy|cooking|"
    r"trivet|skyline|aerial|soldier|military|ceremony|parade|pelosi|congress|senate|"
    r"president|trump|biden|election|political|nuclear|bomb|weapon|war|army|navy)\b",
    re.I,
)

CATEGORY_QUERIES = {
    "kunstig intelligens": "computer processor",
    "maskinvare": "circuit board",
    "spill": "video game console",
    "teknologiaksjer": "stock exchange",
    "sikkerhet": "server rack",
    "teknologi": "laptop computer",
    "norge": "computer",
}

AI_STOPWORDS = {"news", "technology", "concept", "editorial", "photograph", "image", "illustration", "no", "text", "new", "latest"}
AI_SCENES = {
    "teknologiaksjer": "rising line graph",
    "spill": "game controller on desk",
    "kunstig intelligens": "computer chip on table",
    "maskinvare": "circuit board on table",
    "sikkerhet": "server room corridor",
    "teknologi": "laptop on desk",
}

HINTS = {
    "nvidia": "nvidia gpu", "gpu": "gpu graphics card", "grafikkort": "graphics card",
    "halvleder": "semiconductor chip", "brikke": "computer chip", "chip": "computer chip",
    "intel": "intel processor", "amd": "amd processor", "qualcomm": "qualcomm chip",
    "aksje": "stock market chart", "kursm": "stock market chart", "broadcom": "broadcom semiconductor",
    "advantest": "semiconductor equipment", "applied materials": "semiconductor equipment",
    "spill": "video game console", "ps5": "playstation console", "xbox": "xbox console",
    "switch": "nintendo switch console", "gta": "video game", "jailbreak": "game console",
    "ki": "artificial intelligence", "ai": "artificial intelligence", "openai": "openai",
    "cambridge": "artificial intelligence research", "cyber": "cybersecurity",
    "angrep": "cyber attack", "sikkerhet": "cybersecurity", "makita": "power tool",
    "laptop": "laptop computer", "adapter": "computer adapter", "robot": "robot",
    "eksportkontroll": "semiconductor export", "toll": "trade tariffs technology",
}

# Brand and franchise names, searched before anything generic. Longest phrases first.
BRANDS = {
    "grand theft auto": "grand theft auto",
    "call of duty": "call of duty",
    "steam deck": "steam deck",
    "applied materials": "applied materials",
    "cyberpunk": "cyberpunk 2077",
    "minecraft": "minecraft",
    "fortnite": "fortnite",
    "playstation": "playstation",
    "nintendo": "nintendo",
    "docusign": "docusign",
    "uipath": "uipath",
    "advantest": "advantest",
    "broadcom": "broadcom",
    "qualcomm": "qualcomm",
    "geforce": "nvidia geforce",
    "radeon": "amd radeon",
    "nvidia": "nvidia",
    "openai": "openai",
    "tesla": "tesla",
    "samsung": "samsung",
    "microsoft": "microsoft",
    "makita": "makita",
    "tsmc": "tsmc",
    "asml": "asml",
    "intel": "intel",
    "amd": "amd",
    "gta": "grand theft auto",
    "ps5": "playstation 5",
    "ps4": "playstation 4",
    "xbox": "xbox",
    "switch": "nintendo switch",
    "rtx": "nvidia rtx",
}

PALETTES = {
    "maskinvare": ("#0f172a", "#1e3a5f", "#38bdf8"),
    "kunstig intelligens": ("#1e1b4b", "#312e81", "#a78bfa"),
    "spill": ("#1c1917", "#431407", "#fb923c"),
    "teknologiaksjer": ("#052e16", "#14532d", "#4ade80"),
    "sikkerhet": ("#082f49", "#0c4a6e", "#67e8f9"),
    "teknologi": ("#0f172a", "#334155", "#7dd3fc"),
    "norge": ("#0f172a", "#164e63", "#22d3ee"),
}


def seed_used(urls: set[str], credits: dict[str, int] | None = None) -> None:
    _used_images.update(urls)
    if credits:
        _used_credits.update(credits)


def compress_image(path: Path, quality: int, max_width: int, min_bytes: int) -> int:
    """Re-encode an old JPEG in place. Returns bytes saved."""
    try:
        before = path.stat().st_size
    except OSError:
        return 0
    if before < min_bytes:
        return 0
    temporary = path.with_suffix(".tmp.jpg")
    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            if image.width > max_width:
                height = max(1, round(image.height * max_width / image.width))
                image = image.resize((max_width, height), Image.Resampling.LANCZOS)
            image.save(temporary, format="JPEG", quality=quality, optimize=True, progressive=True)
    except (OSError, ValueError):
        temporary.unlink(missing_ok=True)
        return 0
    after = temporary.stat().st_size
    if after >= before:
        temporary.unlink(missing_ok=True)
        return 0
    temporary.replace(path)
    return before - after


def prepare(raw, slug: str, output: Path, decision: dict, cfg: dict, title: str = "", category: str = "", tags: list | None = None, image_query: str = "") -> dict:
    """Verified source image, then real stock photo, then simple AI art, then a local card."""
    global _image_cfg, _image_user_agent
    _image_cfg = cfg["images"]
    _image_user_agent = cfg["images"]["user_agent"]
    image_dir = output / "images"
    image_dir.mkdir(parents=True, exist_ok=True)
    user_agent = cfg["site"]["user_agent"]
    api_user_agent = cfg["images"]["api_user_agent"]
    timeout = cfg["images"]["timeout"]
    query = _build_query(image_query, title, category, tags or [])

    if _verified(raw, decision):
        downloaded = _download(raw, slug, image_dir, user_agent)
        if downloaded:
            return downloaded

    if cfg["images"]["stock_enabled"]:
        brand = _brand_query(title or raw.original_title, tags or [], image_query)
        category_query = CATEGORY_QUERIES.get(category.lower(), "technology computer")
        category_short = _short_query(category_query, 3)
        article_short = _short_query(query, 3)
        category_min = 2 if len(_terms(category_short)) >= 2 else 1
        searches = []
        if brand:
            searches.append((brand, 2 if len(_terms(brand)) >= 2 else 1))
        searches += [
            (article_short, 2),
            (category_short, category_min),
            ("technology computer", 1),
        ]
        seen = set()
        for search_query, min_score in searches:
            if not search_query or (search_query, min_score) in seen:
                continue
            seen.add((search_query, min_score))
            for finder in (_openverse_image, _wikimedia_image, _pixabay_image, _unsplash_image):
                found = finder(
                    search_query, slug, image_dir, api_user_agent, timeout, cfg,
                    min_score=min_score,
                )
                if found:
                    return found

    if cfg["images"]["ai_enabled"]:
        generated = _ai_image(slug, category, image_dir, user_agent, timeout)
        if generated:
            return generated

    return _card(raw, slug, image_dir, title or raw.original_title, category, tags or [])


def _build_query(image_query: str, title: str, category: str, tags: list) -> str:
    if image_query:
        return " ".join(image_query.split())[:120]
    words = (title + " " + " ".join(tags)).lower()
    hints = list(dict.fromkeys(value for key, value in HINTS.items() if key in words))
    base = CATEGORY_QUERIES.get(category.lower(), "technology computer")
    return " ".join(dict.fromkeys((base + " " + " ".join(hints[:2])).split()))


def _brand_query(title: str, tags: list, image_query: str) -> str:
    words = " ".join((title, " ".join(tags), image_query)).lower()
    for key, phrase in BRANDS.items():
        if re.search(r"\b" + re.escape(key) + r"\b", words):
            return phrase
    return ""


def _short_query(query: str, limit: int) -> str:
    words = [
        word for word in re.split(r"[^a-z0-9]+", query.lower())
        if len(word) > 2 and word not in AI_STOPWORDS
    ]
    return " ".join(list(dict.fromkeys(words))[:limit])


def _terms(query: str) -> list[str]:
    return [word.lower() for word in query.split() if len(word) > 2 or word.isdigit()][:8]


def _score_text(text: str, terms: list[str]) -> int:
    return sum(1 for term in terms if re.search(r"\b" + re.escape(term) + r"\b", text))


def _license_label(name: str) -> str:
    name = " ".join(str(name).split())
    if re.match(r"^(by|by-sa|by-nc|by-nd|by-nc-sa)\b", name, re.I):
        return f"CC {name}"
    return name


def _pick(candidates: list[tuple[int, str, str, str, str, str]], slug: str, image_dir: Path, user_agent: str, timeout: int, terms: list[str], allow_any: bool = False, min_score: int = 1) -> dict | None:
    """Candidates: (score, url, credit, license, landing_url, filename_base)."""
    worthy = [item for item in candidates if item[0] >= min_score]
    worthy.sort(key=lambda item: (item[0], bool(item[2])), reverse=True)
    if not worthy and allow_any:
        worthy = sorted(candidates, key=lambda item: item[0], reverse=True)
    for limit in (2, 10 ** 9):
        for score, url, credit, license_name, landing, name_base in worthy:
            if not url or url in _used_images or (landing and landing in _used_images):
                continue
            if credit and _used_credits.get(credit, 0) >= limit:
                continue
            name = _save_remote(url, f"{slug}-{name_base}", image_dir, user_agent, timeout)
            if not name:
                continue
            _used_images.add(url)
            if landing:
                _used_images.add(landing)
            if credit:
                _used_credits[credit] = _used_credits.get(credit, 0) + 1
            return {
                "path": f"images/{name}",
                "credit": credit or "Opphavsmann ikke oppgitt",
                "license": _license_label(license_name),
                "mode": "stock",
                "source_url": landing,
            }
    return None


def _throttle_api() -> None:
    global _last_api_call
    wait = 1.0 - (time.monotonic() - _last_api_call)
    if wait > 0:
        time.sleep(wait)
    _last_api_call = time.monotonic()


REUSABLE_LICENSE = re.compile(
    r"(creativecommons\.org|creative commons|\bcc0\b|\bcc[- ]by\b|\bby-sa\b|\bby-nc\b|\bby-nd\b|\bpublic domain\b|\bpdm\b)",
    re.I,
)


def _verified(raw, decision) -> bool:
    if not isinstance(decision, dict) or not decision.get("use_image"):
        return False
    if not raw.image_url or not raw.author or not raw.license:
        return False
    if not REUSABLE_LICENSE.search(raw.license):
        return False
    return raw.image_url.startswith(("http://", "https://"))


def _openverse_image(query, slug, image_dir, user_agent, timeout, cfg, allow_any: bool = False, min_score: int = 1) -> dict | None:
    _throttle_api()
    terms = _terms(query)
    try:
        response = requests.get(
            "https://api.openverse.org/v1/images/",
            params={"q": query, "license": cfg["images"]["stock_licenses"], "page_size": 20},
            headers={"User-Agent": user_agent}, timeout=timeout,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        print(f"[warn] Openverse: {exc}")
        return None
    candidates = []
    for item in response.json().get("results", []):
        tags = item.get("tags") or []
        tag_text = " ".join(tag.get("name", "") if isinstance(tag, dict) else str(tag) for tag in tags)
        text = (item.get("title", "") + " " + tag_text).lower()
        if OFFTOPIC.search(text) or OFFTOPIC.search(str(item.get("creator", ""))):
            continue
        score = _score_text(text, terms)
        license_name = " ".join(
            part for part in (item.get("license", ""), item.get("license_version", "")) if part
        ).upper()
        candidates.append((score, item.get("url", ""), item.get("creator", ""), license_name, item.get("foreign_landing_url", ""), "stock"))
    return _pick(candidates, slug, image_dir, user_agent, timeout, terms, allow_any, min_score)


def _wikimedia_image(query, slug, image_dir, user_agent, timeout, cfg, allow_any: bool = False, min_score: int = 1) -> dict | None:
    terms = _terms(query)
    response = None
    for attempt in range(2):
        _throttle_api()
        try:
            response = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query", "generator": "search", "gsrsearch": f"filetype:bitmap {query}",
                    "gsrnamespace": 6, "gsrlimit": 10, "prop": "imageinfo",
                    "iiprop": "url|extmetadata", "iiurlwidth": 1200, "format": "json",
                },
                headers={"User-Agent": user_agent}, timeout=timeout,
            )
            response.raise_for_status()
            break
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            if attempt == 0 and status == 429:
                print("[warn] Wikimedia 429, venter 5s")
                time.sleep(5)
                continue
            print(f"[warn] Wikimedia: {exc}")
            return None
        except requests.RequestException as exc:
            print(f"[warn] Wikimedia: {exc}")
            return None
    candidates = []
    for page in response.json().get("query", {}).get("pages", {}).values():
        info = (page.get("imageinfo") or [{}])[0]
        metadata = info.get("extmetadata", {})
        license_name = metadata.get("LicenseShortName", {}).get("value", "").strip()
        if re.match(r"^(by|by-sa|by-nc|by-nd|by-nc-sa)\b", license_name, re.I):
            license_name = f"CC {license_name}"
        if not re.search(r"cc|public domain|pd", license_name, re.I):
            continue
        text = page.get("title", "").lower()
        artist = re.sub(r"<[^>]+>", "", metadata.get("Artist", {}).get("value", ""))[:120]
        if OFFTOPIC.search(text) or OFFTOPIC.search(artist):
            continue
        score = _score_text(text, terms)
        candidates.append((score, info.get("thumburl") or info.get("url", ""), artist, license_name, info.get("descriptionurl", ""), "wiki"))
    return _pick(candidates, slug, image_dir, user_agent, timeout, terms, allow_any, min_score)


def _pixabay_image(query, slug, image_dir, user_agent, timeout, cfg, allow_any: bool = False, min_score: int = 1) -> dict | None:
    _throttle_api()
    key = cfg["images"]["pixabay_key"]
    if not key:
        return None
    terms = _terms(query)
    try:
        response = requests.get(
            "https://pixabay.com/api/",
            params={"key": key, "q": query, "image_type": "photo", "per_page": 15},
            headers={"User-Agent": user_agent}, timeout=timeout,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        print(f"[warn] Pixabay: {exc}")
        return None
    candidates = []
    for item in response.json().get("hits", []):
        text = item.get("tags", "").lower()
        if OFFTOPIC.search(text):
            continue
        score = _score_text(text, terms)
        candidates.append((score, item.get("largeImageURL", ""), item.get("user", ""), "Pixabay License", item.get("pageURL", ""), "pixabay"))
    return _pick(candidates, slug, image_dir, user_agent, timeout, terms, allow_any, min_score)


def _unsplash_image(query, slug, image_dir, user_agent, timeout, cfg, allow_any: bool = False, min_score: int = 1) -> dict | None:
    _throttle_api()
    key = cfg["images"]["unsplash_key"]
    if not key:
        return None
    terms = _terms(query)
    try:
        response = requests.get(
            "https://api.unsplash.com/search/photos",
            params={"query": query, "per_page": 15},
            headers={"Authorization": f"Client-ID {key}", "User-Agent": user_agent}, timeout=timeout,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        print(f"[warn] Unsplash: {exc}")
        return None
    candidates = []
    for item in response.json().get("results", []):
        tags = item.get("tags") or []
        tag_text = " ".join(tag.get("title", "") if isinstance(tag, dict) else str(tag) for tag in tags)
        text = ((item.get("alt_description") or "") + " " + tag_text).lower()
        if OFFTOPIC.search(text):
            continue
        score = _score_text(text, terms)
        user = item.get("user") or {}
        candidates.append((score, item.get("urls", {}).get("regular", ""), user.get("name", ""), "Unsplash License", item.get("links", {}).get("html", ""), "unsplash"))
    return _pick(candidates, slug, image_dir, user_agent, timeout, terms, allow_any, min_score)


def _ai_image(slug, category, image_dir, user_agent, timeout) -> dict | None:
    global _last_ai_call
    wait = 2.0 - (time.monotonic() - _last_ai_call)
    if wait > 0:
        time.sleep(wait)
    seed = int(hashlib.sha1(slug.encode()).hexdigest()[:6], 16)
    settings = _image_cfg or {}
    width = settings.get("max_width", 1200)
    height = settings.get("max_height", 630)
    prompt = AI_SCENES.get(category.lower(), "computer chip on table")
    url = (
        "https://image.pollinations.ai/prompt/"
        f"{quote(prompt)}?width={width}&height={height}&nologo=true&seed={seed}"
    )
    _last_ai_call = time.monotonic()
    name = _save_remote(url, f"{slug}-ai", image_dir, user_agent, timeout, retries=2)
    if not name:
        return None
    path = image_dir / name
    with Image.open(path) as generated:
        width, height = generated.size
        cropped = generated.crop((0, 0, width, int(height * 0.93))).resize(
            (width, height), Image.Resampling.LANCZOS
        )
        cropped.save(path, format="JPEG", quality=(_image_cfg or {}).get("quality", 88), optimize=True)
    return {
        "path": f"images/{name}", "credit": "AI-generert, Teknologisten",
        "license": "AI-generert", "mode": "ai", "source_url": "",
    }


def _save_remote(url, name_base, image_dir, user_agent, timeout, retries: int = 0) -> str | None:
    for attempt in range(retries + 1):
        try:
            response = requests.get(
                url, headers={"User-Agent": _image_user_agent or user_agent},
                timeout=timeout, stream=True,
            )
            response.raise_for_status()
            break
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            if attempt < retries and status in {402, 429, 500, 502, 503, 504}:
                delay = 10 * (attempt + 1)
                print(f"[warn] bilde {status}, venter {delay}s")
                time.sleep(delay)
                continue
            print(f"[warn] bilde nedlasting: {exc}")
            return None
        except requests.RequestException as exc:
            if attempt < retries:
                time.sleep(5)
                continue
            print(f"[warn] bilde nedlasting: {exc}")
            return None
    content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if content_type not in ALLOWED:
        return None
    try:
        chunks, size = [], 0
        for chunk in response.iter_content(64 * 1024):
            size += len(chunk)
            if size > MAX_BYTES:
                return None
            chunks.append(chunk)
        image = ImageOps.exif_transpose(Image.open(BytesIO(b"".join(chunks)))).convert("RGB")
    except (requests.RequestException, OSError) as exc:
        print(f"[warn] bilde nedlasting: {exc}")
        return None

    settings = _image_cfg or {}
    width = settings.get("max_width", 1200)
    height = settings.get("max_height", 630)
    quality = settings.get("quality", 88)
    minimum_width = settings.get("min_source_width", 900)
    minimum_height = settings.get("min_source_height", 500)
    if image.width < minimum_width or image.height < minimum_height:
        return None
    ratio = image.width / image.height
    if ratio < 1.2 or ratio > 2.6:
        return None
    image = ImageOps.fit(image, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    output = BytesIO()
    image.save(output, format="JPEG", quality=quality, optimize=True)
    name = f"{name_base}.jpg"
    (image_dir / name).write_bytes(output.getvalue())
    return name


def _download(raw, slug: str, image_dir: Path, user_agent: str) -> dict | None:
    source_host = urlparse(raw.original_url).netloc.lower().removeprefix("www.")
    image_host = urlparse(raw.image_url).netloc.lower().removeprefix("www.")
    if source_host not in image_host and image_host not in source_host:
        return None
    name = _save_remote(
        raw.image_url,
        f"{slug}-{hashlib.sha1(raw.image_url.encode()).hexdigest()[:8]}",
        image_dir, user_agent, 25,
    )
    if not name:
        return None
    return {
        "path": f"images/{name}", "credit": raw.author, "license": raw.license,
        "mode": "download", "source_url": raw.original_url,
    }


def _card(raw, slug: str, image_dir: Path, title: str, category: str, tags: list) -> dict:
    dark, light, accent = PALETTES.get(category.lower(), PALETTES["teknologi"])
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="{dark}"/><stop offset="1" stop-color="{light}"/></linearGradient></defs>
<rect width="1200" height="630" fill="url(#g)"/>
<rect x="0" y="0" width="12" height="630" fill="{accent}"/>
{_motif(category.lower(), accent)}
</svg>"""
    path = image_dir / f"{slug}.svg"
    path.write_text(svg, encoding="utf-8")
    return {"path": f"images/{slug}.svg", "credit": "Teknologisten", "license": "egen illustrasjon", "mode": "card", "source_url": ""}


def _motif(category: str, accent: str) -> str:
    if category in {"maskinvare", "kunstig intelligens", "teknologi", "norge"}:
        pins = "".join(
            f'<rect x="{860 + i * 30}" y="150" width="12" height="34" fill="{accent}" opacity="0.7"/>'
            f'<rect x="{860 + i * 30}" y="386" width="12" height="34" fill="{accent}" opacity="0.7"/>'
            for i in range(8)
        )
        cells = "".join(
            f'<rect x="{880 + col * 42}" y="{210 + row * 42}" width="30" height="30" rx="4" '
            f'fill="{accent}" opacity="{0.25 + ((row + col) % 3) * 0.2}"/>'
            for row in range(4) for col in range(5)
        )
        return pins + f'<rect x="858" y="184" width="254" height="210" rx="18" fill="none" stroke="{accent}" stroke-width="3"/>' + cells
    if category == "spill":
        return (
            f'<rect x="850" y="205" width="270" height="150" rx="70" fill="none" stroke="{accent}" stroke-width="4"/>'
            f'<line x1="900" y1="255" x2="930" y2="255" stroke="{accent}" stroke-width="5"/>'
            f'<line x1="915" y1="240" x2="915" y2="270" stroke="{accent}" stroke-width="5"/>'
            f'<circle cx="1030" cy="245" r="11" fill="{accent}"/>'
            f'<circle cx="1065" cy="280" r="11" fill="{accent}"/>'
        )
    if category == "teknologiaksjer":
        return (
            f'<polyline points="855,380 915,330 975,350 1035,250 1110,190" fill="none" stroke="{accent}" stroke-width="6" stroke-linecap="round"/>'
            f'<line x1="855" y1="410" x2="1110" y2="410" stroke="{accent}" stroke-opacity="0.4" stroke-width="2"/>'
        )
    if category == "sikkerhet":
        return f'<path d="M990 180 L1110 215 V305 Q1110 380 990 410 Q870 380 870 305 V215 Z" fill="none" stroke="{accent}" stroke-width="4"/><circle cx="990" cy="290" r="34" fill="{accent}" opacity="0.5"/>'
    return f'<circle cx="990" cy="290" r="90" fill="none" stroke="{accent}" stroke-width="3"/><circle cx="990" cy="290" r="42" fill="{accent}" opacity="0.45"/>'
