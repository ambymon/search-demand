"""Прогін через `suggest` замість `expand`→`measure` (пілот 12.2026).

Пілот показав: `keyword_suggestions` віддає хвіст, що містить фразу (100% у темі), і вже несе
обсяг, 12-міс. ряд, CPC і bid — ідентичні `search_volume` майже в усіх рядках. Тому `measure --from-suggest`
бере рядки з сирих відповідей `suggest`, а живий intent доплачується лише вище порога обсягу.
"""
import json
import pathlib
import shutil

import pytest

from sdm.cli import main
from sdm.normalize import parse_search_volume, parse_suggestions
from sdm.themes import aggregate
from sdm.verify import check_hard

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
SUGGEST = json.loads((FIXTURES / "us_keyword_suggestions.json").read_text())
SUGGESTIONS_EP = "dataforseo_labs/google/keyword_suggestions/live"
INTENT_EP = "dataforseo_labs/google/search_intent/live"
VOLUME_EP = "keywords_data/google_ads/search_volume/live"


def _run_dir(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / "us_keyword_suggestions.json", raw / "suggest-urolithin.json")
    return tmp_path


# --- normalize ---------------------------------------------------------------

def test_parse_suggestions_gives_measure_shaped_rows():
    rows = {r["keyword"]: r for r in parse_suggestions(SUGGEST)}
    r = rows["urolithin a"]
    assert r["volume"] == 40500 and r["cpc"] == 5.79
    assert r["bid_low"] is not None and r["bid_high"] is not None
    assert r["months_measured"] == 12 and len(r["series"]) == 12
    assert r["labs_intent"] == "informational"
    assert r["geo"] == 2840 and r["lang"] == "en" and r["source_family"] == "google"


def test_parse_suggestions_keeps_null_volume_as_below_threshold_not_zero():
    r = {x["keyword"]: x for x in parse_suggestions(SUGGEST)}["urolithin a for dogs"]
    assert r["volume"] is None and r["below_threshold"] is True and r["series"] == ()


def test_parse_search_volume_also_carries_series():
    raw = {"tasks": [{"result": [{"keyword": "x", "search_volume": 10, "monthly_searches": [
        {"year": 2026, "month": 2, "search_volume": 5}, {"year": 2026, "month": 1, "search_volume": 7}]}]}]}
    assert parse_search_volume(raw)[0]["series"] == ((2026, 1, 7), (2026, 2, 5))


# --- themes: склеєні варіанти Keyword Planner --------------------------------

def test_theme_counts_glued_variants_once():
    rows = parse_suggestions(SUGGEST)
    t = {x["theme"]: x for x in aggregate(rows, [("Urolithin A", "urolithin")])}["Urolithin A"]
    # 40500 (urolithin a = urolithin-a) + 22200 (supplement = supplements), dogs = null
    assert t["volume"] == 62700
    assert t["glued"] == 2
    assert t["queries"] == 5 and t["below_threshold"] == 1


def test_rows_without_series_are_never_glued():
    rows = [{"keyword": "a x", "volume": 100}, {"keyword": "b x", "volume": 100}]
    t = aggregate(rows, [("X", "x")])[0]
    assert t["volume"] == 200 and t["glued"] == 0


# --- suggest: пакет фраз -----------------------------------------------------

def test_suggest_cells_file_calls_each_cell_with_limit_and_writes_list(tmp_path, monkeypatch, capsys):
    cells = tmp_path / "cells.txt"
    cells.write_text("urolithin\nfisetin\n", encoding="utf-8")
    payloads = []

    def fake_post(self, endpoint, payload):
        payloads.append((endpoint, payload[0]))
        return SUGGEST

    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", fake_post)
    rc = main(["suggest", "--cells-file", str(cells), "--limit", "300",
               "--geo", "US", "--lang", "en", "--out", str(tmp_path)])
    assert rc == 0
    assert [p["keyword"] for _, p in payloads] == ["urolithin", "fisetin"]
    assert all(e == SUGGESTIONS_EP and p["limit"] == 300 for e, p in payloads)
    assert (tmp_path / "raw" / "suggest-urolithin.json").exists()
    assert (tmp_path / "raw" / "suggest-fisetin.json").exists()
    listed = (tmp_path / "suggested.txt").read_text().splitlines()
    assert len(listed) == 5 and len(set(listed)) == 5  # дедуп між фразами


def test_suggest_budget_gate_fires_before_the_call(tmp_path, monkeypatch):
    from sdm.budget import BudgetExceeded
    called = []
    monkeypatch.setattr("sdm.cli.DEFAULT_CEILING", 0.1)
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: called.append(e) or SUGGEST)
    with pytest.raises(BudgetExceeded):
        main(["suggest", "--cell", "urolithin", "--limit", "1000", "--geo", "US", "--lang", "en"])
    assert called == []


# --- measure --from-suggest --------------------------------------------------

def test_measure_from_suggest_does_not_buy_volume_again(tmp_path, monkeypatch, capsys):
    d = _run_dir(tmp_path)
    calls = []
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: calls.append(e) or {})
    rc = main(["measure", "--from-suggest", "--no-intent", "--geo", "US", "--lang", "en",
               "--relevance", "urolithin", "--out", str(d)])
    out = capsys.readouterr().out
    assert rc == 0 and calls == []
    assert "urolithin a supplement" in out
    assert "2025-11…2026-10" in out or "міс" in out
    assert json.loads((d / "raw" / "relevance-report.json").read_text())["total"] == 5


