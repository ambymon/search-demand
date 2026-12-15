import json
import pathlib
import re

import pytest

from sdm.cli import main

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def test_cost_command_prints_estimate_without_network(capsys, monkeypatch):
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    rc = main(["cost", "--seeds", "3", "--geo", "Turkey"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "$" in out


def test_cost_accounts_for_both_expand_endpoints(capsys, monkeypatch):
    """Фікс-раунд 3: expand_seeds б'є по ДВОХ ендпоінтах на кожен seed
    (keyword_ideas і related_keywords) — cmd_cost мав рахувати лише один,
    занижуючи кошторис приблизно вдвічі. Порівняння з "гіпотезою одного
    ендпоінта" саме по собі занадто слабке — стара (баглива) реалізація теж
    рахувала цю суму ПЛЮС search_volume/search_intent і легко проходила б таке
    порівняння. Тому звіряємось з ТОЧНОЮ реконструкцією старої формули
    (IDEAS-only × seeds + ті самі плоскі додавання) — новий кошторис має бути
    строго більшим за неї, а сам за правильною формулою (IDEAS+RELATED) —
    збігатись."""
    from sdm.budget import estimate as budget_estimate
    from sdm.cli import SEARCH_VOLUME, SEARCH_INTENT
    from sdm.expand import IDEAS, RELATED, EXPECTED_RESULTS

    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    rc = main(["cost", "--seeds", "3", "--geo", "Turkey"])
    out = capsys.readouterr().out
    assert rc == 0

    printed = float(re.search(r"\$(\d+\.\d+)", out).group(1))
    flat = [(SEARCH_VOLUME, 0), (SEARCH_INTENT, EXPECTED_RESULTS)]

    old_buggy_formula = budget_estimate([(IDEAS, EXPECTED_RESULTS)] * 3 + flat)
    correct_formula = budget_estimate(
        [(e, EXPECTED_RESULTS) for e in (IDEAS, RELATED) for _ in range(3)] + flat
    )

    assert printed == pytest.approx(correct_formula, abs=0.005)
    assert printed > old_buggy_formula, (
        "кошторис має враховувати keyword_ideas І related_keywords на кожен seed, "
        "не лише один ендпоінт — інакше він точно збігається зі старою (заниженою) формулою"
    )


def test_cost_prints_ceiling_for_the_requested_phase(capsys, monkeypatch):
    """Фаза A має стелю $3, фаза B — $40; друковане число мусить відповідати
    фазі, яку реально оцінюють, інакше «$2 зі стелі $40» ховає те, що гейт
    фази A ($3) цей самий прогін зупинить."""
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")

    rc_a = main(["cost", "--seeds", "1", "--geo", "Turkey", "--phase", "a"])
    out_a = capsys.readouterr().out
    assert rc_a == 0
    assert "$3" in out_a

    rc_b = main(["cost", "--seeds", "1", "--geo", "Turkey", "--phase", "b"])
    out_b = capsys.readouterr().out
    assert rc_b == 0
    assert "$40" in out_b


def test_cost_warns_when_estimate_exceeds_phase_ceiling(capsys, monkeypatch):
    """Оператор має дізнатись ДО виклику, що гейт зупинить прогін, а не
    відкрити це посеред нього. --seeds 20 у фазі A з обома ендпоінтами
    розширення напевно перевищує стелю $3."""
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    rc = main(["cost", "--seeds", "20", "--geo", "Turkey", "--phase", "a"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "перевищує" in out


def test_measure_writes_raw_response_to_run_dir(tmp_path, monkeypatch):
    raw = json.loads((FIXTURES / "tr_search_volume.json").read_text())
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: raw)
    rc = main([
        "measure", "--keywords", "vize randevu,vize reddi",
        "--geo", "Turkey", "--lang", "tr", "--out", str(tmp_path),
    ])
    assert rc == 0
    saved = list(tmp_path.glob("raw/*.json"))
    assert saved, "сирі відповіді мають лягати на диск одразу, не лише в памʼять"


def test_doctor_reports_balance_without_printing_credentials(capsys, monkeypatch):
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "SUPERSECRET")
    # doctor ходить GET-ом: POST на appendix/user_data віддає 404 (живий прогін 08.2026)
    monkeypatch.setattr(
        "sdm.cli.DFSClient.get",
        lambda self, e: {"tasks": [{"result": [{"money": {"balance": 12.34}}]}]},
    )
    rc = main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "12.34" in out
    assert "SUPERSECRET" not in out


def test_measure_refuses_mixed_language_pool(capsys, monkeypatch):
    """Мовний гейт (assert_single_language) не з'єднаний із cmd_measure сам по собі —
    його треба викликати руками одразу після parse_search_volume. Змішаний пул
    (два lang в одній таблиці) має падати помилкою, а не друкувати підсумок, що не
    належить жодному ринку."""
    raw = {
        "tasks": [{"result": [
            {
                "keyword": "vize randevu", "search_volume": 100,
                "language_code": "tr", "location_code": 2792, "monthly_searches": [],
            },
            {
                "keyword": "виза встреча", "search_volume": 50,
                "language_code": "ru", "location_code": 2792, "monthly_searches": [],
            },
        ]}]
    }
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: raw)
    with pytest.raises(ValueError, match="мов"):
        main([
            "measure", "--keywords", "vize randevu,виза встреча",
            "--geo", "Turkey", "--lang", "tr",
        ])
    out = capsys.readouterr().out
    assert "vize randevu" not in out, "падіння мало статись ДО друку таблиці"


def test_average_interest_matches_live_response():
    """Фікс-раунд 1, Знахідка 1: старий `_average_interest` читав неіснуючі поля
    (`series.get("keyword")`/`series.get("values")` на кожній точці `data`) і завжди
    повертав нулі. Реальна відповідь зіставляє значення з `item["keywords"]`
    позиційно через `data[].values`. Живий виклик 08.2026 дав перерахунок
    [68.04, 51.96] (округлене `averages` = [68, 52])."""
    from sdm.cli import _average_interest

    raw = json.loads((FIXTURES / "tr_trends.json").read_text())
    out = _average_interest(raw, ["vize randevu", "schengen vizesi"])
    assert out["vize randevu"] == pytest.approx(68.04, abs=0.01)
    assert out["schengen vizesi"] == pytest.approx(51.96, abs=0.01)


def test_average_interest_excludes_none_values_per_position_not_as_zero():
    """None у values для конкретного терміну не має тягнути його середнє до нуля —
    просто виключається з рахунку саме для цього терміну, решта точок лишаються."""
    from sdm.cli import _average_interest

    raw = {"tasks": [{"result": [{"items": [{
        "keywords": ["a", "b"],
        "data": [
            {"missing_data": False, "values": [10, 20]},
            {"missing_data": False, "values": [None, 40]},
        ],
        "averages": [999, 999],
    }]}]}]}
    out = _average_interest(raw, ["a", "b"])
    assert out["a"] == pytest.approx(10.0)   # єдина не-None точка для "a"
    assert out["b"] == pytest.approx(30.0)   # (20+40)/2


def test_average_interest_missing_data_flag_does_not_zero_the_term():
    """missing_data=true — прапор неповноти вибірки Google, не 'значення відсутнє':
    точка все одно несе реальне число і має рахуватись нарівні з іншими."""
    from sdm.cli import _average_interest

    raw = {"tasks": [{"result": [{"items": [{
        "keywords": ["a"],
        "data": [
            {"missing_data": False, "values": [10]},
            {"missing_data": True, "values": [30]},
        ],
        "averages": [999],
    }]}]}]}
    out = _average_interest(raw, ["a"])
    assert out["a"] == pytest.approx(20.0)   # (10+30)/2, не 10/1 і не (10+0)/2


def test_average_interest_falls_back_to_averages_when_data_is_empty():
    from sdm.cli import _average_interest

    raw = {"tasks": [{"result": [{"items": [{
        "keywords": ["a", "b"], "data": [], "averages": [40, 30],
    }]}]}]}
    out = _average_interest(raw, ["a", "b"])
    assert out == {"a": 40.0, "b": 30.0}


def test_measure_attaches_intent_by_default(tmp_path, monkeypatch, capsys):
    """Знахідка 3: attach_intent був імпортований, але ніде не викликався. За
    замовчуванням cmd_measure має зробити другий виклик search_intent і показати
    intent колонкою."""
    volume_raw = json.loads((FIXTURES / "tr_search_volume.json").read_text())
    intent_raw = {"tasks": [{"result": [{"items": [
        {"keyword": "vize randevu", "keyword_intent": {"label": "transactional"}},
        {"keyword": "vize reddi", "keyword_intent": {"label": "informational"}},
    ]}]}]}
    calls = []

    def fake_post(self, endpoint, payload):
        calls.append(endpoint)
        return intent_raw if "search_intent" in endpoint else volume_raw

    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", fake_post)
    rc = main([
        "measure", "--keywords", "vize randevu,vize reddi",
        "--geo", "Turkey", "--lang", "tr", "--out", str(tmp_path),
    ])
    out = capsys.readouterr().out
    assert rc == 0
    assert "transactional" in out
    assert any("search_intent" in c for c in calls)
    assert (tmp_path / "raw" / "search_intent-0.json").exists()


def test_measure_no_intent_flag_skips_the_call(tmp_path, monkeypatch):
    volume_raw = json.loads((FIXTURES / "tr_search_volume.json").read_text())
    calls = []

    def fake_post(self, endpoint, payload):
        calls.append(endpoint)
        return volume_raw

    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", fake_post)
    rc = main([
        "measure", "--keywords", "vize randevu,vize reddi",
        "--geo", "Turkey", "--lang", "tr", "--no-intent",
    ])
    assert rc == 0
    assert calls == ["keywords_data/google_ads/search_volume/live"], (
        "--no-intent має пропустити виклик search_intent"
    )


# --- C-1: trend не фабрикує нуль там, де даних немає -------------------------

def test_average_interest_returns_none_for_a_term_without_any_data_point():
    """C-1: термін, якого немає у відповіді (або в якого всі values = None
    і averages = None), має дати None, а не 0.0. Нуль тут невідрізнимий від
    виміряного нуля й друкувався б як «0.00× якоря»."""
    from sdm.cli import _average_interest

    raw = {"tasks": [{"result": [{"items": [{
        "keywords": ["a", "b"],
        "data": [{"missing_data": False, "values": [10, None]}],
        "averages": [10, None],
    }]}]}]}
    out = _average_interest(raw, ["a", "b", "c"])
    assert out["a"] == pytest.approx(10.0)
    assert out["b"] is None, "усі values=None і averages=None → не виміряно, не нуль"
    assert out["c"] is None, "терміну немає у відповіді → не виміряно, не нуль"


def test_trend_prints_unmeasured_term_as_dash_not_zero_ratio(tmp_path, monkeypatch, capsys):
    """C-1 наскрізно: батч, де один термін має дані, а інший — ні. Термін без
    даних не має отримати нульове відношення до якоря."""
    raw = {"tasks": [{"result": [{"items": [{
        "keywords": ["vize randevu", "vize itiraz", "vize reddedildi"],
        "data": [{"missing_data": False, "values": [50, 25, None]}],
        "averages": [50, 25, None],
    }]}]}]}
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: raw)
    rc = main([
        "trend", "--keywords", "vize itiraz,vize reddedildi",
        "--anchor", "vize randevu", "--geo", "Turkey", "--lang", "tr",
        "--out", str(tmp_path),
    ])
    out = capsys.readouterr().out
    assert rc == 0
    assert "0.00× якоря" not in out, "невиміряний термін не має друкуватись як виміряний нуль"
    assert "vize reddedildi" in out and "не виміряно" in out
    assert "0.50× якоря" in out          # виміряний термін ранжується як і раніше
    assert "1.00× якоря" in out          # якір лишається у виводі явно


