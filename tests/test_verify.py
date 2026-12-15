import json, pathlib, pytest
from sdm.verify import check_hard, check_soft, render


def _run(tmp_path, files: dict):
    raw = tmp_path / "raw"; raw.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        (raw / name).write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return str(tmp_path)


def _volume(*pairs):
    """Сира відповідь search_volume: (термін, обсяг) → tasks[].result[]."""
    return {"tasks": [{"result": [
        {"keyword": k, "search_volume": v, "monthly_searches": []} for k, v in pairs]}]}


def test_missing_measurement_fails_hard():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        res = {c["id"]: c for c in check_hard(d)}
        assert res["measure"]["ok"] is False


def test_measurement_present_passes(tmp_path):
    d = _run(tmp_path, {"search_volume-0.json": _volume(("vize randevu", 14800))})
    res = {c["id"]: c for c in check_hard(d)}
    assert res["measure"]["ok"] is True


# --- п.1 рев'ю: наявність файлу не є доказом прогону ---------------------------

def test_empty_files_do_not_prove_anything(tmp_path):
    """Чотири файли по два байти закривали 7/7 і давали exit 0 на прогоні,
    якого не було. Кожен жорсткий чекпойнт мусить валідувати ВМІСТ."""
    d = _run(tmp_path, {
        "search_volume-0.json": {}, "search_intent-0.json": {},
        "relevance-report.json": {}, "cost-estimate.json": {},
    })
    res = {c["id"]: c for c in check_hard(d)}
    for cid in ("measure", "intent", "relevance", "estimate_first"):
        assert res[cid]["ok"] is False, cid
        assert res[cid]["detail"], f"{cid} мусить пояснити, ЧОМУ червоний"


def test_broken_json_is_red_not_green(tmp_path):
    raw = tmp_path / "raw"; raw.mkdir(parents=True)
    (raw / "search_volume-0.json").write_text("{не json", encoding="utf-8")
    (raw / "relevance-report.json").write_text("[[[", encoding="utf-8")
    res = {c["id"]: c for c in check_hard(str(tmp_path))}
    assert res["measure"]["ok"] is False
    assert res["relevance"]["ok"] is False
    assert "парс" in res["measure"]["detail"]


def test_relevance_report_needs_total_and_kept(tmp_path):
    d = _run(tmp_path, {"relevance-report.json": {"patterns": ["vize"]}})
    res = {c["id"]: c for c in check_hard(d)}
    assert res["relevance"]["ok"] is False
    d2 = _run(tmp_path / "ok", {"relevance-report.json": {"total": 10, "kept": 4}})
    res2 = {c["id"]: c for c in check_hard(d2)}
    assert res2["relevance"]["ok"] is True


def test_cost_estimate_needs_a_cost_field(tmp_path):
    """Кошторис без поля `cost` — це не кошторис. Порядок за mtime тут свідомо
    правильний (файл записаний ПЕРШИМ), щоб червоним був саме вміст."""
    import os
    d = _run(tmp_path, {"cost-estimate.json": {"geo": "Turkey"}})
    (pathlib.Path(d) / "raw" / "search_volume-0.json").write_text(
        json.dumps(_volume(("vize", 10))), encoding="utf-8")
    est = pathlib.Path(d) / "raw" / "cost-estimate.json"
    old = os.path.getmtime(pathlib.Path(d) / "raw" / "search_volume-0.json") - 100
    os.utime(est, (old, old))
    res = {c["id"]: c for c in check_hard(d)}
    assert res["estimate_first"]["ok"] is False
    assert "cost" in res["estimate_first"]["detail"]


# --- п.2 рев'ю: формат v1 без чанк-суфікса --------------------------------------

def test_v1_filenames_without_chunk_suffix_are_seen(tmp_path):
    """Тека прогону v1 (напр. runs/run-2030-01) має `search_volume.json` без `-0`.
    Глоб `search_volume-*.json` її не бачив → хибний червоний на замірі
    і хибний ЗЕЛЕНИЙ на Trends («термінів нижче порога немає»)."""
    d = _run(tmp_path, {
        "search_volume.json": _volume(("vize reddedildi", None), ("vize randevu", 14800)),
        "search_intent.json": {"tasks": [{"result": [{"items": [{"keyword": "vize randevu"}]}]}]},
    })
    res = {c["id"]: c for c in check_hard(d)}
    assert res["measure"]["ok"] is True
    assert res["intent"]["ok"] is True
    assert res["trend_covers_nulls"]["ok"] is False
    assert "vize reddedildi" in res["trend_covers_nulls"]["detail"]


