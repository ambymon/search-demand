import pytest
from sdm.budget import estimate, BudgetGuard, BudgetExceeded, PRICES


def test_prices_are_the_measured_ones():
    """Ставки заміряні живим викликом 08.2026, не взяті з доки."""
    assert PRICES["keywords_data/google_ads/search_volume/live"] == (0.09, 0.0)
    assert PRICES["keywords_data/google_trends/explore/live"] == (0.011, 0.0)
    assert PRICES["dataforseo_labs/google/keyword_ideas/live"] == (0.012, 0.00012)


def test_search_intent_key_matches_the_working_url_not_the_price_tree():
    """Фікс-раунд 2: прайс-дерево акаунта (/v3/appendix/user_data) тримає
    search_intent у корені dataforseo_labs, без сегмента 'google'. Але робочий
    URL — з 'google': живий виклик без нього дав 40400 Not Found (cost: 0),
    з ним — 20000 Ok. Ключ PRICES мусить бути шляхом виклику, не записом
    прайс-дерева."""
    assert PRICES["dataforseo_labs/google/search_intent/live"] == (0.012, 0.00012)
    assert "dataforseo_labs/search_intent/live" not in PRICES


def test_estimate_counts_per_request_and_per_result():
    cost = estimate([("dataforseo_labs/google/keyword_ideas/live", 1000)])
    assert cost == pytest.approx(0.012 + 1000 * 0.00012)


def test_estimate_of_a_full_geo_run_stays_near_three_dollars():
    """Реальна форма прогону: 15 seed-розширень + вимір + intent + тренди."""
    plan = [("dataforseo_labs/google/keyword_ideas/live", 1000)] * 15
    plan += [("keywords_data/google_ads/search_volume/live", 0)]
    plan += [("dataforseo_labs/google/search_intent/live", 1000)]
    plan += [("keywords_data/google_trends/explore/live", 0)] * 8
    assert estimate(plan) < 3.0


def test_guard_blocks_before_spending():
    guard = BudgetGuard(ceiling=2.0)
    guard.record(1.5)
    with pytest.raises(BudgetExceeded, match="2.0"):
        guard.check(0.9)


def test_guard_allows_within_ceiling():
    guard = BudgetGuard(ceiling=2.0)
    guard.record(1.0)
    guard.check(0.5)
    assert guard.spent == 1.0
