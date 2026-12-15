"""Механічні розрізи пулу.

Це напівфабрикат для скіла, а не готове ранжування: семантичне мапування
кластера на біль робить модель, і робить його видимим у рев'ю.
"""
from collections import defaultdict


def split_brand(rows: list, brands: list) -> tuple:
    """Запит з іменем конкурента належить аналізу конкурентів, а не заміру попиту на біль."""
    needles = [" ".join(b.strip().lower().split()) for b in brands if b.strip()]
    market, brand = [], []
    for row in rows:
        kw = (row.get("keyword") or "").lower()
        (brand if any(n in kw for n in needles) else market).append(row)
    return market, brand


def intent_labels(intent_raw: dict) -> dict:
    """{keyword: label} з однієї сирої відповіді search_intent."""
    labels = {}
    for task in intent_raw.get("tasks") or []:
        for result in task.get("result") or []:
            for item in result.get("items") or []:
                intent = item.get("keyword_intent") or {}
                labels[item.get("keyword")] = intent.get("label")
    return labels


def attach_intent(rows: list, intent_raw) -> list:
    """Приклеює intent до рядків. Приймає одну сиру відповідь АБО список відповідей.

    Список — бо пул більший за 1000 ключів міряється чанками, і кожен чанк дає
    свою відповідь; послідовний виклик по одній перетирав би intent рядків,
    яких у поточному чанку немає.
    """
    raws = intent_raw if isinstance(intent_raw, list) else [intent_raw]
    labels = {}
    for raw in raws:
        labels.update(intent_labels(raw))
    return [dict(row, intent=labels.get(row.get("keyword"))) for row in rows]


def cluster_by_tokens(rows: list, min_shared: int = 1) -> dict:
    """Чорнове групування за спільними токенами. Ключ кластера — ПЕРШИЙ значущий
    токен запиту (довший за 2 символи), не найчастіший: групування механічне й
    дешеве, семантику поверх нього кладе скіл. Запит без значущих токенів іде
    в бакет `_інше`."""
    buckets = defaultdict(list)
    for row in rows:
        tokens = [t for t in (row.get("keyword") or "").split() if len(t) > 2]
        if not tokens:
            buckets["_інше"].append(row)
            continue
        buckets[tokens[0]].append(row)
    return dict(buckets)


def assert_single_language(rows: list) -> None:
    """Пул однієї таблиці — одна мова ринку.

    Змішаний пул дає підсумок, який не належить жодному ринку: для двомовних ринків саме
    мовний розкол вирішує, який біль виглядає головним.
    """
    langs = {r.get("lang") for r in rows if r.get("lang")}
    if len(langs) > 1:
        raise ValueError(
            f"У пулі кілька мов ({sorted(langs)}) — тягни їх окремими прогонами "
            "й порівнюй таблиці, а не зливай в одну"
        )
