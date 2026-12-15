import json
import pathlib

import pytest
from sdm.classify import split_brand, attach_intent, cluster_by_tokens, assert_single_language

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def test_brand_queries_go_to_a_separate_basket():
    rows = [{"keyword": "vize randevu"}, {"keyword": "brand alfa randevu"}, {"keyword": "brandbeta yorum"}]
    market, brand = split_brand(rows, brands=["brand alfa", "brandbeta"])
    assert [r["keyword"] for r in market] == ["vize randevu"]
    assert [r["keyword"] for r in brand] == ["brand alfa randevu", "brandbeta yorum"]


def test_brand_match_is_substring_not_exact():
    rows = [{"keyword": "brandalfa randevu ucreti"}]
    _, brand = split_brand(rows, brands=["brandalfa"])
    assert len(brand) == 1


def test_intent_is_attached_per_keyword():
    rows = [{"keyword": "vize randevu"}, {"keyword": "schengen vizesi"}]
    intent_raw = {"tasks": [{"result": [{"items": [
        {"keyword": "vize randevu", "keyword_intent": {"label": "transactional"}},
        {"keyword": "schengen vizesi", "keyword_intent": {"label": "informational"}},
    ]}]}]}
    out = {r["keyword"]: r["intent"] for r in attach_intent(rows, intent_raw)}
    assert out["vize randevu"] == "transactional"
    assert out["schengen vizesi"] == "informational"


def test_missing_intent_is_none_not_guessed():
    rows = [{"keyword": "vize itiraz"}]
    out = attach_intent(rows, {"tasks": []})
    assert out[0]["intent"] is None


def test_attach_intent_on_live_search_intent_response():
    """Фікс-раунд 2: фіксує, що ми читаємо РЕАЛЬНУ структуру відповіді
    dataforseo_labs/google/search_intent/live (tests/fixtures/tr_search_intent.json,
    живий виклик 08.2026), а не вигадану. schengen vizesi — найбільший обсяг
    у пулі (74000) і при цьому суто інформаційний намір: без цієї колонки
    найбільше число в таблиці виглядало б головним болем ринку, а не увагою."""
    intent_raw = json.loads((FIXTURES / "tr_search_intent.json").read_text())
    rows = [
        {"keyword": "vize randevu"},
        {"keyword": "vize reddi"},
        {"keyword": "schengen vizesi"},
    ]
    out = {r["keyword"]: r["intent"] for r in attach_intent(rows, intent_raw)}
    assert out["vize randevu"] == "transactional"
    assert out["vize reddi"] == "informational"
    assert out["schengen vizesi"] == "informational"


def test_cluster_groups_by_leading_token():
    """Групування чорнове — за першим значущим токеном. Усі три ключі
    починаються з 'vize', тож вони й мають лягти в один бакет."""
    rows = [
        {"keyword": "vize randevu"},
        {"keyword": "vize randevu alma"},
        {"keyword": "vize reddi"},
        {"keyword": "schengen vizesi"},
    ]
    clusters = cluster_by_tokens(rows)
    assert len(clusters["vize"]) == 3
    assert len(clusters["schengen"]) == 1


def test_short_tokens_do_not_become_cluster_keys():
    """Токени <=2 символів шумні; такий рядок іде в '_інше', а не творить бакет."""
    clusters = cluster_by_tokens([{"keyword": "ne vize"}])
    assert "_інше" in clusters or "vize" in clusters
    assert "ne" not in clusters


def test_mixed_languages_are_refused():
    rows = [{"keyword": "k", "lang": "tr"}, {"keyword": "k2", "lang": "ru"}]
    with pytest.raises(ValueError, match="мов"):
        assert_single_language(rows)


def test_single_language_passes():
    assert_single_language([{"keyword": "k", "lang": "tr"}]) is None


def test_missing_lang_is_not_treated_as_a_language():
    assert_single_language([{"keyword": "k", "lang": "tr"}, {"keyword": "k2"}]) is None


def test_attach_intent_merges_several_chunk_responses():
    """Пул >1000 ключів міряється чанками — кожен чанк дає свою відповідь
    search_intent. Послідовне накладання по одній перетирало б intent рядків,
    яких у поточному чанку немає."""
    rows = [{"keyword": "a"}, {"keyword": "b"}]
    chunk1 = {"tasks": [{"result": [{"items": [
        {"keyword": "a", "keyword_intent": {"label": "transactional"}}]}]}]}
    chunk2 = {"tasks": [{"result": [{"items": [
        {"keyword": "b", "keyword_intent": {"label": "informational"}}]}]}]}
    out = {r["keyword"]: r["intent"] for r in attach_intent(rows, [chunk1, chunk2])}
    assert out == {"a": "transactional", "b": "informational"}
