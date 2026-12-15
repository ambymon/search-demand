"""Резолв назви країни в location_code.

Гео, якого немає в кеші, НЕ вгадується: помилка з підказкою, як дозаписати.
Мовчазний фолбек тут означає замір не того ринку.

Примітка: коди turkey (2792, живі прогони) і canada (2124) — верифіковані.
Коди для решти країн взяті з довідника DataForSEO і НЕ перевірені живим викликом —
вони перевіряються при першому реальному використанні гео.
"""
import json
import pathlib

CACHE_PATH = pathlib.Path(__file__).parent / "data" / "locations.json"


class LocationNotFound(Exception):
    pass


def _load() -> dict:
    return json.loads(CACHE_PATH.read_text())


# Аліаси → канонічна назва з кешу. `--geo US` тричі ламав прогони.
ALIASES = {
    "us": "united states", "usa": "united states", "u.s.": "united states",
    "u.s.a.": "united states", "america": "united states",
    "uk": "united kingdom", "gb": "united kingdom", "great britain": "united kingdom",
    "tr": "turkey", "turkiye": "turkey", "türkiye": "turkey",
    "br": "brazil", "kz": "kazakhstan", "az": "azerbaijan", "in": "india",
    "pl": "poland", "ua": "ukraine", "sa": "saudi arabia", "ksa": "saudi arabia",
    "fr": "france", "mx": "mexico", "id": "indonesia", "ca": "canada",
    "de": "germany", "it": "italy", "es": "spain", "nl": "netherlands",
    "at": "austria", "ch": "switzerland", "be": "belgium", "se": "sweden",
    "dk": "denmark", "no": "norway", "fi": "finland",
}


def resolve_location(name: str, client=None) -> int:
    key = " ".join(name.strip().lower().split())
    key = ALIASES.get(key, key)
    cache = _load()
    if key in cache:
        return cache[key]
    raise LocationNotFound(
        f"Гео {name!r} немає в кеші. Візьми код із "
        "POST /v3/keywords_data/google_ads/locations і додай рядок у sdm/data/locations.json — "
        "разом із поміткою, що він підтверджений живим викликом."
    )
