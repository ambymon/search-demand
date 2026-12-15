"""Тематична агрегація пулу — той вихід, заради якого робиться замір.

Механічні кластери за першим токеном (classify.cluster_by_tokens) дають зріз під
іншим кутом і лишаються як були. Тут — семантичні теми болю: саме цю таблицю
раніше збирали ad-hoc скриптом, тобто вона гинула разом із сесією.
"""
import json
import re

# Карти тем у коді тула немає: семантика тем — судження під конкретний ринок
# і Job, тому вона приходить лише файлом через --themes. Без файлу — порожній список, і CLI
# друкує попередження замість таблиці. Приклад формату — examples/themes-example.json.
OTHER = "інше (поза темами)"


def load_themes(path=None) -> list:
    if not path:
        return []
    data = json.loads(open(path, encoding="utf-8").read())
    return [(t["name"], t["pattern"]) for t in data.get("themes", [])]


def aggregate(rows: list, themes: list) -> list:
    if not themes:
        return []
    buckets = {name: [] for name, _ in themes}
    buckets[OTHER] = []
    for row in rows:
        kw = row.get("keyword") or ""
        for name, pattern in themes:
            if re.search(pattern, kw, re.I):
                buckets[name].append(row)
                break
        else:
            buckets[OTHER].append(row)

    out = []
    for name, members in buckets.items():
        if not members:
            continue
        labels = [m.get("intent") for m in members if m.get("intent")]
        top = max(set(labels), key=labels.count) if labels else None
        volume, glued = _volume_without_glued(members)
        out.append({
            "theme": name,
            "volume": volume,
            "glued": glued,
            "queries": len(members),
            "below_threshold": sum(1 for m in members if m.get("volume") is None),
            "intent": top,
            "intent_share": (100 * labels.count(top) // len(labels)) if labels else 0,
        })
    return sorted(out, key=lambda t: -t["volume"])


def _volume_without_glued(members: list) -> tuple:
    """Сума обсягу теми, де склеєні варіанти Keyword Planner рахуються ОДИН раз.

    Planner віддає близьким формам («urolithin a» / «urolithin-a», «supplement» / «supplements»)
    той самий обсяг і той самий 12-міс. ряд. Проста сума на пілоті 12.2026 давала
    помітний подвійний обсяг на пулі й майже ×2 на окремих запитах. Підпис дубля — (обсяг, непорожній ряд);
    рядки без ряду (стара форма даних) ніколи не склеюються, щоб не з'їсти різні запити.
    -> (обсяг, скільки рядків визнано склеєними).
    """
    seen, total, glued = set(), 0, 0
    for m in members:
        volume = m.get("volume")
        if not volume:
            continue
        series = m.get("series")
        if series:
            key = (volume, series)
            if key in seen:
                glued += 1
                continue
            seen.add(key)
        total += volume
    return total, glued