def test_trend_echoes_the_actual_date_from(tmp_path, monkeypatch, capsys):
    """I-5: вікно заміру плаває між прогонами — воно має бути у виводі,
    а не відновлюватись оператором з памʼяті."""
    raw = {"tasks": [{"result": [{"items": [{
        "keywords": ["a", "k1"], "data": [], "averages": [40, 20],
    }]}]}]}
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: raw)
    rc = main([
        "trend", "--keywords", "k1", "--anchor", "a", "--geo", "Turkey",
        "--lang", "tr", "--date-from", "2024-01-01", "--out", str(tmp_path),
    ])
    out = capsys.readouterr().out
    assert rc == 0
    assert "2024-01-01" in out


# --- C-2: expand → measure зшивається, замір чанкується ----------------------

def _volume_response(keywords):
    return {"tasks": [{"result": [
        {
            "keyword": k, "search_volume": 100, "language_code": "tr",
            "location_code": 2792,
            "monthly_searches": [
                {"year": 2025, "month": 8, "search_volume": 100},
                {"year": 2026, "month": 7, "search_volume": 100},
            ],
        } for k in keywords
    ]}], "cost": 0.09}


def test_measure_chunks_the_pool_by_the_api_limit(tmp_path, monkeypatch, capsys):
    """C-2: 1500 термінів = 2 запити search_volume (ліміт API — 1000 ключів),
    а не один мовчки обрізаний."""
    calls = []

    def fake_post(self, endpoint, payload):
        calls.append((endpoint, len(payload[0]["keywords"])))
        if "search_intent" in endpoint:
            return {"tasks": [], "cost": 0.012}
        return _volume_response(payload[0]["keywords"])

    pool = tmp_path / "pool.txt"
    pool.write_text("\n".join(f"kw{i}" for i in range(1500)), encoding="utf-8")
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", fake_post)
    rc = main([
        "measure", "--keywords-file", str(pool),
        "--geo", "Turkey", "--lang", "tr", "--out", str(tmp_path), "--no-intent",
    ])
    assert rc == 0
    volume_calls = [n for e, n in calls if "search_volume" in e]
    assert volume_calls == [1000, 500]
    assert (tmp_path / "raw" / "search_volume-0.json").exists()
    assert (tmp_path / "raw" / "search_volume-1.json").exists(), (
        "сира відповідь КОЖНОГО чанка зберігається окремо"
    )
    assert "1500 ключів у 2 чанк" in capsys.readouterr().out


