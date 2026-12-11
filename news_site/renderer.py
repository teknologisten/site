import html
import json
import os
import re
import shutil
import unicodedata
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from .ads import configure, script, slot
from .analytics import top
from .config import ROOT


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = "".join(c.lower() if c.isalnum() else "-" for c in text).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug[:90] or "artikkel"


def _timestamp(value: str) -> str:
    if not value:
        return ""
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            moment = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return value[:16]
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")


def _clean(text: str) -> str:
    return str(text).replace(" — ", ", ").replace("—", ",").replace(" – ", ", ").replace("–", ",")


def _linkify(text: str) -> Markup:
    value = html.escape(str(text))
    anchors: list[str] = []

    def store(anchor: str) -> str:
        anchors.append(anchor)
        return f"\x00{len(anchors) - 1}\x00"

    def link(url: str, label: str) -> str:
        return store(f'<a href="{url}" rel="nofollow noopener">{label}</a>')

    value = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        lambda match: link(match.group(2), match.group(1)),
        value,
    )
    value = re.sub(
        r"Kilde:\s*([^\n]+?)\s+(https?://\S+)",
        lambda match: "Kilde: " + link(match.group(2), match.group(1)),
        value,
    )
    value = re.sub(
        r"(https?://[^\s<\x00]+)",
        lambda match: link(match.group(1), match.group(1)),
        value,
    )
    for index, anchor in enumerate(anchors):
        value = value.replace(f"\x00{index}\x00", anchor)
    return Markup(value)


