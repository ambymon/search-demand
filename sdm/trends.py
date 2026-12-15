"""Trends як ДРУГИЙ шар: динаміка й сезонність, не ранжування.

Trends нормує 0-100 усередині набору й бере максимум 5 термінів. Щоб порівняти
більше, у кожен батч кладеться незмінний якір, і за ним шкали зводяться.
"""
MAX_TERMS = 5


def batch_with_anchor(keywords: list, anchor: str, size: int = MAX_TERMS) -> list:
    """Розбиває список ключових слів на батчи з якорем у кожному.

    Якір завжди присутній у кожному батчі (займає один слот), решта місця займають
    ключові слова, які не дублюються з якорем. Розміри батчів не перевищують size.
    """
    payload = [k for k in keywords if k != anchor]
    room = size - 1
    return [[anchor] + payload[i:i + room] for i in range(0, len(payload), room)]


def rescale(batches: list, anchor: str) -> tuple:
    """Зводить відносні шкали батчів в одну через рівень якоря.

    Trends нормує значення 0-100 усередині кожного набору, тому якір мав рівні
    на різних батчах. Ця функція ділить всі значення на рівень якоря в його батчі
    й об'єднує результати в одну шкалу.

    Повертає **пару** `(ranked, unmeasured)`:
      * `ranked` — {термін: відношення до якоря}, і сам якір у ньому з явним 1.0
        (інакше рядок «1.0× (якір)» доводиться дописувати в артефакт руками);
      * `unmeasured` — терміни, для яких Trends не дав ЖОДНОЇ числової точки
        (`None` з `_average_interest`). Вони НЕ ранжуються й не отримують 0.0:
        «не виміряно» і «виміряний нуль» — різні висновки, а `trend` — останній
        шанс врятувати кластер із `below_threshold` перед відкиданням. Фабрикація
        нуля тут відкидала б саме ті рідкісні болі, заради яких другий шар існує.

    Три умови помилки:
    - Якір відсутній у якомусь батчі — шкалу нема на що зводити
    - Якір не виміряний (None) — зводити нема чим, потрібен частіший якір
    - Якір на нулі — ділення дало б inf; потрібен якір частіший
    """
    ranked, unmeasured = {}, []
    for batch in batches:
        if anchor not in batch:
            raise ValueError(f"якір {anchor!r} відсутній у батчі — шкали не звести")
        base = batch[anchor]
        if base is None:
            raise ValueError(
                f"якір {anchor!r} не виміряний в одному з батчів (жодної числової точки) — "
                "обери частотніший якір"
            )
        if not base:
            raise ValueError(
                f"якір {anchor!r} на нулі в одному з батчів — обери частотніший якір"
            )
        for keyword, value in batch.items():
            if keyword == anchor:
                continue
            if value is None:
                if keyword not in unmeasured:
                    unmeasured.append(keyword)
                continue
            ranked[keyword] = value / base
    ranked[anchor] = 1.0
    return ranked, unmeasured


def peak_months(raw_list: list) -> dict:
    """{термін: 'YYYY-MM'} — місяць з найвищим середнім індексом Trends."""
    sums = {}
    for raw in raw_list:
        for task in raw.get("tasks") or []:
            for result in task.get("result") or []:
                for item in result.get("items") or []:
                    kws = item.get("keywords") or []
                    for point in item.get("data") or []:
                        month = (point.get("date_from") or "")[:7]
                        if not month:
                            continue
                        for i, v in enumerate(point.get("values") or []):
                            if i < len(kws) and v is not None:
                                acc = sums.setdefault(kws[i], {}).setdefault(month, [0.0, 0])
                                acc[0] += v
                                acc[1] += 1
    return {k: max(m.items(), key=lambda kv: kv[1][0] / kv[1][1])[0] for k, m in sums.items() if m}


def combine(ranked: dict, anchor: str, volumes: dict) -> list:
    """Зводить індекс Trends і обсяг Ads в одну таблицю.

    `est_volume` = індекс × обсяг якоря — незалежна від Ads оцінка рівня. Велике
    розходження з `volume` = Ads склеїв варіанти або Trends округлив дрібний запит.
    """
    base = (volumes.get(anchor) or {}).get("volume")
    rows = []
    for kw, idx in ranked.items():
        v = volumes.get(kw) or {}
        rows.append({
            "keyword": kw, "index": idx, "volume": v.get("volume"),
            "est_volume": round(idx * base) if base else None,
            "cpc": v.get("cpc"), "bid_low": v.get("bid_low"), "bid_high": v.get("bid_high"),
        })
    return sorted(rows, key=lambda r: -(r["volume"] or 0))