def test_measure_budget_gate_fires_between_chunks(tmp_path, monkeypatch):
    """C-2: гейт бюджету перевіряється ПЕРЕД кожним чанком. Стеля, якої вистачає
    рівно на один запит, має зупинити прогін на другому — і залишити перший
    оплачений чанк на диску."""
    from sdm.budget import BudgetExceeded, estimate
    from sdm.cli import SEARCH_VOLUME

    calls = []

    def fake_post(self, endpoint, payload):
        calls.append(endpoint)
        return _volume_response(payload[0]["keywords"])

    pool = tmp_path / "pool.txt"
    pool.write_text("\n".join(f"kw{i}" for i in range(1500)), encoding="utf-8")
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", fake_post)
    monkeypatch.setattr("sdm.cli.PHASE_A_CEILING", estimate([(SEARCH_VOLUME, 0)]))

    with pytest.raises(BudgetExceeded):
        main([
            "measure", "--keywords-file", str(pool), "--phase", "a",
            "--geo", "Turkey", "--lang", "tr", "--out", str(tmp_path), "--no-intent",
        ])
    assert len(calls) == 1, "другий чанк має бути зупинений ДО мережевого виклику"
    assert (tmp_path / "raw" / "search_volume-0.json").exists(), (
        "вже оплачений перший чанк лишається на диску"
    )