def test_measure_from_suggest_buys_live_intent_only_above_min_volume(tmp_path, monkeypatch, capsys):
    d = _run_dir(tmp_path)
    seen = []

    def fake_post(self, endpoint, payload):
        seen.append((endpoint, payload[0]["keywords"]))
        return {"tasks": [{"result": [{"items": [
            {"keyword": k, "keyword_intent": {"label": "commercial"}} for k in payload[0]["keywords"]]}]}]}

    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", fake_post)
    rc = main(["measure", "--from-suggest", "--intent-min-volume", "30000", "--geo", "US",
               "--lang", "en", "--relevance", "urolithin", "--out", str(d)])
    assert rc == 0
    assert [e for e, _ in seen] == [INTENT_EP]
    assert sorted(seen[0][1]) == ["urolithin a", "urolithin-a"]


def test_measure_from_suggest_without_raw_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    with pytest.raises(SystemExit, match="suggest"):
        main(["measure", "--from-suggest", "--no-intent", "--geo", "US", "--lang", "en",
              "--out", str(tmp_path)])


# --- spyfu: фільтр ключів ----------------------------------------------------

def test_spyfu_paid_passes_include_and_exclude_terms(monkeypatch, capsys):
    seen = {}

    def fake_call(kind, domain, rows, country="US", extra=None, runner=None):
        seen.update(kind=kind, country=country, extra=extra)
        return {"results": [], "totalMatchingResults": 0}

    monkeypatch.setattr("sdm.spyfu.call", fake_call)
    rc = main(["spyfu", "paid", "--domain", "brand-d.example", "--rows", "5", "--country", "CA",
               "--include", "supplement", "--exclude", "sephora"])
    assert rc == 0
    assert seen["country"] == "CA"
    assert seen["extra"] == {"includeTerms": "supplement", "excludeTerms": "sephora"}


# --- cost і verify -----------------------------------------------------------

def test_cost_for_a_suggest_run(capsys, monkeypatch):
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    rc = main(["cost", "--cells", "10", "--limit", "1000", "--intent-pool", "5000", "--geo", "US"])
    out = capsys.readouterr().out
    # 10 × (0.012 + 0.00012×1000) + 5 чанків × (0.012 + 0.00012×1000)
    assert rc == 0 and "$1.98" in out


def test_verify_accepts_suggest_raw_as_the_measurement(tmp_path):
    d = _run_dir(tmp_path)
    res = {c["id"]: c for c in check_hard(str(d))}
    assert res["measure"]["ok"] is True
    # нижче-пороговий термін із suggest видно перевірці Trends (не «термінів немає»)
    assert "1 термін" in res["trend_covers_nulls"]["detail"] or "з 1" in res["trend_covers_nulls"]["detail"]


# --- фінальний рев'ю: I4, I5, I6 + --min-volume ------------------------------

def _fake_suggest(seen):
    def fake_post(self, endpoint, payload):
        seen.append(payload[0])
        raw = json.loads(json.dumps(SUGGEST))
        raw["tasks"][0]["data"] = dict(raw["tasks"][0]["data"], keyword=payload[0]["keyword"], limit=payload[0]["limit"])
        return raw
    return fake_post


def test_cells_differing_only_by_hyphen_get_separate_raw_files(tmp_path, monkeypatch):
    """I4: «bpc 157» і «bpc-157» давали одне ім'я файлу — оплачена відповідь перезаписувалась."""
    cells = tmp_path / "cells.txt"; cells.write_text("bpc 157\nbpc-157\n")
    seen = []
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", _fake_suggest(seen))
    main(["suggest", "--cells-file", str(cells), "--limit", "50", "--geo", "US", "--lang", "en", "--out", str(tmp_path)])
    files = sorted((tmp_path / "raw").glob("suggest-*.json"))
    assert len(files) == 2
    assert {json.loads(f.read_text())["tasks"][0]["data"]["keyword"] for f in files} == {"bpc 157", "bpc-157"}


def test_suggest_reuses_already_paid_response(tmp_path, monkeypatch):
    """I5: повторний запуск після падіння не купує вдруге фразу, чия відповідь уже в raw/."""
    seen = []
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", _fake_suggest(seen))
    args = ["suggest", "--cell", "urolithin", "--limit", "50", "--geo", "US", "--lang", "en", "--out", str(tmp_path)]
    main(args); main(args)
    assert len(seen) == 1


def test_run_dir_ceiling_is_cumulative_across_invocations(tmp_path, monkeypatch):
    """I5: стеля тримається на теку прогону, а не на один виклик."""
    from sdm.budget import BudgetExceeded
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "spend.json").write_text(json.dumps({"total": 39.95}))
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", _fake_suggest([]))
    with pytest.raises(BudgetExceeded):
        main(["suggest", "--cell", "urolithin", "--limit", "1000", "--geo", "US", "--lang", "en", "--out", str(tmp_path)])


def test_spend_is_recorded_in_run_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", _fake_suggest([]))
    main(["suggest", "--cell", "urolithin", "--limit", "50", "--geo", "US", "--lang", "en", "--out", str(tmp_path)])
    assert json.loads((tmp_path / "raw" / "spend.json").read_text())["total"] > 0


def test_measure_from_suggest_refuses_other_geo(tmp_path, monkeypatch):
    """I6: US-відповіді під підписом CA — тиха помилка гео."""
    d = _run_dir(tmp_path)
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    with pytest.raises(SystemExit, match="гео"):
        main(["measure", "--from-suggest", "--no-intent", "--geo", "CA", "--lang", "en", "--out", str(d)])


def test_min_volume_is_sent_as_labs_filter(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", _fake_suggest(seen))
    main(["suggest", "--cell", "urolithin", "--limit", "500", "--min-volume", "100", "--geo", "US", "--lang", "en"])
    assert seen[0]["filters"] == ["keyword_info.search_volume", ">=", 100]
