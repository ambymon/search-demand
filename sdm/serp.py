"""Видача Google на запит: хто в органіці і хто в товарній рекламі (`sdm serp`).

Пастки, заміряні пробою:
- органічні посилання здебільшого приходять редиректом `https://google.com/goto?url=…` з
  `domain: google.com` — справжній домен лише в `breadcrumb` («https://www.amazon.com › …»);
  відео-картки мають breadcrumb на кшталт «222.8K+ views» — домену нема зовсім;
- текстової реклами (`paid`) у видачі скрейпера нема навіть на «car insurance quotes» — список
  тих, хто КУПУЄ ключ, звідси не зібрати; `shopping` («Sponsored products») приходить на запитах
  із наміром купити («buy nmn» — 6 продавців), на «nmn supplement» — нема;
- live-ендпоінт: рівно одна задача на POST; ціна — за сторінку з 10 результатів.
"""
import hashlib
import re

SERP = "serp/google/organic/live/advanced"
PAGE = 10

_HOST = re.compile(r"^https?://([^\s/›·]+)")


def _bare(host: str) -> str:
    host = host.lower().strip(".")
    return host[4:] if host.startswith("www.") else host


def serp_domain(item: dict):
    """Справжній домен органічного рядка; None, якщо його нема (відео-картка)."""
    domain = (item.get("domain") or "").lower()
    url = item.get("url") or ""
    if domain and domain != "google.com" and "google.com/goto" not in url:
        return _bare(domain)
    m = _HOST.match((item.get("breadcrumb") or "").strip())
    return _bare(m.group(1)) if m else None


def serp_name(keyword: str) -> str:
    """Ім'я сирого файлу: slug + хеш — «bpc-157» і «bpc 157» не перетирають одне одного."""
    slug = re.sub(r"[^a-z0-9]+", "-", keyword.lower()).strip("-")[:40]
    return f"serp-{slug}-{hashlib.md5(keyword.encode('utf-8')).hexdigest()[:6]}"


def parse_serp(raw: dict) -> list:
    """Рядки видачі: organic (rank = місце серед органіки), shopping (rank у блоці), paid."""
    rows = []
    for task in raw.get("tasks") or []:
        for result in task.get("result") or []:
            keyword = (result or {}).get("keyword") or (task.get("data") or {}).get("keyword")
            n_org = n_paid = 0
            for item in (result or {}).get("items") or []:
                kind = item.get("type")
                if kind == "organic":
                    n_org += 1
                    rows.append({"keyword": keyword, "type": "organic", "rank": n_org,
                                 "domain": serp_domain(item), "seller": "", "price": None,
                                 "title": item.get("title") or ""})
                elif kind == "paid":
                    n_paid += 1
                    rows.append({"keyword": keyword, "type": "paid", "rank": n_paid,
                                 "domain": serp_domain(item), "seller": "", "price": None,
                                 "title": item.get("title") or ""})
                elif kind == "shopping":
                    for i, el in enumerate(item.get("items") or [], 1):
                        rows.append({"keyword": keyword, "type": "shopping", "rank": i, "domain": None,
                                     "seller": el.get("source") or el.get("seller") or "",
                                     "price": (el.get("price") or {}).get("current"),
                                     "title": el.get("title") or ""})
    return rows