def test_measure_reads_the_file_expand_writes(tmp_path, monkeypatch, capsys):
    """C-2: файл `expand --out` → `measure --keywords-file` — головний шлях тула."""
    calls = []

    def fake_post(self, endpoint, payload):
        calls.append(payload[0].get("keywords"))
        return _volume_response(payload[0]["keywords"])

    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", fake_post)
    monkeypatch.setattr(
        "sdm.cli.expand_seeds",
        lambda *a, **kw: ["vize randevu", "vize reddi", "vize itiraz"],
    )
    assert main(["expand", "--seeds", "vize", "--geo", "Turkey", "--lang", "tr",
                 "--out", str(tmp_path)]) == 0
    capsys.readouterr()

    written = tmp_path / "expanded.txt"
    assert written.exists(), "expand має віддати список, придатний як вхід measure"

    assert main(["measure", "--keywords-file", str(written), "--geo", "Turkey",
                 "--lang", "tr", "--no-intent"]) == 0
    assert calls[0] == ["vize randevu", "vize reddi", "vize itiraz"]


def test_measure_refuses_an_empty_pool(monkeypatch):
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    with pytest.raises(SystemExit):
        main(["measure", "--geo", "Turkey", "--lang", "tr"])


def test_cost_accounts_for_measure_chunking(capsys, monkeypatch):
    """C-2/4: кошторис заміру = ceil(N/1000) × $0.09, не один запит незалежно
    від розміру пулу."""
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    main(["cost", "--seeds", "0", "--pool", "1", "--geo", "Turkey"])
    small = float(re.search(r"\$(\d+\.\d+)", capsys.readouterr().out).group(1))
    main(["cost", "--seeds", "0", "--pool", "2500", "--geo", "Turkey"])
    out_big = capsys.readouterr().out
    big = float(re.search(r"\$(\d+\.\d+)", out_big).group(1))
    from sdm.budget import estimate as budget_estimate
    from sdm.cli import SEARCH_INTENT, SEARCH_VOLUME

    chunked_plan = budget_estimate(
        [(SEARCH_VOLUME, 0)] * 3 + [(SEARCH_INTENT, n) for n in (1000, 1000, 500)]
    )
    one_request_plan = budget_estimate([(SEARCH_VOLUME, 0), (SEARCH_INTENT, 2500)])
    assert big == pytest.approx(chunked_plan, abs=0.005)
    assert big > one_request_plan, (
        "пул на 2500 ключів = 3 чанки, тобто +2 запити search_volume і +2 search_intent; "
        "формула «один запит незалежно від пулу» дає менше"
    )
    assert small < big
    assert "3 чанк" in out_big


