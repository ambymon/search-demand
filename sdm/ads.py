"""Google Ads Transparency через DataForSEO: хто крутить рекламу, які формати, як довго.

Що Transparency дає і чого НЕ дає (перевірено живими викликами):
  * дає: креативи (text/image/video), first_shown/last_shown, платформу, регіон;
  * НЕ дає: spend, покази, ключові слова, ставки — для комерційної реклами США їх немає;
  * text-оголошення віддаються картинкою (`image_url`) — текст читати vision-моделлю;
  * SERP-ендпоінти DataForSEO зараз «сліпі» до блоків `paid`, тому «хто купує запит»
    міряти тут, а не через SERP.
"""
import collections
import datetime as dt
import json
import pathlib

BRANDS_FILE = pathlib.Path(__file__).parent / "data" / "advertisers.json"


def brand_domains(brand: str, path=BRANDS_FILE) -> list:
    """Усі домени бренду з мапи. Невідомий бренд — явна помилка, не тихий порожній список."""
    data = json.loads(pathlib.Path(path).read_text())
    key = brand.lower()
    if key not in data or key.startswith("_"):
        known = ", ".join(k for k in data if not k.startswith("_"))
        raise SystemExit(f"бренду {brand!r} нема в {path.name}; відомі: {known}. Допиши його туди.")
    return data[key]["domains"]


def merge_raws(raws: list) -> dict:
    """Склеює кілька відповідей ads_search в одну, без дублів creative_id."""
    seen, items = set(), []
    for raw in raws:
        for it in _items(raw):
            cid = it.get("creative_id")
            if cid in seen:
                continue
            seen.add(cid)
            items.append(it)
    return {"tasks": [{"result": [{"items": items}]}]}

ADS_SEARCH = "serp/google/ads_search/live/advanced"
ADVERTISERS = "serp/google/ads_advertisers/live/advanced"


def _items(raw: dict) -> list:
    out = []
    for task in raw.get("tasks") or []:
        for res in task.get("result") or []:
            out.extend(res.get("items") or [])
    return out


def parse_advertisers(raw: dict) -> list:
    rows = []
    for it in _items(raw):
        rows.append({
            "advertiser_id": it.get("advertiser_id"),
            # `ads_domain` — рядок-домен без id: його креативи тягнути `ads --target <домен>`.
            "name": it.get("title") or it.get("name") or it.get("domain"),
            "verified": bool(it.get("verified")),
            "approx_ads": it.get("approx_ads_count"),
            "location": it.get("location"),
            "type": it.get("type"),
        })
    return sorted(rows, key=lambda r: r["approx_ads"] or 0, reverse=True)


def _date(s):
    return dt.date.fromisoformat(s[:10]) if s else None


def summarize_ads(raw: dict, today: str = None, top: int = 10) -> dict:
    items = _items(raw)
    now = dt.date.fromisoformat(today) if today else dt.date.today()
    ads = []
    for it in items:
        first, last = _date(it.get("first_shown")), _date(it.get("last_shown"))
        ads.append({
            "creative_id": it.get("creative_id"),
            "advertiser_id": it.get("advertiser_id"),
            "format": it.get("format"),
            "first_shown": it.get("first_shown") or "",
            "last_shown": it.get("last_shown") or "",
            "days": (last - first).days if first and last else 0,
            "active_30d": bool(last and (now - last).days <= 30),
            "url": it.get("url"),
            "image_url": it.get("preview_image", {}).get("url") if isinstance(it.get("preview_image"), dict) else it.get("image_url"),
        })
    firsts = [a["first_shown"] for a in ads if a["first_shown"]]
    lasts = [a["last_shown"] for a in ads if a["last_shown"]]
    return {
        "ads": len(ads),
        "formats": dict(collections.Counter(a["format"] for a in ads)),
        "first_shown_min": min(firsts)[:10] if firsts else None,
        "last_shown_max": max(lasts)[:10] if lasts else None,
        "active_30d": sum(a["active_30d"] for a in ads),
        "long_running_90d": sum(a["days"] >= 90 for a in ads),
        "by_first_month": dict(sorted(collections.Counter(a["first_shown"][:7] for a in ads if a["first_shown"]).items())),
        "longest": sorted(ads, key=lambda a: -a["days"])[:top],
        "longest_all": sorted(ads, key=lambda a: -a["days"]),
        "creatives": ads,
    }


# ---------------------------------------------------------------- пакетний прохід за списком доменів
FORMATS = ("text", "image", "video")


def batch_name(domain: str, fmt: str, geo: str = "", platform: str = "") -> str:
    """Без платформи — старе ім'я (кеш давніших прогонів лишається дійсним)."""
    plat = f"-{platform}" if platform else ""
    return f"ads-{domain}-{fmt}{plat}-{geo or 'anywhere'}".replace(" ", "_")


def read_targets(text: str) -> list:
    """Домен на рядок; `#` — коментар; схема, www. і шлях зрізаються; дублі прибираються."""
    out = []
    for line in text.splitlines():
        d = line.split("#")[0].strip().lower()
        d = d.split("://", 1)[-1].split("/")[0].removeprefix("www.")
        if "." in d and d not in out:
            out.append(d)
    return out


def batch_row(domain: str, per_format: dict, depth: int, today: str = None) -> dict:
    """{формат: сира відповідь | None (40102, креативів нема)} → рядок таблиці.

    `<формат>_capped` = 1, якщо креативів рівно стеля depth: Transparency віддає найсвіжіші першими, тож перший показ
    і старі креативи в такого домену зміщені — для дати старту потрібен дозбір вужчими вікнами дат.
    """
    row, firsts, advertisers = {"domain": domain}, [], set()
    for fmt, raw in per_format.items():
        s = summarize_ads(raw or {"tasks": []}, today=today)
        row.update({f"{fmt}_ads": s["ads"], f"{fmt}_capped": int(s["ads"] >= depth),
                    f"{fmt}_first": s["first_shown_min"] or "", f"{fmt}_last": s["last_shown_max"] or "",
                    f"{fmt}_active_30d": s["active_30d"], f"{fmt}_long_90d": s["long_running_90d"],
                    f"{fmt}_by_month": json.dumps(s["by_first_month"], ensure_ascii=False) if s["ads"] else ""})
        if s["first_shown_min"]:
            firsts.append(s["first_shown_min"])
        advertisers |= {it.get("title") or it.get("advertiser_id") for it in _items(raw or {})} - {None, ""}
    row["first_any"] = min(firsts) if firsts else ""
    row["advertisers"] = " | ".join(sorted(advertisers))
    return row

