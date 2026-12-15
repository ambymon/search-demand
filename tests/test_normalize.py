import json, pathlib
from sdm.normalize import parse_search_volume, sort_by_volume

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
RAW = json.loads((FIXTURES / "tr_search_volume.json").read_text())


def test_null_volume_is_marked_below_threshold_not_zero():
    """vize reddedildi повертає null. Це 'нижче порога виміру', НЕ нуль."""
    rows = {r["keyword"]: r for r in parse_search_volume(RAW)}
    row = rows["vize reddedildi"]
    assert row["volume"] is None
    assert row["below_threshold"] is True


def test_real_zero_is_not_below_threshold():
    raw = {"tasks": [{"result": [
        {"keyword": "k", "search_volume": 0, "location_code": 1, "language_code": "tr", "monthly_searches": []}
    ]}]}
    row = parse_search_volume(raw)[0]
    assert row["volume"] == 0
    assert row["below_threshold"] is False


def test_history_length_is_measured_not_assumed():
    """Живий виклик віддав 11 точок, не 12. Код не має припускати рік."""
    rows = {r["keyword"]: r for r in parse_search_volume(RAW)}
    assert rows["vize randevu"]["months_measured"] == 11


def test_every_row_carries_source_family():
    assert all(r["source_family"] == "google" for r in parse_search_volume(RAW))


def test_known_volumes_from_live_call():
    rows = {r["keyword"]: r["volume"] for r in parse_search_volume(RAW)}
    assert rows["schengen vizesi"] == 74000
    assert rows["vize randevu"] == 14800
    assert rows["vize reddi"] == 170


def test_sort_by_volume_keeps_null_distinct_from_zero():
    """Сортування розрізняє реальний нуль від null: 100, 0, None за спаданням."""
    rows = [
        {"keyword": "a", "volume": None, "below_threshold": True},
        {"keyword": "b", "volume": 0, "below_threshold": False},
        {"keyword": "c", "volume": 100, "below_threshold": False},
    ]
    sorted_rows = sort_by_volume(rows)
    keywords = [r["keyword"] for r in sorted_rows]
    assert keywords == ["c", "b", "a"], f"Expected [c, b, a], got {keywords}"


def test_metadata_fields_from_live_call():
    """Перевірка що competition, cpc, geo, lang читаються із правильних ключів."""
    rows = {r["keyword"]: r for r in parse_search_volume(RAW)}
    row = rows["vize randevu"]
    assert row["geo"] == 2792
    assert row["lang"] == "tr"
    assert row["competition"] == "LOW"
    assert row["cpc"] == 0.52


def test_measurement_window_is_read_from_the_data_not_assumed():
    """I-5: вікно плаває між прогонами того самого дня (11 міс,
    2025-08…2026-07 і 2025-07…2026-06) — воно вимірюється, а не припускається."""
    from sdm.normalize import measurement_window

    first, last, months = measurement_window(parse_search_volume(RAW))
    assert (first, last) == ("2025-08", "2026-06")
    assert months == 11


def test_measurement_window_is_unknown_when_no_history_came_back():
    """Весь пул нижче порога → жодного monthly_searches → вікно чесно невідоме,
    а не вигадане «12 міс»."""
    from sdm.normalize import measurement_window

    rows = parse_search_volume({"tasks": [{"result": [
        {"keyword": "k", "search_volume": None, "monthly_searches": []}
    ]}]})
    assert measurement_window(rows) == (None, None, 0)