def _published_dt(article) -> datetime:
    value = article.raw.published or article.discovered_at
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        try:
            moment = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return datetime.min.replace(tzinfo=timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


_IMPORTANCE_WORDS = (
    "kutter kursmålet", "stuper", "faller", "skandale", "saksøker", "svikt",
    "sanksjon", "gta 6", "ps5", "xbox", "nvidia", "openai", "bøte", "brudd",
    "lanserer", "record", "rekord", "oppkjøp", "fusjon",
)


def _score_importance(article) -> int:
    text = (article.title + " " + article.ingress + " " + " ".join(article.tags)).lower()
    return (article.importance or 0) + 4 * sum(1 for word in _IMPORTANCE_WORDS if word in text)


def _sync_images(source: Path, target: Path) -> None:
    if not source.is_dir():
        return
    target.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        if not item.is_file():
            continue
        destination = target / item.name
        if destination.exists():
            try:
                if destination.stat().st_mtime >= item.stat().st_mtime:
                    continue
            except OSError:
                pass
            try:
                destination.unlink()
            except OSError:
                pass
        try:
            os.link(item, destination)
        except OSError:
            shutil.copy2(item, destination)


def render(cfg: dict, articles: list, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(output / "static", ignore_errors=True)
    shutil.copytree(ROOT / "static", output / "static", dirs_exist_ok=True)
    data_dir = cfg.get("paths", {}).get("data", ROOT / "data")
    _sync_images(data_dir / "images", output / "images")
    shutil.rmtree(output / "artikkel", ignore_errors=True)
    shutil.rmtree(output / "kategori", ignore_errors=True)
    shutil.rmtree(output / "side", ignore_errors=True)
    ads = configure(cfg)
    env = Environment(
        loader=FileSystemLoader(ROOT / "templates"),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.globals.update(
        site=cfg["site"],
        ad_slot=lambda name: slot(name, ads),
        ads_script=script(ads),
    )
    env.filters["timestamp"] = _timestamp
    env.filters["linkify"] = _linkify
    env.filters["slug"] = slugify
    env.globals["page_link"] = lambda number: "index.html" if number == 1 else f"side/{number}/index.html"
    env.globals["year"] = datetime.now().year

    def write(path: Path, template: str, **context) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(env.get_template(template).render(**context), encoding="utf-8")

    base_url = cfg["site"]["base_url"].rstrip("/")
    cfg["site"]["description"] = _clean(cfg["site"]["description"])
    for article in articles:
        article.title = _clean(article.title)
        article.ingress = _clean(article.ingress)
        article.paragraphs = [_clean(p) for p in article.paragraphs]
        article.tags = [_clean(t) for t in article.tags]
        article.raw.category = _clean(article.raw.category).capitalize()
        article.image["credit"] = _clean(article.image.get("credit", ""))
        article.image["license"] = _clean(article.image.get("license", ""))
        if not article.raw.published:
            article.raw.published = article.discovered_at
    articles.sort(key=_published_dt, reverse=True)
    categories = sorted({a.raw.category for a in articles})
    env.globals["site_categories"] = categories
    env.globals["site_latest"] = articles[:6]
    env.globals["goatcounter"] = cfg.get("analytics", {}).get("goatcounter_site", "")
    env.globals["most_read"] = top(cfg, {a.slug: a.title for a in articles})
    env.globals["site_category_counts"] = {
        category: sum(1 for article in articles if article.raw.category == category)
        for category in categories
    }
    for article in articles:
        related = [
            a for a in articles if a.raw.category == article.raw.category and a.slug != article.slug
        ][:4]
        write(
            output / "artikkel" / article.slug / "index.html",
            "article.html",
            article=article,
            related=related,
            prefix="../../",
        )

    for category in categories:
        items = [a for a in articles if a.raw.category == category]
        write(
            output / "kategori" / slugify(category) / "index.html",
            "category.html",
            category=category,
            articles=items,
            prefix="../../",
        )

    write(output / "kategori" / "index.html", "categories.html", prefix="../")

    page_size = max(1, cfg["pagination"]["page_size"])
    hero = max(articles, key=_score_importance) if articles else None
    rest = [article for article in articles if not hero or article.slug != hero.slug]
    pages = [rest[i : i + page_size] for i in range(0, len(rest), page_size)] or [[]]
    total_pages = len(pages)

    write(
        output / "index.html",
        "index.html",
        hero=hero,
        articles=pages[0],
        page=1,
        total_pages=total_pages,
        prefix="",
    )
    for number, items in enumerate(pages[1:], start=2):
        write(
            output / "side" / str(number) / "index.html",
            "page.html",
            hero=None,
            articles=items,
            page=number,
            total_pages=total_pages,
            prefix="../../",
        )
    write(output / "om-oss.html", "about.html", prefix="")
    write(output / "personvern.html", "privacy.html", prefix="", show_ads=False)
    _write_feeds(cfg, articles, output, base_url, ads.get("client_id", ""))
    _write_hosting_files(cfg, output, base_url)


def _write_hosting_files(cfg: dict, output: Path, base_url: str) -> None:
    from urllib.parse import urlparse

    manifest = {
        "name": cfg["site"]["name"],
        "short_name": cfg["site"]["name"],
        "start_url": base_url + "/",
        "display": "standalone",
        "background_color": "#080a10",
        "theme_color": "#0b1220",
        "description": cfg["site"]["description"],
        "icons": [
            {"src": base_url + "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": base_url + "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
        ],
    }
    (output / "manifest.webmanifest").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    host = urlparse(base_url).netloc
    (output / "CNAME").write_text(host + "\n", encoding="utf-8")
    (output / "humans.txt").write_text(
        f"{cfg['site']['name']}\nContact: webmaster@{host}\n", encoding="utf-8"
    )

    expires = (datetime.now(timezone.utc) + timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ")
    security_dir = output / ".well-known"
    security_dir.mkdir(parents=True, exist_ok=True)
    (security_dir / "security.txt").write_text(
        f"Contact: mailto:webmaster@{host}\n"
        f"Expires: {expires}\n"
        f"Preferred-Languages: nb, en\n"
        f"Canonical: {base_url}/.well-known/security.txt\n",
        encoding="utf-8",
    )

    (output / "browserconfig.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<browserconfig><msapplication><tile>'
        f'<square150x150logo src="{base_url}/static/icons/icon-192.png"/>'
        f'<TileColor>#0b1220</TileColor>'
        '</tile></msapplication></browserconfig>\n',
        encoding="utf-8",
    )


def _write_feeds(cfg: dict, articles: list, output: Path, base_url: str, client: str) -> None:
    now = datetime.utcnow().strftime("%a, %d %b %Y %H:%M:%S GMT")
    items = []
    for a in articles[:30]:
        url = f"{base_url}/artikkel/{a.slug}/"
        items.append(
            f"""    <item>
      <title>{_esc(a.title)}</title>
      <link>{url}</link>
      <guid>{url}</guid>
      <description>{_esc(a.ingress)}</description>
    </item>"""
        )
    (output / "rss.xml").write_text(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>{_esc(cfg['site']['name'])}</title>
  <link>{base_url}</link>
  <description>{_esc(cfg['site']['description'])}</description>
  <language>nb</language>
  <lastBuildDate>{now}</lastBuildDate>
{chr(10).join(items)}
</channel></rss>""",
        encoding="utf-8",
    )

    urls = [base_url, f"{base_url}/om-oss.html", f"{base_url}/personvern.html"]
    urls += [f"{base_url}/artikkel/{a.slug}/" for a in articles]
    urls += [f"{base_url}/kategori/{slugify(c)}/" for c in {a.raw.category for a in articles}]
    _write_sitemap(urls, output, base_url)
    (output / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {base_url}/sitemap.xml\n", encoding="utf-8"
    )

    # ads.txt uses the publisher ID (pub-…), not the ad-client ID (ca-pub-…).
    publisher = client.removeprefix("ca-")
    (output / "ads.txt").write_text(
        f"google.com, {publisher}, DIRECT, f08c47fec0942fa0\n" if publisher else "",
        encoding="utf-8",
    )


def _write_sitemap(urls: list[str], output: Path, base_url: str) -> None:
    for old in output.glob("sitemap-*.xml"):
        old.unlink()
    limit = 45000
    if len(urls) <= limit:
        _write_urlset(output / "sitemap.xml", urls)
        return
    entries = []
    for number, start in enumerate(range(0, len(urls), limit), start=1):
        name = f"sitemap-{number}.xml"
        _write_urlset(output / name, urls[start : start + limit])
        entries.append(f"  <sitemap><loc>{base_url}/{name}</loc></sitemap>\n")
    index = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(entries)
        + "</sitemapindex>\n"
    )
    (output / "sitemap.xml").write_text(index, encoding="utf-8")


def _write_urlset(path: Path, urls: list[str]) -> None:
    body = "".join(f"  <url><loc>{_esc(url)}</loc></url>\n" for url in urls)
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + body
        + "</urlset>\n",
        encoding="utf-8",
    )


def _esc(text: str) -> str:
    from markupsafe import escape

    return str(escape(text))
