"""Розширення seed-формулювань у сиру семантику.

Два ендпоінти розширення НЕ однакові — ні на вході, ні на виході. Це виглядає
як симетрична пара, і саме тому тут стоїть цей коментар:

| | `keyword_ideas` | `related_keywords` |
|---|---|---|
| поле запиту | `keywords` (СПИСОК) | `keyword` (ОДНИНА, рядок) |
| де лежить термін | `items[].keyword` | `items[].keyword_data.keyword` |

Живий прогін 08.2026 показав ціну цієї асиметрії: `related_keywords` півжиття
отримував `keywords` і повертав `40501 Invalid Field: 'keyword'` — при верхньому
`20000 Ok` і `cost: 0`. Половина розширення не працювала ніколи, і це не помітили
ні по грошах, ні по тестах.
"""
from sdm.budget import estimate
from sdm.client import DFSError
from sdm.rawio import save_raw

IDEAS = "dataforseo_labs/google/keyword_ideas/live"
RELATED = "dataforseo_labs/google/related_keywords/live"
EXPECTED_RESULTS = 700   # оцінка для кошторису; факт логується після виклику

# Ендпоінт -> ім'я поля, у якому він чекає seed. Однина/множина — не описка.
SEED_FIELD = {IDEAS: "keywords", RELATED: "keyword"}


def _seed_payload(endpoint: str, seed: str, location: int, lang: str) -> dict:
    """Тіло запиту під форму КОНКРЕТНОГО ендпоінта (див. таблицю в докстрінгу модуля)."""
    field = SEED_FIELD[endpoint]
    value = [seed] if field == "keywords" else seed
    return {
        field: value,
        "location_code": location,
        "language_code": lang,
        "limit": 1000,
    }


def _endpoint_tag(endpoint: str) -> str:
    """Коротка мітка ендпоінта для імені файлу — остання значуща частина шляху
    (без хвостового 'live')."""
    parts = [p for p in endpoint.split("/") if p and p != "live"]
    return parts[-1] if parts else endpoint.replace("/", "-")


def dedupe(keywords: list) -> list:
    """Нормалізує регістр і пробіли, видаляє дублікати, зберігає порядок першого появлення."""
    seen, out = set(), []
    for kw in keywords:
        key = " ".join((kw or "").strip().lower().split())
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def _extract(raw: dict) -> list:
    """Витягує ключові слова з сирої відповіді DataForSEO — обидві форми items.

    `keyword_ideas` кладе термін просто в `items[].keyword`; `related_keywords`
    загортає його в `items[].keyword_data.keyword`. Читання лише другої форми
    давало нуль термінів навіть на успішній відповіді `related_keywords` —
    тобто одного виправлення поля запиту було б замало.

    NB: у `related_keywords` кожен item несе ще й вкладений список
    `items[].related_keywords` (сусідні терміни того ж вузла). Це додаткова
    безкоштовна семантика, але вона СВІДОМО не збирається: вона роздула б пул
    у кілька разів, а разом із ним і кошторис заміру нижче за течією. Якщо
    колись знадобиться — це окреме рішення з перерахунком бюджету, не мовчазне
    розширення.
    """
    found = []
    for task in raw.get("tasks") or []:
        for result in task.get("result") or []:
            for item in result.get("items") or []:
                kw = item.get("keyword") or (item.get("keyword_data") or {}).get("keyword")
                if kw:
                    found.append(kw)
    return found


def expand_seeds(client, seeds: list, location: int, lang: str, guard, out_dir: str = None) -> list:
    """Розширює seed-слова через Keyword Ideas та Related Keywords, дедупує результат.

    Args:
        client: DFSClient з методом post(endpoint, payload)
        seeds: список seed-слів для розширення
        location: код геолокації для запиту
        lang: код мови для запиту
        guard: BudgetGuard для перевірки витрат
        out_dir: опційна тека прогону — сира відповідь КОЖНОГО виклику (не лише
            фінальний дедуплікований список) лягає в `<out_dir>/raw/` одразу після
            `post`, до розбору. Інакше падіння на N-му seed із M губить N-1 уже
            оплачених відповідей безслідно.

    Returns:
        Дедубльовані розширені ключові слова

    Raises:
        BudgetExceeded: якщо перевищена стеля бюджету
    """
    collected = []
    for endpoint in (IDEAS, RELATED):
        tag = _endpoint_tag(endpoint)
        for i, seed in enumerate(seeds):
            cost = estimate([(endpoint, EXPECTED_RESULTS)])
            guard.check(cost)  # гейт ДО виклику, не після
            payload = [_seed_payload(endpoint, seed, location, lang)]
            try:
                raw = client.post(endpoint, payload)
            except DFSError as err:
                # Тіло впалої відповіді лягає на диск ПЕРЕД тим, як помилка
                # піде нагору: саме в ньому написано, чому задача впала.
                save_raw(out_dir, f"{tag}-{i}-FAILED", err.body or {})
                raise
            save_raw(out_dir, f"{tag}-{i}", raw)
            guard.record(raw.get("cost", cost))
            collected.extend(_extract(raw))
    return dedupe(collected)
