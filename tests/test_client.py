import json, pathlib, pytest
from sdm.client import DFSClient, DFSError

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def test_post_returns_parsed_payload(monkeypatch):
    raw = (FIXTURES / "tr_search_volume.json").read_text()
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["auth"] = req.get_header("Authorization")

        class R:
            def read(self): return raw.encode()
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return R()

    monkeypatch.setattr("sdm.client.urlopen", fake_urlopen)
    client = DFSClient(auth="Zm9vOmJhcg==")
    out = client.post("keywords_data/google_ads/search_volume/live", [{"keywords": ["x"]}])

    assert out["status_code"] == 20000
    assert captured["url"].endswith("/v3/keywords_data/google_ads/search_volume/live")
    assert captured["auth"] == "Basic Zm9vOmJhcg=="


def test_post_raises_on_api_level_error(monkeypatch):
    def fake_urlopen(req, timeout=None):
        class R:
            def read(self): return json.dumps({"status_code": 40200, "status_message": "Payment Required"}).encode()
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return R()

    monkeypatch.setattr("sdm.client.urlopen", fake_urlopen)
    with pytest.raises(DFSError, match="40200"):
        DFSClient(auth="x").post("any/endpoint", [{}])


def test_dry_run_never_calls_network(monkeypatch):
    def explode(*a, **k):
        raise AssertionError("dry_run mode must not touch the network")

    monkeypatch.setattr("sdm.client.urlopen", explode)
    client = DFSClient(auth="x", dry_run=True)
    assert client.post("any/endpoint", [{}]) == {"status_code": 20000, "tasks": [], "cost": 0.0, "dry_run": True}


def _urlopen_returning(body):
    def fake_urlopen(req, timeout=None):
        class R:
            def read(self): return json.dumps(body).encode()
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return R()
    return fake_urlopen


# Форма живої відповіді 08.2026: верхній рівень каже Ok, задача всередині
# впала, result=None, cost=0. Саме так `related_keywords` півжиття «успішно»
# не повертав нічого.
TASK_LEVEL_FAILURE = {
    "status_code": 20000,
    "status_message": "Ok.",
    "cost": 0,
    "tasks_error": 1,
    "tasks": [{
        "id": "01010006-0000-0006-0000-aaaaaaaaaaa6",
        "status_code": 40501,
        "status_message": "Invalid Field: 'keyword'.",
        "cost": 0,
        "result": None,
    }],
}


def test_post_raises_on_task_level_error_despite_ok_at_the_top(monkeypatch):
    """C: клієнт був сліпий до помилок рівня ЗАДАЧІ.

    Верхній `status_code` = 20000 Ok, а `tasks[0].status_code` = 40501 — і
    старий клієнт віддавав це як повний успіх. Наслідок ширший за один
    ендпоінт: будь-який упалий чанк `measure` проходив би як успішний і мовчки
    зменшував пул, тобто всі наступні прогони були б недостовірні.

    Цей тест ПАДАЄ на старому клієнті (він перевіряв лише верхній рівень)."""
    monkeypatch.setattr("sdm.client.urlopen", _urlopen_returning(TASK_LEVEL_FAILURE))
    with pytest.raises(DFSError) as err:
        DFSClient(auth="x").post("dataforseo_labs/google/related_keywords/live", [{}])
    assert "40501" in str(err.value)
    assert "Invalid Field" in str(err.value)


def test_task_level_error_carries_the_body_for_diagnosis(monkeypatch):
    """Тіло впалої відповіді — найцінніший діагностичний артефакт: без нього
    причина падіння ніде не видима, бо верхній рівень каже Ok."""
    monkeypatch.setattr("sdm.client.urlopen", _urlopen_returning(TASK_LEVEL_FAILURE))
    with pytest.raises(DFSError) as err:
        DFSClient(auth="x").post("any/endpoint", [{}])
    assert err.value.body == TASK_LEVEL_FAILURE


def test_partial_task_failure_is_not_a_success(monkeypatch):
    """Одна успішна задача не робить відповідь успішною: 1 з 2 упала —
    це часткова втрата даних, а не успіх."""
    body = {
        "status_code": 20000, "status_message": "Ok.", "cost": 0.012,
        "tasks": [
            {"status_code": 20000, "status_message": "Ok.", "result": [{"items": []}]},
            {"status_code": 40501, "status_message": "Invalid Field: 'keyword'.", "result": None},
        ],
    }
    monkeypatch.setattr("sdm.client.urlopen", _urlopen_returning(body))
    with pytest.raises(DFSError, match="1 з 2"):
        DFSClient(auth="x").post("any/endpoint", [{}, {}])


def test_all_tasks_ok_still_passes(monkeypatch):
    """Перевірка не має ламати нормальний шлях."""
    body = {
        "status_code": 20000, "status_message": "Ok.", "cost": 0.09,
        "tasks": [{"status_code": 20000, "status_message": "Ok.", "result": [{"items": []}]}],
    }
    monkeypatch.setattr("sdm.client.urlopen", _urlopen_returning(body))
    assert DFSClient(auth="x").post("any/endpoint", [{}])["cost"] == 0.09