def test_no_parsed_volume_makes_the_trend_check_red_not_vacuously_green(tmp_path):
    """Порожній результат ПАРСИНГУ — червоний, ніколи не «вакуумний зелений»."""
    d = _run(tmp_path, {"search_volume-0.json": {"tasks": []}})
    res = {c["id"]: c for c in check_hard(d)}
    assert res["measure"]["ok"] is False
    assert res["trend_covers_nulls"]["ok"] is False


def test_trend_must_cover_below_threshold_terms(tmp_path):
    """Найдорожчий чекпойнт: trend існує, але НЕ по тих термінах, що нижче порога."""
    d = _run(tmp_path, {
        "search_volume-0.json": {"tasks": [{"result": [
            {"keyword": "vize dosyası", "search_volume": None, "monthly_searches": []},
            {"keyword": "vize randevu", "search_volume": 14800, "monthly_searches": []},
        ]}]},
        "trend-0.json": {"tasks": [{"result": [{"keywords": ["vize randevu"], "items": []}]}]},
    })
    res = {c["id"]: c for c in check_hard(d)}
    assert res["trend_covers_nulls"]["ok"] is False
    assert "vize dosyası" in res["trend_covers_nulls"]["detail"]


def test_trend_covering_the_null_term_passes(tmp_path):
    d = _run(tmp_path, {
        "search_volume-0.json": {"tasks": [{"result": [
            {"keyword": "vize dosyası", "search_volume": None, "monthly_searches": []},
        ]}]},
        "trend-0.json": {"tasks": [{"result": [{"keywords": ["vize dosyası", "vize randevu"], "items": []}]}]},
    })
    res = {c["id"]: c for c in check_hard(d)}
    assert res["trend_covers_nulls"]["ok"] is True


def test_no_below_threshold_terms_passes_only_on_parsed_data(tmp_path):
    """Зелений «термінів нижче порога немає» законний лише тоді, коли замір
    РОЗПАРСИВСЯ і в ньому справді немає нулів (пор. сусідній тест на порожній
    tasks[], де той самий висновок — хибний зелений)."""
    d = _run(tmp_path, {"search_volume-0.json": _volume(("vize randevu", 14800))})
    res = {c["id"]: c for c in check_hard(d)}
    assert res["trend_covers_nulls"]["ok"] is True
    assert "1" in res["trend_covers_nulls"]["detail"]


# --- п.5 рев'ю: непорожній ПЕРЕТИН, а не повне покриття -------------------------

def test_partial_trend_coverage_is_enough(tmp_path):
    """Спека §5 формулює вимогу як «серед заміряних там є саме
    below_threshold-терміни» — тобто непорожній перетин. Вимога покрити КОЖЕН
    null робила чекпойнт непрохідним на чесних прогонах (десятки null,
    у Trends — одиниці)."""
    d = _run(tmp_path, {
        "search_volume-0.json": _volume(("vize dosyası", None), ("dosya güçlendirme", None),
                                        ("vize süre", None), ("vize randevu", 14800)),
        "trend-0.json": {"tasks": [{"result": [{"keywords": ["vize dosyası"], "items": []}]}]},
    })
    res = {c["id"]: c for c in check_hard(d)}
    assert res["trend_covers_nulls"]["ok"] is True
    assert "1 з 3" in res["trend_covers_nulls"]["detail"]


def test_nulls_are_counted_on_the_relevant_slice(tmp_path):
    """Nulls рахуються по релевантному зрізу: термін, який фільтр уже викинув,
    не має вимагати перевірки Trends."""
    d = _run(tmp_path, {
        "search_volume-0.json": _volume(("vize dosyası", None), ("toki başvuru formu", None)),
        "trend-0.json": {"tasks": [{"result": [{"keywords": ["vize dosyası"], "items": []}]}]},
        "relevance-report.json": {"total": 2, "kept": 1, "dropped": 1,
                                  "dropped_keywords": ["toki başvuru formu"]},
    })
    res = {c["id"]: c for c in check_hard(d)}
    assert res["trend_covers_nulls"]["ok"] is True
    assert "1 з 1" in res["trend_covers_nulls"]["detail"]


def test_estimate_after_measurement_fails(tmp_path):
    """Кошторис ПІСЛЯ заміру — це не кошторис, а виправдання."""
    import time
    d = _run(tmp_path, {"search_volume-0.json": _volume(("vize", 10))})
    time.sleep(0.01)
    (pathlib.Path(d) / "raw" / "cost-estimate.json").write_text(
        json.dumps({"cost": 1.2}), encoding="utf-8")
    res = {c["id"]: c for c in check_hard(d)}
    assert res["estimate_first"]["ok"] is False