def test_cost_resolves_the_geo_before_printing_an_estimate(monkeypatch):
    """Кошторис для гео, на якому прогін потім упаде LocationNotFound,
    гірший за відсутній."""
    from sdm.locations import LocationNotFound

    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    with pytest.raises(LocationNotFound):
        main(["cost", "--seeds", "3", "--geo", "Атлантида"])


# --- I-1 / I-5 / I-6: кластери, вікно, бренд-кошик у виводі ------------------

def test_measure_groups_output_by_draft_clusters(tmp_path, monkeypatch, capsys):
    """I-1: cluster_by_tokens була недосяжна з CLI — задекларований вихід тула
    (напівфабрикат для скіла) нікуди не потрапляв."""
    raw = _volume_response(["vize randevu", "vize reddi", "schengen vizesi"])
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: raw)
    rc = main([
        "measure", "--keywords", "vize randevu,vize reddi,schengen vizesi",
        "--geo", "Turkey", "--lang", "tr", "--no-intent", "--out", str(tmp_path),
    ])
    out = capsys.readouterr().out
    assert rc == 0
    assert "кластер «vize»" in out
    assert "кластер «schengen»" in out
    assert "сума 200" in out, "сумарний обсяг кластера друкується поруч із заголовком"


def test_measure_no_cluster_flag_prints_a_flat_table(tmp_path, monkeypatch, capsys):
    raw = _volume_response(["vize randevu", "schengen vizesi"])
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: raw)
    rc = main([
        "measure", "--keywords", "vize randevu,schengen vizesi",
        "--geo", "Turkey", "--lang", "tr", "--no-intent", "--no-cluster",
    ])
    out = capsys.readouterr().out
    assert rc == 0
    assert "кластер" not in out
    assert "vize randevu" in out and "schengen vizesi" in out


