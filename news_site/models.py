from dataclasses import dataclass, field


@dataclass
class Discovery:
    url: str
    title: str
    snippet: str
    category: str
    published: str = ""


@dataclass
class RawItem:
    source: str
    category: str
    original_url: str
    original_title: str
    text: str
    published: str
    image_url: str = ""
    author: str = ""
    license: str = ""
    meta_blob: str = ""


@dataclass
class Article:
    raw: RawItem
    slug: str
    title: str
    ingress: str
    paragraphs: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    image_query: str = ""
    importance: int = 0
    content_type: str = "news"
    discovered_at: str = ""
    image: dict = field(default_factory=dict)


def article_to_dict(article: Article) -> dict:
    return {**article.__dict__, "raw": article.raw.__dict__}


def article_from_dict(data: dict) -> Article:
    payload = dict(data)
    payload["raw"] = RawItem(**data["raw"])
    return Article(**payload)