def test_estimate_is_compared_with_the_oldest_chunk_not_the_lexicographic_first(tmp_path):
    """п.7 рев'ю: при ≥10 чанках sorted() ставить `search_volume-10.json` перед
    `-2.json`, і кошторис, зроблений ПОСЕРЕД прогону, проходив як «до заміру».
    Порядок доводиться mtime, а не іменем файлу."""
    import os
    files = {f"search_volume-{i}.json": _volume((f"k{i}", 10)) for i in range(11)}
    d = _run(tmp_path, files)
    raw = pathlib.Path(d) / "raw"
    base = os.path.getmtime(raw / "search_volume-0.json")
    # ФАКТИЧНО перший чанк — `-10` (найстаріший mtime); лексикографічно перший —
    # `-0`. Кошторис лежить МІЖ ними: за іменем він «до заміру», за часом — ні.
    os.utime(raw / "search_volume-10.json", (base - 100, base - 100))
    (raw / "cost-estimate.json").write_text(json.dumps({"cost": 1.2}), encoding="utf-8")
    os.utime(raw / "cost-estimate.json", (base - 50, base - 50))
    res = {c["id"]: c for c in check_hard(d)}
    assert res["estimate_first"]["ok"] is False


def test_tracked_checkpoint_sees_a_file_git_knows(tmp_path):
    """Чекпойнт 6 (`git ls-files`) не був покритий тестом узагалі."""
    import subprocess
    repo = tmp_path / "repo"
    (repo / "runs" / "run-2030-01" / "raw").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    run_dir = repo / "runs" / "run-2030-01"
    (run_dir / "raw" / "search_volume-0.json").write_text(
        json.dumps(_volume(("vize", 10))), encoding="utf-8")

    res = {c["id"]: c for c in check_hard("runs/run-2030-01")}  # cwd не той — не трековано
    assert res["tracked"]["ok"] is False

    import os
    cwd = os.getcwd()
    try:
        os.chdir(repo)
        res = {c["id"]: c for c in check_hard("runs/run-2030-01")}
        assert res["tracked"]["ok"] is False, "нетрековану теку git не бачить"
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
        res = {c["id"]: c for c in check_hard("runs/run-2030-01")}
        assert res["tracked"]["ok"] is True
    finally:
        os.chdir(cwd)


def test_runs_row_missing_runs_file_fails(tmp_path):
    d = _run(tmp_path, {"search_volume-0.json": {"tasks": []}})
    res = {c["id"]: c for c in check_hard(d, runs_path=str(tmp_path / "nope" / "RUNS.md"))}
    assert res["runs_row"]["ok"] is False


def test_runs_row_cannot_use_mtime_after_checkout(tmp_path):
    """Регресія на знахідку рев'ю: git не зберігає mtime, тож дата НЕ повинна братись
    з часу файлу на диску — інакше checkout/worktree add дає хибний зелений на
    будь-якому прогоні, чия дата checkout'у випадково збіглась з рядком RUNS.md.
    Тека без дати в імені й без trend-*.json — дату з контенту визначити
    нізвідки, тож чекпойнт мусить провалитись явно, а не мовчки взяти mtime."""
    import os, time
    d = _run(tmp_path / "no-date-in-name", {"search_volume-0.json": {"tasks": []}})
    vol_path = pathlib.Path(d) / "raw" / "search_volume-0.json"
    # Підсовуємо mtime сьогоднішньої дати — якби чекпойнт досі читав mtime, це
    # штучно "оживило" б будь-який рядок з сьогоднішньою датою в RUNS.md.
    os.utime(vol_path, None)
    today = time.strftime("%Y-%m-%d")
    runs = tmp_path / "RUNS.md"
    runs.write_text(f"- {today}: якийсь зовсім інший прогін, інший проєкт\n", encoding="utf-8")
    res = {c["id"]: c for c in check_hard(d, runs_path=str(runs))}
    assert res["runs_row"]["ok"] is False
    assert "не визначити з контенту" in res["runs_row"]["detail"]