def test_measure_prints_the_measurement_window_from_the_data(monkeypatch, capsys):
    """I-5: вікно плаває (11 міс, 2025-08…2026-07 і 2025-07…2026-06)
    і має читатись із даних, а не припускатись як «12 міс»."""
    raw = _volume_response(["vize randevu"])
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: raw)
    rc = main([
        "measure", "--keywords", "vize randevu",
        "--geo", "Turkey", "--lang", "tr", "--no-intent",
    ])
    out = capsys.readouterr().out
    assert rc == 0
    assert "2025-08…2026-07" in out


def test_measure_prints_the_brand_basket_as_a_list_not_a_counter(monkeypatch, capsys):
    """I-6: шаблон артефакту вимагає «запити зі split_brand окремим списком» —
    лічильник змушував оператора перевиводити пул руками."""
    raw = _volume_response(["vize randevu", "brandalfa randevu"])
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: raw)
    rc = main([
        "measure", "--keywords", "vize randevu,brandalfa randevu",
        "--geo", "Turkey", "--lang", "tr", "--brands", "brandalfa", "--no-intent",
    ])
    out = capsys.readouterr().out
    assert rc == 0
    brand_section = out.split("Бренд-кошик")[1]
    assert "brandalfa randevu" in brand_section


def test_measure_writes_the_relevance_report(tmp_path, monkeypatch, measure_stub):
    """Чекпойнт 4 verify спирається саме на цей файл."""
    measure_stub(monkeypatch, keywords=["vize randevu", "toki başvuru"])
    rc = main(["measure", "--keywords", "vize randevu,toki başvuru",
               "--geo", "Turkey", "--lang", "tr", "--relevance", "vize",
               "--out", str(tmp_path)])
    assert rc == 0
    report = json.loads((tmp_path / "raw" / "relevance-report.json").read_text())
    assert report["kept"] == 1 and report["dropped"] == 1
    assert report["filter_enabled"] is True


def test_measure_applies_stopwords_by_language(tmp_path, monkeypatch, measure_stub):
    measure_stub(monkeypatch, keywords=["vize randevu", "vize final hesaplama"])
    main(["measure", "--keywords", "vize randevu,vize final hesaplama",
          "--geo", "Turkey", "--lang", "tr", "--relevance", "vize", "--out", str(tmp_path)])
    report = json.loads((tmp_path / "raw" / "relevance-report.json").read_text())
    assert report["dropped_homonym"] == 1


def test_no_stopwords_flag_is_recorded_in_the_report(tmp_path, monkeypatch, measure_stub):
    measure_stub(monkeypatch, keywords=["vize final hesaplama"])
    main(["measure", "--keywords", "vize final hesaplama", "--geo", "Turkey",
          "--lang", "tr", "--no-stopwords", "--out", str(tmp_path)])
    report = json.loads((tmp_path / "raw" / "relevance-report.json").read_text())
    assert report["stopwords_enabled"] is False


def test_measure_json_carries_themes_and_window(tmp_path, monkeypatch, capsys, measure_stub):
    measure_stub(monkeypatch, keywords=["vize randevu"])
    main(["measure", "--keywords", "vize randevu", "--geo", "Turkey", "--lang", "tr",
          "--json", "--out", str(tmp_path)])
    payload = json.loads(capsys.readouterr().out)
    assert "themes" in payload and "window" in payload and "rows" in payload
    assert payload["rows"][0]["source_family"] == "google"


def test_cost_writes_cost_estimate_when_out_is_given(tmp_path, monkeypatch):
    """Чекпойнт 1 verify (estimate_first) спирається саме на цей файл."""
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    rc = main(["cost", "--seeds", "3", "--geo", "Turkey", "--out", str(tmp_path)])
    assert rc == 0
    payload = json.loads((tmp_path / "raw" / "cost-estimate.json").read_text())
    assert payload["geo"] == "Turkey" and "cost" in payload


