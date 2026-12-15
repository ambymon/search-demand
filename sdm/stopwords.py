"""Стоп-листи омонімів по мовах.

Слово, що в ніші означає одне, а в мові — інше, дає фальшивий обсяг і не
відрізняється від справжнього попиту нічим, крім знання мови. Тому список
накопичуваний: кожен прогін, що знайшов омонім, дописує рядок.
"""
import json
import pathlib
import re
import unicodedata

DATA_DIR = pathlib.Path(__file__).parent / "data"


def load_stopwords(lang: str) -> list:
    """Патерни омонімів для мови. Немає файлу — порожній список, не помилка."""
    path = DATA_DIR / f"stopwords-{lang}.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [entry["pattern"] for entry in data.get("patterns", [])]


def _strip_combining(text: str) -> str:
    """Прибирає комбіновані діакритики, які лишає str.lower() на турецькій İ.

    Python не робить турецько-специфічний касефолдинг: 'İ'.lower() == 'i̇'
    (i + окрема комбінована крапка), тому буквальний патерн типу \\bfinal\\b
    інакше не збігається з уже приведеним до нижнього регістру текстом.
    """
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def is_homonym(keyword: str, patterns: list) -> bool:
    normalized = _strip_combining(keyword or "")
    return any(re.search(p, normalized, re.I) for p in patterns)
