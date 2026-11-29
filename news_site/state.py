import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _parse(value: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def next_run(path: Path) -> datetime | None:
    return _parse(str(_load(path).get("next_run", "")))


def schedule_next(path: Path, now: datetime, low: float, high: float) -> datetime:
    low, high = sorted((max(0.1, low), max(0.1, high)))
    moment = now + timedelta(hours=random.uniform(low, high))
    data = _load(path)
    data["next_run"] = moment.isoformat()
    _save(path, data)
    return moment


def daily_target(path: Path, day: str, low: int, high: int) -> int:
    data = _load(path)
    days = data.get("days") or {}
    entry = days.get(day) or {}
    try:
        target = int(entry.get("target"))
    except (TypeError, ValueError):
        low, high = sorted((max(0, low), max(0, high)))
        target = random.randint(low, high)
        entry["target"] = target
        days[day] = entry
    data["days"] = {key: value for key, value in sorted(days.items())[-14:]}
    _save(path, data)
    return target


def set_result(path: Path, added: int, compressed: int) -> None:
    data = _load(path)
    data["last_added"] = added
    data["last_compressed"] = compressed
    data["last_run"] = datetime.now(timezone.utc).isoformat()
    _save(path, data)