def test_cost_stays_a_noop_without_out(monkeypatch, tmp_path):
    """Без --out `cost` не сміє писати НІКУДИ. Старий тест дивився в tmp_path,
    яку в команду не передавали, — зелений за будь-якої реалізації. Тому cwd
    переносимо в tmp_path: якщо ноуп зламається, файл ляже саме сюди."""
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.chdir(tmp_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    rc = main(["cost", "--seeds", "3", "--geo", "Turkey"])
    assert rc == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert not (tmp_path / "raw").exists()


def test_verify_command_prints_the_hard_soft_summary(tmp_path, monkeypatch, capsys):
    raw = tmp_path / "raw"; raw.mkdir()
    (raw / "search_volume-0.json").write_text("{}", encoding="utf-8")
    rc = main(["verify", str(tmp_path), "--runs", str(tmp_path / "nope.md")])
    out = capsys.readouterr().out
    assert rc == 1
    assert "ЖОРСТКІ" in out and "/11" in out


# --- п.3 рев'ю: дефолт --relevance -------------------------------------------

def test_default_relevance_takes_roots_from_the_saved_seeds(tmp_path, monkeypatch, measure_stub):
    """Дефолт бере корені з SEED'ів прогону (raw/expand.json), а не з перших
    рядків уже РОЗШИРЕНОГО пулу — інакше фільтр вносить у білий список рівно
    той шум, проти якого існує."""
    raw = tmp_path / "raw"; raw.mkdir(parents=True)
    (raw / "expand.json").write_text(
        json.dumps({"seeds": ["vize randevu"], "keywords": ["toki başvuru"]}),
        encoding="utf-8")
    measure_stub(monkeypatch, keywords=["toki başvuru", "vize randevu"])
    rc = main(["measure", "--keywords", "toki başvuru,vize randevu",
               "--geo", "Turkey", "--lang", "tr", "--out", str(tmp_path)])
    assert rc == 0
    report = json.loads((raw / "relevance-report.json").read_text())
    assert report["filter_enabled"] is True
    assert report["source"] == "seeds"
    assert "toki" not in report["patterns"] and "vize" in report["patterns"]
    assert report["kept"] == 1


def test_without_saved_seeds_the_filter_is_not_applied_silently(tmp_path, monkeypatch,
                                                                measure_stub, capsys):
    """Немає seed'ів — фільтр НЕ вмикається, і це гучно фіксується. Мовчазний
    фільтр по забрудненому пулу неприпустимий."""
    measure_stub(monkeypatch, keywords=["toki başvuru", "vize randevu"])
    rc = main(["measure", "--keywords", "toki başvuru,vize randevu",
               "--geo", "Turkey", "--lang", "tr", "--out", str(tmp_path)])
    assert rc == 0
    out = capsys.readouterr().out
    report = json.loads((tmp_path / "raw" / "relevance-report.json").read_text())
    assert report["filter_enabled"] is False
    assert report["source"] == "no-seeds"
    assert report["note"] and "--relevance" in report["note"]
    assert "--relevance" in out and report["kept"] == 2


def test_explicit_relevance_beats_the_saved_seeds(tmp_path, monkeypatch, measure_stub):
    raw = tmp_path / "raw"; raw.mkdir(parents=True)
    (raw / "expand.json").write_text(json.dumps({"seeds": ["toki başvuru"]}), encoding="utf-8")
    measure_stub(monkeypatch, keywords=["toki başvuru", "vize randevu"])
    main(["measure", "--keywords", "toki başvuru,vize randevu", "--geo", "Turkey",
          "--lang", "tr", "--relevance", "vize", "--out", str(tmp_path)])
    report = json.loads((raw / "relevance-report.json").read_text())
    assert report["source"] == "explicit" and report["patterns"] == ["vize"]
    assert report["kept"] == 1


def test_empty_relevance_string_disables_the_filter_explicitly(tmp_path, monkeypatch,
                                                               measure_stub, capsys):
    raw = tmp_path / "raw"; raw.mkdir(parents=True)
    (raw / "expand.json").write_text(json.dumps({"seeds": ["vize randevu"]}), encoding="utf-8")
    measure_stub(monkeypatch, keywords=["toki başvuru", "vize randevu"])
    main(["measure", "--keywords", "toki başvuru,vize randevu", "--geo", "Turkey",
          "--lang", "tr", "--relevance", "", "--out", str(tmp_path)])
    report = json.loads((raw / "relevance-report.json").read_text())
    assert report["filter_enabled"] is False
    assert report["source"] == "disabled"
    assert report["kept"] == 2
    assert "вимкнено явно" in capsys.readouterr().out


def test_relevance_line_is_printed_even_without_out(monkeypatch, measure_stub, capsys):
    """Без --out `save_raw` — тихий ноуп; тоді єдиний слід фільтра — stdout."""
    measure_stub(monkeypatch, keywords=["vize randevu"])
    main(["measure", "--keywords", "vize randevu", "--geo", "Turkey",
          "--lang", "tr", "--relevance", "vize"])
    assert "Фільтр релевантності" in capsys.readouterr().out


def test_expand_saves_the_seeds_next_to_the_expanded_pool(tmp_path, monkeypatch):
    """Дефолт --relevance читає саме це поле; без нього seed'и гинуть із сесією."""
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.expand_seeds",
                        lambda *a, **kw: ["toki başvuru", "vize randevu"])
    rc = main(["expand", "--seeds", "vize randevu, schengen vizesi",
               "--geo", "Turkey", "--lang", "tr", "--out", str(tmp_path)])
    assert rc == 0
    payload = json.loads((tmp_path / "raw" / "expand.json").read_text())
    assert payload["seeds"] == ["vize randevu", "schengen vizesi"]
    assert payload["keywords"] == ["toki başvuru", "vize randevu"]


