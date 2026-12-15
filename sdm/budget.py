"""Кошторис і гейт витрат.

Ставки заміряні живим викликом /v3/appendix/user_data 08.2026.

Автоматичного перезаміру НЕМА — процедура ручна, і це свідомо:
  1) `python3 -m sdm.cli doctor --out <тека>` кладе повну відповідь
     /v3/appendix/user_data у `<тека>/raw/user_data.json` — там прайс-дерево акаунта;
  2) звірити ставки з PRICES нижче й правити ТУТ, дописавши дату заміру;
  3) пастка нижче (прайс-дерево ≠ URL виклику) робить механічний імпорт дерева
     небезпечним — саме тому крок 2 ручний, а не прапорець.
"""

# endpoint -> (per_request, per_result)
#
# Ключі — це URL-шлях виклику, не запис прайс-дерева акаунта: прайс-дерево
# (/v3/appendix/user_data) тримає search_intent у корені dataforseo_labs, без
# сегмента google, а робочий URL вимагає dataforseo_labs/google/search_intent/live
# (перевірено живим викликом: без google — 40400 Not Found, cost: 0).
PRICES = {
    "keywords_data/google_ads/search_volume/live": (0.09, 0.0),
    "keywords_data/google_trends/explore/live": (0.011, 0.0),
    "dataforseo_labs/google/keyword_ideas/live": (0.012, 0.00012),
    "dataforseo_labs/google/related_keywords/live": (0.012, 0.00012),
    "dataforseo_labs/google/keyword_suggestions/live": (0.012, 0.00012),
    "dataforseo_labs/google/top_searches/live": (0.012, 0.00012),
    "dataforseo_labs/google/search_intent/live": (0.012, 0.00012),
    # Ads Transparency: заміряно фактичним `cost` 10.2026:
    # ads_search depth=40 → $0.002, depth=120 → $0.006.
    "serp/google/ads_search/live/advanced": (0.0, 0.00005),
    "serp/google/ads_advertisers/live/advanced": (0.002, 0.0),
    # Видача: фактичний `cost` 12.2026 — depth=10 → $0.002, depth=20 → $0.004.
    # Ставка — за сторінку з 10 результатів; кількість сторінок рахує `sdm serp`.
    "serp/google/organic/live/advanced": (0.002, 0.0),
}

DEFAULT_CEILING = 40.0   # стеля повного прогону
PHASE_A_CEILING = 3.0    # груба фаза не має права коштувати як повний прогін


class BudgetExceeded(Exception):
    pass


class UnknownEndpoint(Exception):
    pass


def estimate(plan: list) -> float:
    """plan: [(endpoint, expected_results), ...] -> вартість у доларах."""
    total = 0.0
    for endpoint, results in plan:
        if endpoint not in PRICES:
            raise UnknownEndpoint(
                f"Немає заміряної ціни для {endpoint!r}. Заміряй через /v3/appendix/user_data, "
                "не вигадуй ставку."
            )
        per_request, per_result = PRICES[endpoint]
        total += per_request + per_result * results
    return round(total, 6)


class BudgetGuard:
    def __init__(self, ceiling: float = DEFAULT_CEILING):
        self.ceiling = ceiling
        self.spent = 0.0

    def check(self, cost: float) -> None:
        if self.spent + cost > self.ceiling:
            raise BudgetExceeded(
                f"Прогін вийде за стелю {self.ceiling}: витрачено {self.spent:.2f}, "
                f"наступний крок {cost:.2f}. Підняти стелю — рішення власника."
            )

    def record(self, cost: float) -> None:
        self.spent = round(self.spent + cost, 6)
