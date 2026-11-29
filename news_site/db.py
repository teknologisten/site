import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    slug TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    discovered_at TEXT NOT NULL DEFAULT '',
    importance INTEGER NOT NULL DEFAULT 0,
    content_type TEXT NOT NULL DEFAULT 'news',
    image_path TEXT NOT NULL DEFAULT '',
    image_source TEXT NOT NULL DEFAULT '',
    image_credit TEXT NOT NULL DEFAULT '',
    image_created TEXT NOT NULL DEFAULT '',
    image_compressed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_articles_published ON articles(published_at DESC);
CREATE INDEX IF NOT EXISTS idx_articles_discovered ON articles(discovered_at);
CREATE TABLE IF NOT EXISTS seen (
    url_hash TEXT PRIMARY KEY,
    published TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    day TEXT NOT NULL,
    added INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_runs_day ON runs(day);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def _iso(value: str, fallback: str) -> str:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return fallback
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()


def _published(article: dict) -> str:
    raw = article.get("raw") or {}
    now = datetime.now(timezone.utc).isoformat()
    return _iso(raw.get("published") or article.get("discovered_at") or "", now)


def upsert_article(conn: sqlite3.Connection, article: dict) -> None:
    raw = article.get("raw") or {}
    image = article.get("image") or {}
    discovered = _iso(article.get("discovered_at") or "", datetime.now(timezone.utc).isoformat())
    conn.execute(
        """
        INSERT INTO articles (
            slug, data, category, published_at, discovered_at, importance, content_type,
            image_path, image_source, image_credit, image_created, image_compressed
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        ON CONFLICT(slug) DO UPDATE SET
            data=excluded.data,
            category=excluded.category,
            published_at=excluded.published_at,
            discovered_at=excluded.discovered_at,
            importance=excluded.importance,
            content_type=excluded.content_type,
            image_path=excluded.image_path,
            image_source=excluded.image_source,
            image_credit=excluded.image_credit
        """,
        (
            article["slug"],
            json.dumps(article, ensure_ascii=False),
            str(raw.get("category", "")),
            _published(article),
            discovered,
            int(article.get("importance") or 0),
            str(article.get("content_type", "news")),
            str(image.get("path", "")),
            str(image.get("source_url", "")),
            str(image.get("credit", "")),
            discovered,
        ),
    )


def all_articles(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT data FROM articles ORDER BY published_at DESC, slug ASC").fetchall()
    return [json.loads(row["data"]) for row in rows]


def count_articles(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0])


def slugs(conn: sqlite3.Connection) -> set[str]:
    return {row["slug"] for row in conn.execute("SELECT slug FROM articles")}


def image_sources(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT image_source FROM articles WHERE image_source != ''").fetchall()
    return {row["image_source"] for row in rows}


def image_credits(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT image_credit, COUNT(*) AS total FROM articles WHERE image_credit != '' GROUP BY image_credit"
    ).fetchall()
    return {row["image_credit"]: int(row["total"]) for row in rows}


def uncompressed_images(conn: sqlite3.Connection, cutoff: str) -> list[tuple[str, str]]:
    rows = conn.execute(
        "SELECT slug, image_path FROM articles "
        "WHERE image_compressed = 0 AND image_path != '' AND image_created < ?",
        (cutoff,),
    ).fetchall()
    return [(row["slug"], row["image_path"]) for row in rows]


def mark_compressed(conn: sqlite3.Connection, slug: str) -> None:
    conn.execute("UPDATE articles SET image_compressed = 1 WHERE slug = ?", (slug,))


def seen_has(conn: sqlite3.Connection, key: str) -> bool:
    return conn.execute("SELECT 1 FROM seen WHERE url_hash = ?", (key,)).fetchone() is not None


def seen_add(conn: sqlite3.Connection, key: str, published: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO seen (url_hash, published) VALUES (?, ?)",
        (key, published or ""),
    )


def record_run(conn: sqlite3.Connection, started: datetime, added: int) -> None:
    conn.execute(
        "INSERT INTO runs (started_at, day, added) VALUES (?, ?, ?)",
        (started.isoformat(), started.strftime("%Y-%m-%d"), added),
    )
    conn.commit()


def articles_on(conn: sqlite3.Connection, day: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM articles WHERE substr(discovered_at, 1, 10) = ?", (day,)
    ).fetchone()
    return int(row[0])


def meta_get(conn: sqlite3.Connection, key: str) -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else ""


def meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def migrate_legacy(conn: sqlite3.Connection, data_dir: Path, site_images: Path) -> None:
    if not meta_get(conn, "legacy_json_imported"):
        path = data_dir / "articles.json"
        if path.exists():
            try:
                items = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                items = []
            for item in items:
                try:
                    upsert_article(conn, item)
                except (KeyError, TypeError):
                    continue
            conn.commit()
            if items:
                print(f"[info] importerte {len(items)} artikler fra articles.json")
        meta_set(conn, "legacy_json_imported", "1")

    if not meta_get(conn, "seen_json_imported"):
        path = data_dir / "seen.json"
        if path.exists():
            try:
                seen = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                seen = {}
            for key, published in seen.items():
                seen_add(conn, key, str(published))
            conn.commit()
            if seen:
                print(f"[info] importerte {len(seen)} URL-er fra seen.json")
        meta_set(conn, "seen_json_imported", "1")

    if not meta_get(conn, "images_migrated"):
        dest = data_dir / "images"
        has_dest = dest.exists() and any(dest.iterdir())
        if site_images.exists() and not has_dest:
            shutil.copytree(site_images, dest, dirs_exist_ok=True)
            print(f"[info] flyttet bilder til {dest}")
        meta_set(conn, "images_migrated", "1")
    conn.commit()