# --- п.4 рев'ю: бренд відрізається ДО фільтра релевантності --------------------

def test_brand_basket_survives_the_relevance_filter(tmp_path, monkeypatch, measure_stub, capsys):
    """Запит конкурента не містить кореня ніші — і без цього порядку падав у
    dropped як off-niche, а оператор читав порожній бренд-кошик як «бренд-попиту
    нема»."""
    measure_stub(monkeypatch, keywords=["vize randevu", "brandgama ofis nerede"])
    rc = main(["measure", "--keywords", "vize randevu,brandgama ofis nerede", "--geo", "Turkey",
               "--lang", "tr", "--brands", "brandgama", "--relevance", "vize",
               "--out", str(tmp_path)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Бренд-кошик" in out
    assert "brandgama ofis nerede" in out.split("Бренд-кошик")[1]
    report = json.loads((tmp_path / "raw" / "relevance-report.json").read_text())
    assert report["total"] == 1, "бренд-рядки взагалі не проходять через фільтр"


# --- бонус: below_threshold видимий ---------------------------------------------

_TR_THEMES = str(pathlib.Path(__file__).parent / "fixtures" / "themes_tr.json")


def test_theme_table_shows_the_below_threshold_column(monkeypatch, capsys, measure_stub):
    measure_stub(monkeypatch, keywords=["vize randevu"])
    main(["measure", "--keywords", "vize randevu", "--geo", "Turkey", "--lang", "tr",
          "--themes", _TR_THEMES])
    header = capsys.readouterr().out.split("Теми болю")[1].splitlines()[1]
    assert "нижче порога" in header


def test_measure_without_themes_skips_the_table_and_says_so(monkeypatch, capsys, measure_stub):
    """без --themes — гучне попередження, а не таблиця чужої ніші."""
    measure_stub(monkeypatch, keywords=["vize randevu"])
    main(["measure", "--keywords", "vize randevu", "--geo", "Turkey", "--lang", "tr"])
    out = capsys.readouterr().out
    assert "Теми болю (агрегація)" not in out
    assert "карту тем не передано" in out
    assert "--themes" in out
