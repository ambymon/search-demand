"""HTTP-клієнт DataForSEO. Ніколи не друкує креди й не кладе їх у URL."""
import json
from urllib.request import Request, urlopen

BASE_URL = "https://api.dataforseo.com/v3"
TIMEOUT = 180

# Жорсткий ліміт API: не більше 1000 ключів в одному запиті
# (`search_volume`, `search_intent`). Пул більший за це не «обрізається»
# мовчки — він ріжеться на чанки й оплачується поштучно (`chunked`).
MAX_KEYWORDS_PER_REQUEST = 1000


def chunked(items: list, size: int = MAX_KEYWORDS_PER_REQUEST) -> list:
    """Ріже список на чанки по `size`. Порожній вхід дає порожній список чанків."""
    if size < 1:
        raise ValueError("розмір чанка має бути >= 1")
    return [items[i:i + size] for i in range(0, len(items), size)]


OK = 20000


class DFSError(Exception):
    """Помилка виклику. `body` несе сиру відповідь, якщо вона встигла прийти.

    Тіло чіпляється саме тому, що впала задача — це найцінніший діагностичний
    артефакт: верхній рівень при цьому каже `20000 Ok`, і без збереженого тіла
    причина падіння («Invalid Field: keyword») ніде не видима.
    """

    def __init__(self, message: str, body: dict = None):
        super().__init__(message)
        self.body = body


class DFSClient:
    def __init__(self, auth: str, dry_run: bool = False):
        self._auth = auth
        self.dry_run = dry_run

    def get(self, endpoint: str) -> dict:
        """GET-виклик для довідкових ендпоінтів (`appendix/user_data` — лише GET:
        POST на нього віддає 404, живий прогін 08.2026)."""
        if self.dry_run:
            return {"status_code": 20000, "tasks": [], "cost": 0.0, "dry_run": True}

        req = Request(
            f"{BASE_URL}/{endpoint}",
            headers={"Authorization": f"Basic {self._auth}"},
            method="GET",
        )
        with urlopen(req, timeout=TIMEOUT) as resp:
            body = json.loads(resp.read().decode())
        if body.get("status_code") != OK:
            raise DFSError(
                f"{body.get('status_code')}: {body.get('status_message')}", body=body
            )
        return body

    def post(self, endpoint: str, payload: list) -> dict:
        if self.dry_run:
            return {"status_code": 20000, "tasks": [], "cost": 0.0, "dry_run": True}

        req = Request(
            f"{BASE_URL}/{endpoint}",
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": f"Basic {self._auth}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urlopen(req, timeout=TIMEOUT) as resp:
            body = json.loads(resp.read().decode())

        if body.get("status_code") != OK:
            raise DFSError(
                f"{body.get('status_code')}: {body.get('status_message')}", body=body
            )

        # Статус рівня ЗАДАЧІ — окремий від верхнього, і саме він каже правду.
        # Живий прогін 08.2026: `related_keywords` віддав верхній `20000 Ok`
        # при `tasks[0].status_code = 40501 Invalid Field: 'keyword'`, `result:
        # null`, `cost: 0`. Половина розширення не працювала ніколи — і це не
        # помітили ні по грошах ($0), ні по тестах (фікстури писались під ту
        # форму, яку код і надсилав). Перевірка лише верхнього рівня означає,
        # що будь-який упалий чанк `measure` пройде як успішний і МОВЧКИ
        # зменшить пул — недостовірність усіх наступних прогонів, не лише цього.
        tasks = body.get("tasks") or []
        failed = [t for t in tasks if t.get("status_code") != OK]
        if failed:
            detail = "; ".join(
                f"{t.get('status_code')}: {t.get('status_message')}" for t in failed
            )
            raise DFSError(
                f"{endpoint}: впало задач {len(failed)} з {len(tasks)} — {detail}. "
                "Верхній рівень відповіді при цьому 20000 Ok, тому мовчазний "
                "успіх тут = тихо втрачені дані.",
                body=body,
            )
        return body

    def __repr__(self):
        return f"DFSClient(dry_run={self.dry_run})"
