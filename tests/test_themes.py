import json, pathlib, pytest
from sdm.themes import load_themes, aggregate

TR_THEMES = load_themes(str(pathlib.Path(__file__).parent / "fixtures" / "themes_tr.json"))


def test_no_theme_file_means_no_themes_not_a_hidden_default():
    """без --themes карта порожня — жодної чужої ніші за замовчуванням."""
    assert load_themes(None) == []
    assert load_themes("") == []


def test_no_hardcoded_client_map_in_the_module():
    import sdm.themes as m
    assert not hasattr(m, "DEFAULT_THEMES"), "карта клієнта не має жити в коді тула"


def test_example_theme_file_keeps_its_six_themes():
    names = [name for name, _ in TR_THEMES]
    for expected in ["ЗАПИС", "ВАРТІСТЬ", "СТАТУС", "ДОКУМЕНТИ", "ВІДМОВА", "СТРОК"]:
        assert any(expected in n for n in names), f"немає теми {expected}"


def test_aggregate_with_empty_map_returns_nothing():
    rows = [{"keyword": "magnesium for sleep", "volume": 100, "intent": "commercial"}]
    assert aggregate(rows, []) == []


def test_aggregate_sums_volume_and_counts_queries():
    rows = [
        {"keyword": "vize randevu", "volume": 14800, "intent": "transactional"},
        {"keyword": "pasaport randevu", "volume": 135000, "intent": "transactional"},
        {"keyword": "vize ücreti", "volume": 8100, "intent": "commercial"},
    ]
    out = {t["theme"]: t for t in aggregate(rows, TR_THEMES)}
    randevu = next(v for k, v in out.items() if "ЗАПИС" in k)
    assert randevu["volume"] == 149800 and randevu["queries"] == 2


def test_dominant_intent_is_reported_with_share():
    rows = [
        {"keyword": "vize randevu", "volume": 100, "intent": "transactional"},
        {"keyword": "vize randevu al", "volume": 100, "intent": "transactional"},
        {"keyword": "randevu nedir", "volume": 100, "intent": "informational"},
    ]
    randevu = next(t for t in aggregate(rows, TR_THEMES) if "ЗАПИС" in t["theme"])
    assert randevu["intent"] == "transactional"
    assert randevu["intent_share"] == 66


def test_below_threshold_rows_do_not_inflate_volume():
    """volume=None не рахується як нуль і не ламає суму."""
    rows = [
        {"keyword": "vize randevu", "volume": 100, "intent": "transactional"},
        {"keyword": "vize dosyası", "volume": None, "intent": "informational"},
    ]
    out = aggregate(rows, TR_THEMES)
    doc = next((t for t in out if "ДОКУМЕНТИ" in t["theme"]), None)
    assert doc is not None and doc["volume"] == 0 and doc["below_threshold"] == 1


def test_custom_theme_file_is_loaded(tmp_path):
    p = tmp_path / "themes.json"
    p.write_text(json.dumps({"themes": [{"name": "МІЙ", "pattern": "xyz"}]}), encoding="utf-8")
    assert load_themes(str(p)) == [("МІЙ", "xyz")]


def test_rows_matching_nothing_go_to_a_named_bucket():
    rows = [{"keyword": "щось геть інше", "volume": 50, "intent": None}]
    out = {t["theme"] for t in aggregate(rows, TR_THEMES)}
    assert "інше" in " ".join(out).lower()
