import pytest
from sdm.expand import dedupe, expand_seeds, IDEAS, EXPECTED_RESULTS
from sdm.budget import BudgetGuard, BudgetExceeded, estimate


def test_dedupe_normalises_case_and_whitespace():
    assert dedupe(["Vize Randevu", "vize  randevu", "vize randevu "]) == ["vize randevu"]


def test_dedupe_keeps_first_seen_order():
    assert dedupe(["b", "a", "b", "c"]) == ["b", "a", "c"]


def test_dedupe_does_not_merge_different_keywords():
    assert dedupe(["vize randevu", "vize randevu alma"]) == ["vize randevu", "vize randevu alma"]


class FakeClient:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def post(self, endpoint, payload):
        self.calls.append((endpoint, payload))
        return {
            "tasks": [
                {
                    "result": [
                        {
                            "items": [{"keyword": k} for k in self.rows]
                        }
                    ]
                }
            ],
            "cost": 0.012,
        }


def test_expand_merges_sources_and_dedupes():
    client = FakeClient(["vize randevu", "Vize Randevu", "vize reddi"])
    out = expand_seeds(client, ["vize"], location=2792, lang="tr", guard=BudgetGuard(10))
    assert out == ["vize randevu", "vize reddi"]


def test_expand_stops_before_exceeding_ceiling():
    client = FakeClient(["k"])
    guard = BudgetGuard(ceiling=0.01)  # менше за один запит Labs
    with pytest.raises(BudgetExceeded):
        expand_seeds(client, ["vize"], location=2792, lang="tr", guard=guard)
    assert client.calls == [], "гейт має спрацювати ДО мережевого виклику"


def test_expand_without_out_dir_does_not_touch_disk(tmp_path):
    """out_dir опційний — старі виклики без нього не повинні змінитись."""
    client = FakeClient(["vize randevu"])
    out = expand_seeds(client, ["vize"], location=2792, lang="tr", guard=BudgetGuard(10))
    assert out == ["vize randevu"]
    assert not (tmp_path / "raw").exists()


def test_expand_saves_raw_response_of_each_call_before_dedupe(tmp_path):
    """Сира відповідь КОЖНОГО виклику (IDEAS × seed, RELATED × seed) лягає на диск
    одразу — не лише фінальний дедуплікований список."""
    client = FakeClient(["vize randevu", "Vize Randevu", "vize reddi"])
    out = expand_seeds(
        client, ["vize", "pasaport"], location=2792, lang="tr",
        guard=BudgetGuard(10), out_dir=str(tmp_path),
    )
    saved = sorted(p.name for p in (tmp_path / "raw").glob("*.json"))
    # 2 ендпоінти (ideas, related) × 2 seed = 4 виклики
    assert saved == [
        "keyword_ideas-0.json", "keyword_ideas-1.json",
        "related_keywords-0.json", "related_keywords-1.json",
    ]
    assert out == ["vize randevu", "vize reddi"]


def test_expand_keeps_partial_raw_when_budget_runs_out_mid_run(tmp_path):
    """Падіння на другому seed не має губити вже оплачену відповідь першого."""
    client = FakeClient(["k"])
    one_call_cost = estimate([(IDEAS, EXPECTED_RESULTS)])
    guard = BudgetGuard(ceiling=one_call_cost)  # вистачає рівно на перший виклик
    with pytest.raises(BudgetExceeded):
        expand_seeds(
            client, ["a", "b"], location=2792, lang="tr",
            guard=guard, out_dir=str(tmp_path),
        )
    saved = list((tmp_path / "raw").glob("*.json"))
    assert len(saved) == 1, "перший оплачений виклик має лишитись на диску"
    assert saved[0].name == "keyword_ideas-0.json"


# --- дві форми ендпоінтів розширення (живий прогін 08.2026) ---------------

import json, pathlib
from sdm.expand import RELATED, SEED_FIELD, _extract, _seed_payload

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
RELATED_RAW = json.loads((FIXTURES / "tr_related_keywords.json").read_text())


