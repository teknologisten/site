import argparse
import hashlib
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import db, images, state
from .config import load_config
from .extract import fetch_item, within_lookback
from .models import Article, article_from_dict, article_to_dict
from .renderer import _clean, render, slugify
from .search import discover
from .translator import REVIEW_PROMPT, QuotaExceeded, Translator


def _key(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()


def _is_tech(item, search: dict) -> bool:
    title = item.original_title.lower()
    text = (title + " " + item.text.lower())[:4000]
    hits = sum(1 for keyword in search["topic_keywords"] if keyword in text)
    if hits < search["min_topic_hits"]:
        return False
    # Guard against ambiguous matches like "Virginia Tech" football.
    sports = (
        "football", "fotball", "nfl ", "premier league", "nba ", "touchdown", "quarterback",
        "match", "kampen", "scoret", "score ", "spiss", "hockey", "basket", "uva ", "va tech",
    )
    if any(word in title for word in sports):
        return False
    return True


def _render(conn, cfg: dict, output_dir: Path) -> int:
    articles = [article_from_dict(item) for item in db.all_articles(conn)]
    render(cfg, articles, output_dir)
    return len(articles)


def run(cfg: dict, force: bool = False) -> datetime | None:
    data_dir = cfg["paths"]["data"]
    output_dir = cfg["paths"]["output"]
    db_path = data_dir / "news.db"
    state_path = data_dir / "schedule.json"
    images_dir = data_dir / "images"

    conn = db.connect(db_path)
    db.init(conn)
    db.migrate_legacy(conn, data_dir, output_dir / "images")

    now = datetime.now(timezone.utc)
    next_run = state.next_run(state_path)
    if not force and next_run and next_run > now:
        print(f"[info] neste kjøring er {next_run:%Y-%m-%d %H:%M} UTC, hopper over")
        _render(conn, cfg, output_dir)
        conn.close()
        return next_run

    day = now.strftime("%Y-%m-%d")
    target = state.daily_target(
        state_path, day, cfg["schedule"]["daily_min"], cfg["schedule"]["daily_max"]
    )
    used = db.articles_on(conn, day)
    remaining = max(0, target - used)
    print(f"[info] dagskvote {used}/{target}")

    if remaining == 0:
        following = state.schedule_next(
            state_path, now, cfg["schedule"]["min_hours"], cfg["schedule"]["max_hours"]
        )
        state.set_result(state_path, 0, 0)
        print(f"[info] dagskvoten er brukt opp, neste kjøring {following:%Y-%m-%d %H:%M} UTC")
        _render(conn, cfg, output_dir)
        conn.close()
        return following

    per_run = random.randint(
        cfg["schedule"]["articles_min"], cfg["schedule"]["articles_max"]
    )
    per_run = max(1, min(per_run, remaining))
    print(f"[info] denne kjøringen tar opptil {per_run} artikler")

    discoveries = discover(cfg)

    with ThreadPoolExecutor(max_workers=cfg["limits"]["max_workers"]) as pool:
        fetched = list(pool.map(lambda item: fetch_item(item, cfg), discoveries))
    raw_items = [item for item in fetched if item]

    fresh = [
        item
        for item in raw_items
        if not db.seen_has(conn, _key(item.original_url))
        and within_lookback(item.published, cfg["search"]["lookback_hours"])
        and _is_tech(item, cfg["search"])
    ]
    fresh.sort(key=lambda item: item.published, reverse=True)
    fresh = fresh[:per_run]
    print(f"[info] {len(raw_items)} artikler hentet, {len(fresh)} nye")

    images.seed_used(db.image_sources(conn), db.image_credits(conn))

    translator = Translator(cfg)
    reviewers: list[Translator] = []
    if cfg["review"]["enabled"]:
        for spec in cfg["review"]["chain"]:
            try:
                reviewers.append(Translator({"llm": spec}))
            except (ValueError, KeyError) as exc:
                print(f"[warn] hopper over anmelder {spec.get('provider')}: {exc}")

    added: list[Article] = []
    used_slugs = db.slugs(conn)

    for raw in fresh:
        try:
            translated = translator.translate(raw)
        except QuotaExceeded as exc:
            print(f"[warn] {exc}, stopper denne kjøringen")
            break
        except RuntimeError as exc:
            print(f"[warn] {exc}")
            continue
        for reviewer in list(reviewers):
            metadata = f"forfatter={raw.author} | lisens={raw.license} | {raw.meta_blob[:2500]}"
            review_prompt = REVIEW_PROMPT.format(
                source=raw.source,
                metadata=metadata,
                text=raw.text[: reviewer.max_chars],
                draft=json.dumps(translated, ensure_ascii=False),
            )
            try:
                reviewed = reviewer.translate(raw, prompt_override=review_prompt)
            except QuotaExceeded as exc:
                reviewers.remove(reviewer)
                print(f"[warn] {reviewer.provider}/{reviewer.model}: {exc}, bytter anmelder")
                continue
            except RuntimeError as exc:
                print(f"[warn] andre pass feilet: {exc}")
                continue
            if reviewed.get("title") and reviewed.get("ingress"):
                translated = reviewed
            break

        translated["title"] = _clean(translated["title"])
        translated["ingress"] = _clean(translated["ingress"])
        translated["body"] = [_clean(p) for p in translated["body"]]
        translated["tags"] = [_clean(t) for t in translated["tags"]]
        if not translated.get("relevant", True):
            db.seen_add(conn, _key(raw.original_url), raw.published)
            conn.commit()
            print(f"[skip] ikke teknologi: {raw.original_title[:60]}")
            continue
        slug = slugify(translated["title"])
        if slug in used_slugs:
            slug = f"{slug}-{_key(raw.original_url)[:6]}"
        used_slugs.add(slug)
        article = Article(
            raw=raw,
            slug=slug,
            title=translated["title"],
            ingress=translated["ingress"],
            paragraphs=translated["body"],
            tags=translated["tags"],
            image_query=translated.get("image_query", ""),
            importance=translated.get("importance", 5),
            content_type=translated.get("content_type", "news"),
            discovered_at=datetime.now(timezone.utc).isoformat(),
            image=images.prepare(
                raw,
                slug,
                data_dir,
                translated["image"],
                cfg,
                translated["title"],
                raw.category,
                translated["tags"],
                translated.get("image_query", ""),
            ),
        )
        db.upsert_article(conn, article_to_dict(article))
        db.seen_add(conn, _key(raw.original_url), raw.published)
        conn.commit()
        added.append(article)
        print(f"[ok] {slug} (bilde: {translated['image'].get('use_image')})")

    db.record_run(conn, now, len(added))
    following = state.schedule_next(
        state_path, now, cfg["schedule"]["min_hours"], cfg["schedule"]["max_hours"]
    )
    compressed = _compress_old_images(conn, cfg, now, images_dir)
    state.set_result(state_path, len(added), compressed)

    total = _render(conn, cfg, output_dir)
    conn.close()

    print(f"[done] {len(added)} nye artikler, {total} totalt")
    print(f"[info] neste kjøring {following:%Y-%m-%d %H:%M} UTC")
    return following


def _compress_old_images(conn, cfg: dict, now: datetime, images_dir: Path) -> int:
    days = cfg["images"]["compress_after_days"]
    if days <= 0:
        return 0
    cutoff = (now - timedelta(days=days)).isoformat()
    rows = db.uncompressed_images(conn, cutoff)
    if not rows:
        return 0
    saved = 0
    for slug, relative in rows:
        path = images_dir / Path(relative).name
        if path.exists() and path.suffix.lower() in {".jpg", ".jpeg"}:
            saved += images.compress_image(
                path,
                cfg["images"]["compress_quality"],
                cfg["images"]["compress_max_width"],
                cfg["images"]["compress_min_bytes"],
            )
        db.mark_compressed(conn, slug)
    conn.commit()
    print(f"[info] komprimerte {len(rows)} eldre bilder, sparte {saved // 1024} KB")
    return len(rows)


def serve(cfg: dict) -> None:
    while True:
        try:
            following = run(cfg)
        except Exception as exc:  # keep the daemon alive across transient failures
            print(f"[warn] kjøring feilet: {exc}")
            following = None
            time.sleep(300)
            continue
        wait = 3600.0
        if following:
            wait = max(60.0, (following - datetime.now(timezone.utc)).total_seconds())
        print(f"[info] sover {wait / 3600:.1f} timer")
        time.sleep(wait)


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="kjør én syklus hvis den er due")
    mode.add_argument("--serve", action="store_true", help="kjør som tjeneste med tilfeldige intervaller")
    parser.add_argument("--force", action="store_true", help="ignorer neste kjøretid")
    args = parser.parse_args()
    cfg = load_config()
    if args.serve:
        serve(cfg)
    else:
        run(cfg, force=args.force)


if __name__ == "__main__":
    main()
