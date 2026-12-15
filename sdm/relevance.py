"""Відсів пулу до ніші.

Розширення тягне КАТЕГОРІЮ, а не нішу: на живому прогоні seed «başvuru takip»
(відстеження заявки) витяг житлову програму TOKİ, іспити KPSS/MSÜ/LGS і держслужбу —
більше половини пулу виявилось поза нішею. Без відсіву сума тематичного кластера
включає чужий ринок, а саме суми і є ранжуванням болів.
"""
import re

from sdm.stopwords import is_homonym

MIN_ROOT = 3


def roots_from_seeds(seeds: list) -> list:
    """Корені для фільтра за замовчуванням — зі самих seed'ів, не з голови."""
    roots = []
    for seed in seeds:
        for token in re.split(r"[^\w]+", (seed or "").lower()):
            if len(token) >= MIN_ROOT and not token.isdigit() and token not in roots:
                roots.append(token)
    return roots


def split_relevant(rows: list, patterns: list, stopwords: list) -> tuple:
    """-> (relevant, dropped, report). dropped несе причину: 'off-niche' або 'homonym'."""
    relevant, dropped = [], []
    for row in rows:
        kw = (row.get("keyword") or "").lower()
        if stopwords and is_homonym(kw, stopwords):
            dropped.append(dict(row, reason="homonym"))
        elif patterns and not any(re.search(p, kw, re.I) for p in patterns):
            dropped.append(dict(row, reason="off-niche"))
        else:
            relevant.append(row)

    report = {
        "filter_enabled": bool(patterns),
        "stopwords_enabled": bool(stopwords),
        "patterns": list(patterns),
        "total": len(rows),
        "kept": len(relevant),
        "dropped": len(dropped),
        "dropped_homonym": sum(1 for r in dropped if r["reason"] == "homonym"),
        "dropped_examples": [r["keyword"] for r in dropped[:15]],
    }
    return relevant, dropped, report