def test_related_keywords_gets_the_singular_seed_field():
    """`related_keywords` чекає `keyword` (однина, рядок), `keyword_ideas` —
    `keywords` (список). Півжиття обом слався список, і `related_keywords`
    відповідав `40501 Invalid Field: 'keyword'` при верхньому `20000 Ok`
    і `cost: 0` — тобто мовчки, безкоштовно й непомітно."""
    related = _seed_payload(RELATED, "vize randevu", 2792, "tr")
    ideas = _seed_payload(IDEAS, "vize randevu", 2792, "tr")

    assert related["keyword"] == "vize randevu", "рядок, не список"
    assert "keywords" not in related
    assert ideas["keywords"] == ["vize randevu"], "список, не рядок"
    assert "keyword" not in ideas
    assert SEED_FIELD[RELATED] != SEED_FIELD[IDEAS], "форми запитів різні — не уніфікувати"


def test_extract_reads_the_live_related_keywords_structure():
    """Тест, який ПАДАЄ на старому `_extract`.

    `related_keywords` кладе термін у `items[].keyword_data.keyword`, а не в
    `items[].keyword`. Тобто навіть із виправленим полем ЗАПИТУ старий екстрактор
    дістав би нуль термінів з успішної відповіді."""
    out = _extract(RELATED_RAW)
    assert out, "з успішної відповіді related_keywords має вийти непорожній список"
    assert len(out) == RELATED_RAW["tasks"][0]["result"][0]["items_count"] == 9
    assert "araç muayene randevu" in out
    assert "vize randevusu nasıl alınır" in out


def test_extract_still_reads_the_flat_keyword_ideas_structure():
    """Друга форма не має зламатись від підтримки першої."""
    flat = {"tasks": [{"result": [{"items": [{"keyword": "vize randevu"}]}]}]}
    assert _extract(flat) == ["vize randevu"]


def test_expand_seeds_harvests_terms_from_related_keywords(tmp_path):
    """Пункт 4 брифу: наскрізно через `expand_seeds`, а не лише через `_extract`.

    На старому коді цей прогін давав порожньо двічі: спершу запит падав
    (`keywords` замість `keyword`), а якби й не падав — екстрактор читав не те
    поле. Обидві половини поломки перевіряються тут разом."""
    class TwoFormClient:
        def __init__(self):
            self.payloads = []

        def post(self, endpoint, payload):
            self.payloads.append((endpoint, payload[0]))
            if endpoint == RELATED:
                return dict(RELATED_RAW, cost=0.01308)
            return {"tasks": [{"result": [{"items": [{"keyword": "vize randevu alma"}]}]}],
                    "cost": 0.012}

    client = TwoFormClient()
    out = expand_seeds(
        client, ["vize randevu"], location=2792, lang="tr",
        guard=BudgetGuard(10), out_dir=str(tmp_path),
    )
    assert "araç muayene randevu" in out, "терміни з related_keywords мають дійти до пулу"
    assert "vize randevu alma" in out, "терміни з keyword_ideas теж"
    assert len(out) > 1

    sent = {endpoint: body for endpoint, body in client.payloads}
    assert sent[RELATED]["keyword"] == "vize randevu"
    assert sent[IDEAS]["keywords"] == ["vize randevu"]


def test_expand_saves_the_body_of_a_failed_task_for_diagnosis(tmp_path):
    """Тіло впалої задачі лягає на диск ПЕРЕД тим, як помилка піде нагору:
    верхній рівень каже Ok, тож без цього файлу причина падіння невидима."""
    from sdm.client import DFSError

    class FailingClient:
        def post(self, endpoint, payload):
            raise DFSError("40501: Invalid Field: 'keyword'.", body={"tasks": [
                {"status_code": 40501, "status_message": "Invalid Field: 'keyword'."}
            ]})

    with pytest.raises(DFSError):
        expand_seeds(FailingClient(), ["vize"], location=2792, lang="tr",
                     guard=BudgetGuard(10), out_dir=str(tmp_path))
    saved = list((tmp_path / "raw").glob("*FAILED*.json"))
    assert saved, "тіло впалої відповіді має лишитись на диску"
    assert "40501" in saved[0].read_text()