def test_runs_row_matches_on_period_from_content(tmp_path):
    """Зелений випадок: період узятий з КОНТЕНТУ (з імені теки прогону), і в
    RUNS.md є рядок за цю дату. За спекою §5 п.7 доказ — сама дата (grep по
    даті), не ідентифікатор конкретного прогону: RUNS.md — вільний людський
    журнал («дата · проєкт-споживач · форма запиту · ...»), і кілька прогонів
    одного дня він свідомо не розрізняє — див. detail нижче та сусідній тест."""
    d = _run(tmp_path / "run-2030-01", {"search_volume-0.json": {"tasks": []}})
    runs = tmp_path / "RUNS.md"
    runs.write_text(
        "| 2030-01-15 | `study-a` (фаза B) | measure 2500 термінів у 3 чанки | 600 | $1.00 | ...\n",
        encoding="utf-8",
    )
    res = {c["id"]: c for c in check_hard(d, runs_path=str(runs))}
    assert res["runs_row"]["ok"] is True
    assert "не те, що рядок саме про ЦЕЙ прогін" in res["runs_row"]["detail"]


def test_runs_row_no_row_for_that_period_fails(tmp_path):
    """Червоний випадок: RUNS.md існує, але жоден рядок не за дату/місяць
    прогону (напр. 2026-08) — грепу по даті нема за що зачепитись."""
    d = _run(tmp_path / "run-2030-01", {"search_volume-0.json": {"tasks": []}})
    runs = tmp_path / "RUNS.md"
    runs.write_text("| 2020-01-01 | `study-b` | suggest | ...\n",
                     encoding="utf-8")
    res = {c["id"]: c for c in check_hard(d, runs_path=str(runs))}
    assert res["runs_row"]["ok"] is False


ART_OK = """# Пошуковий попит 🇹🇷 — фаза B

**Вікно:** 2025-07…2026-07 (12 міс) · **Гео:** Туреччина (`location_code=2792`) · **Мова:** tr
**Інструмент:** DataForSEO · **Ендпоінти:** search_volume, search_intent, google_trends/explore
**Вартість:** $1.00 · **Заміряно:** 2030-01-15
`input: corpus research/community-corpus.md (1500 одиниць)`
`signals: google + forum-corpus`
`phase-a: skipped (корпус уже зібраний, фаза A не давала б нової інформації)`
"""


def test_soft_checks_pass_on_a_complete_header(tmp_path):
    p = tmp_path / "a.md"; p.write_text(ART_OK, encoding="utf-8")
    res = {c["id"]: c for c in check_soft(str(p))}
    assert all(res[k]["ok"] for k in ("corpus_input", "second_signal", "header", "phase_a"))


def test_missing_second_signal_is_flagged(tmp_path):
    p = tmp_path / "a.md"
    p.write_text(ART_OK.replace("`signals: google + forum-corpus`", ""), encoding="utf-8")
    res = {c["id"]: c for c in check_soft(str(p))}
    assert res["second_signal"]["ok"] is False


def test_missing_measured_date_stamp_is_flagged(tmp_path):
    """Спека §5 чекпойнт 10: шапка = дата, вікно, гео, мова, ендпоінти, вартість.
    HEADER_FIELDS раніше не перевіряв дату взагалі."""
    p = tmp_path / "a.md"
    p.write_text(ART_OK.replace("· **Заміряно:** 2030-01-15", ""), encoding="utf-8")
    res = {c["id"]: c for c in check_soft(str(p))}
    assert res["header"]["ok"] is False
    assert "дата" in res["header"]["detail"]


def test_google_only_signal_does_not_count_as_two(tmp_path):
    """volume+Trends — один source_family; штамп мусить називати НЕ-google джерело."""
    p = tmp_path / "a.md"
    p.write_text(ART_OK.replace("google + forum-corpus", "google + google trends"), encoding="utf-8")
    res = {c["id"]: c for c in check_soft(str(p))}
    assert res["second_signal"]["ok"] is False


def test_render_exit_code_is_1_when_a_hard_check_fails():
    hard = [{"id": "measure", "name": "Замір", "ok": False, "detail": ""}]
    soft = [{"id": "header", "name": "Шапка", "ok": True, "detail": ""}]
    text, code = render(hard, soft)
    assert code == 1 and "1/2" in text


def test_render_exit_code_is_0_when_only_soft_fails():
    hard = [{"id": "measure", "name": "Замір", "ok": True, "detail": ""}]
    soft = [{"id": "header", "name": "Шапка", "ok": False, "detail": ""}]
    text, code = render(hard, soft)
    assert code == 0 and "не підтверджено" in text


def test_render_keeps_the_denominator_at_eleven_without_an_artifact():
    """п.6 рев'ю: без --artifact чотири м'які мовчки зникали зі знаменника —
    і в шапку артефакту можна було поставити «7/7» замість чесних 8/11."""
    hard = [{"id": f"h{i}", "name": f"h{i}", "ok": True, "detail": ""} for i in range(7)]
    text, code = render(hard, [])
    assert "7/11" in text
    assert "не перевірено" in text and "--artifact" in text
    assert "7/7" not in text
