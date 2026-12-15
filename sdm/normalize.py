"""Нормалізація відповідей у плоскі рядки.

Два правила, які легко порушити й дорого помітити:
  * search_volume=None означає «нижче порога виміру Ads», а не нуль попиту;
  * довжина monthly_searches змінна — вимірюємо, не припускаємо.
"""

SOURCE_FAMILY = "google"


def parse_search_volume(raw: dict) -> list:
    """Перетворення сирої відповіді API у нормалізовані рядки.

    Аргументи:
        raw: Сира відповідь від DataForSEO API з полем 'tasks'.

    Повертає:
        Список словників з нормалізованими полями для кожного ключового слова.
    """
    rows = []
    for task in raw.get("tasks") or []:
        for item in task.get("result") or []:
            volume = item.get("search_volume")
            months = item.get("monthly_searches") or []
            stamps = sorted(
                (m.get("year"), m.get("month")) for m in months
                if m.get("year") and m.get("month")
            )
            rows.append({
                "keyword": item.get("keyword"),
                "volume": volume,
                "below_threshold": volume is None,
                "months_measured": len(months),
                "series": _series(months),
                "month_first": _stamp(stamps[0]) if stamps else None,
                "month_last": _stamp(stamps[-1]) if stamps else None,
                "competition": item.get("competition"),
                "cpc": item.get("cpc"),
                # Оцінка Google за агрегатом аукціону, НЕ ставка конкретного гравця:
                # реальні ставки конкурентів закриті для всіх (і для Semrush/SpyFu).
                "bid_low": item.get("low_top_of_page_bid"),
                "bid_high": item.get("high_top_of_page_bid"),
                "source_family": SOURCE_FAMILY,
                "geo": item.get("location_code"),
                "lang": item.get("language_code"),
            })
    return rows


def _series(months: list) -> tuple:
    """12-міс. ряд як підпис запиту: ((рік, міс, обсяг), …) за зростанням дати.

    Keyword Planner склеює близькі варіанти («urolithin a» / «urolithin-a») і віддає кожному
    той самий обсяг і той самий ряд (пілот 12.2026) — за цим підписом агрегація
    рахує склеєні варіанти один раз.
    """
    return tuple(sorted(
        (m.get("year"), m.get("month"), m.get("search_volume"))
        for m in months or [] if m.get("year") and m.get("month")
    ))


def parse_suggestions(raw: dict) -> list:
    """Сира відповідь `keyword_suggestions` (DataForSEO Labs) → рядки форми parse_search_volume.

    Labs несе в `keyword_info` ті самі дані Google Ads, що й `search_volume`
    (обсяг, 12-міс. ряд, CPC, bid): на пілоті 12.2026 збіг майже повний. Intent із Labs
    (`search_intent_info`) старіший за живий ендпоінт (збіг лише частковий) — тому лежить окремим
    полем `labs_intent`, а не в `intent`.
    """
    rows = []
    for task in raw.get("tasks") or []:
        for result in task.get("result") or []:
            for item in (result or {}).get("items") or []:
                info = item.get("keyword_info") or {}
                volume = info.get("search_volume")
                months = info.get("monthly_searches") or []
                stamps = sorted((m.get("year"), m.get("month")) for m in months
                                if m.get("year") and m.get("month"))
                rows.append({
                    "keyword": item.get("keyword"),
                    "volume": volume,
                    "below_threshold": volume is None,
                    "months_measured": len(months),
                    "series": _series(months),
                    "month_first": _stamp(stamps[0]) if stamps else None,
                    "month_last": _stamp(stamps[-1]) if stamps else None,
                    "competition": info.get("competition"),
                    "cpc": info.get("cpc"),
                    "bid_low": info.get("low_top_of_page_bid"),
                    "bid_high": info.get("high_top_of_page_bid"),
                    "labs_intent": (item.get("search_intent_info") or {}).get("main_intent"),
                    "source_family": SOURCE_FAMILY,
                    "geo": item.get("location_code"),
                    "lang": item.get("language_code"),
                })
    return rows


def sort_by_volume(rows: list) -> list:
    """Сортування за спаданням попиту. None не дорівнює нулю, але в хвості — з прапорцем.

    Аргументи:
        rows: Список нормалізованих рядків від parse_search_volume.

    Повертає:
        Відсортований список за обсягом пошуку: реальні значення спадають,
        потім None (below_threshold=True) з вмістом нуля.
    """
    return sorted(rows, key=lambda r: (r["volume"] is not None, r["volume"] or 0), reverse=True)


def _stamp(pair: tuple) -> str:
    year, month = pair
    return f"{year:04d}-{month:02d}"


def measurement_window(rows: list) -> tuple:
    """Фактичне вікно виміру пулу: (перший місяць, останній місяць, к-сть місяців).

    Правило 6 спеки вимагає вікно в шапці артефакту, і воно ПЛАВАЄ між прогонами:
    один прогін дав 11 місяців, другий того ж дня — 2025-08…2026-07, третій —
    2025-07…2026-06. Тому вікно ЧИТАЄТЬСЯ з даних, а не припускається як «12 міс».

    Повертає `(None, None, 0)`, якщо в пулі немає жодної точки `monthly_searches`
    (наприклад, весь пул `below_threshold`) — тоді вікно чесно невідоме.
    """
    firsts = [r["month_first"] for r in rows if r.get("month_first")]
    lasts = [r["month_last"] for r in rows if r.get("month_last")]
    if not firsts or not lasts:
        return None, None, 0
    return min(firsts), max(lasts), max(r.get("months_measured") or 0 for r in rows)
