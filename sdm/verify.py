"""Чекпойнти прогону.

Жорсткі перевіряються слідами на диску — їх не можна «забути поставити галочку».
М'які (судження) штампуються в артефакті й перевіряються окремо: див. check_soft.
"""
import glob
import json
import os
import pathlib
import re
import subprocess

HEADER_FIELDS = ["Вікно", "Гео", "Мова", "Інструмент", "Ендпоінт", "Вартість"]
DATE_STAMP_RE = re.compile(r"зам[іi]ряно\D{0,8}(\d{4}-\d{2}-\d{2})", re.I)

# RUNS.md за замовчуванням лежить поруч із пакетом sdm (у корені репозиторію)
DEFAULT_RUNS_PATH = pathlib.Path(__file__).resolve().parent.parent / "RUNS.md"

# 20xx обмежує рік — трохи звужує шанс зловити нецільову 4-значну послідовність
# в імені теки (не гарантія, лише зменшення хибних спрацювань).
_DATE_IN_NAME_RE = re.compile(r"20\d{2}-\d{2}(?:-\d{2})?")


SOFT_TOTAL = 4  # чекпойнти 8-11; знаменник не худне від того, що їх не перевіряли


def _raw(run_dir: str, base: str) -> list:
    """Файли прогону за базовим іменем — ОБИДВІ форми імені.

    v1 писав один файл на ендпоінт (`search_volume.json`), v2 чанкує
    (`search_volume-0.json`). Глоб лише по чанковій формі не бачив теки прогону v1 на кшталт
    `runs/run-2030-01` — і давав там не просто хибний червоний на замірі, а
    хибний ЗЕЛЕНИЙ на Trends: нуль прочитаних термінів читався як «термінів
    нижче порога немає».
    """
    d = pathlib.Path(run_dir) / "raw"
    return sorted(set(glob.glob(str(d / f"{base}.json"))) |
                  set(glob.glob(str(d / f"{base}-*.json"))))


def _read_json(path: str):
    """-> (дані, причина-провалу). Биті/нечитані файли не мовчать."""
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8")), None
    except Exception as err:
        return None, f"не парситься ({type(err).__name__})"


def _has_results(data) -> bool:
    """Хоч один непорожній `tasks[].result[]` — інакше це файл, а не дані."""
    if not isinstance(data, dict):
        return False
    for task in data.get("tasks") or []:
        for result in task.get("result") or []:
            if result:
                return True
    return False


def _payload_files(run_dir: str, base: str) -> tuple:
    """-> (список (шлях, дані) з РЕАЛЬНИМИ даними, список (шлях, причина))."""
    ok, bad = [], []
    for path in _raw(run_dir, base):
        data, err = _read_json(path)
        if err:
            bad.append((path, err))
        elif not _has_results(data):
            bad.append((path, "немає непорожнього tasks[].result[]"))
        else:
            ok.append((path, data))
    return ok, bad


def _payload_detail(ok: list, bad: list, unit: str, base: str) -> str:
    if ok:
        tail = f"; {len(bad)} без даних" if bad else ""
        return f"{len(ok)} {unit} з даними{tail}"
    if bad:
        why = "; ".join(f"{pathlib.Path(p).name}: {r}" for p, r in bad[:3])
        return f"файли є ({len(bad)}), даних нема — {why}"
    return f"немає raw/{base}*.json"


def _below_threshold_terms(volume_files: list) -> list:
    terms = []
    for _path, data in volume_files:
        for t in data.get("tasks") or []:
            for it in t.get("result") or []:
                if isinstance(it, dict) and "items" in it and "search_volume" not in it:
                    # keyword_suggestions: обсяг лежить у items[].keyword_info
                    for item in it.get("items") or []:
                        if (item.get("keyword_info") or {}).get("search_volume") is None and item.get("keyword"):
                            terms.append(item["keyword"])
                elif isinstance(it, dict) and it.get("search_volume") is None and it.get("keyword"):
                    terms.append(it["keyword"])
    return terms


def _dropped_by_relevance(run_dir: str) -> set:
    """Терміни, які фільтр релевантності вже викинув: перевіряти їх Trends не треба.

    `dropped_keywords` — повний список (пишеться з v2); `dropped_examples` —
    обрізаний до 15 хвіст сумісності зі старими звітами.
    """
    for path in _raw(run_dir, "relevance-report"):
        data, err = _read_json(path)
        if err or not isinstance(data, dict):
            continue
        return set(data.get("dropped_keywords") or data.get("dropped_examples") or [])
    return set()


def _trend_terms(run_dir: str) -> set:
    terms = set()
    for _path, d in _payload_files(run_dir, "trend")[0]:
        for t in d.get("tasks") or []:
            for r in t.get("result") or []:
                terms.update(r.get("keywords") or [])
                for it in r.get("items") or []:
                    terms.update(it.get("keywords") or [])
    return terms


def _run_period(run_dir: str) -> str:
    """Дата (чи місяць) прогону з КОНТЕНТУ, не з mtime — mtime переписує checkout.

    Спершу пробує розпарсити з імені теки прогону (`run-2030-01` → `2030-01`);
    якщо там дати немає — падає на поле `datetime` усередині сирої відповіді Trends
    (єдиний ендпоінт, що носить дату виклику в тілі). Нічого не знайдено — None,
    і виклик мусить провалитись явно, а не мовчки вгадати.
    """
    name_match = _DATE_IN_NAME_RE.search(pathlib.Path(run_dir).name)
    if name_match:
        return name_match.group(0)
    for _path, d in _payload_files(run_dir, "trend")[0]:
        for t in d.get("tasks") or []:
            for r in t.get("result") or []:
                dt = r.get("datetime") or ""
                m = re.match(r"\d{4}-\d{2}-\d{2}", dt)
                if m:
                    return m.group(0)
    return None


def check_hard(run_dir: str, runs_path: str = None) -> list:
    checks = []

    def add(cid, name, ok, detail=""):
        checks.append({"id": cid, "name": name, "ok": bool(ok), "detail": detail})

    # Наявність файлу нічого не доводить: чотири файли по два байти закривали
    # 7/7 і давали exit 0 на прогоні, якого не було. Тому кожен жорсткий
    # чекпойнт валідує ВМІСТ, а порожній результат парсингу — червоний.
    volume_ok, volume_bad = _payload_files(run_dir, "search_volume")
    intent_ok, intent_bad = _payload_files(run_dir, "search_intent")
    # Прогін через `suggest` (з 12.2026): обсяг уже в відповідях keyword_suggestions,
    # `search_volume` не купується — тоді замір доводять файли suggest-*.json з даними.
    volume_base = "search_volume"
    if not volume_ok:
        suggest_ok, suggest_bad = _payload_files(run_dir, "suggest")
        if suggest_ok:
            volume_ok, volume_bad, volume_base = suggest_ok, suggest_bad, "suggest"

    add("measure", "Замір виконано", volume_ok,
        _payload_detail(volume_ok, volume_bad, "чанк(ів)" if volume_base == "search_volume" else "файл(ів) suggest", volume_base))
    add("intent", "Intent зібрано", intent_ok,
        _payload_detail(intent_ok, intent_bad, "файл(ів)", "search_intent"))

    relevance_files = _raw(run_dir, "relevance-report")
    if not relevance_files:
        add("relevance", "Фільтр релевантності застосовано або явно вимкнено", False,
            "немає raw/relevance-report.json")
    else:
        data, err = _read_json(relevance_files[0])
        ok = not err and isinstance(data, dict) and "total" in data and "kept" in data
        add("relevance", "Фільтр релевантності застосовано або явно вимкнено", ok,
            "" if ok else (err or "у звіті немає ключів total/kept — це не звіт фільтра"))

    estimate = _raw(run_dir, "cost-estimate")
    volume_paths = [p for p, _ in volume_ok]
    if not estimate:
        add("estimate_first", "Кошторис зроблено ДО заміру", False, "немає cost-estimate.json")
    else:
        data, err = _read_json(estimate[0])
        if err or not isinstance(data, dict) or "cost" not in data:
            add("estimate_first", "Кошторис зроблено ДО заміру", False,
                err or "у cost-estimate.json немає поля cost — це не кошторис")
        elif not volume_paths:
            add("estimate_first", "Кошторис зроблено ДО заміру", False,
                "нема з чим порівнювати порядок: замір не розпарсився")
        else:
            # min за mtime, НЕ за іменем: при ≥10 чанках sorted() ставить
            # `search_volume-10.json` перед `-2.json`, і кошторис, зроблений
            # посеред прогону, проходив як «до заміру».
            first_chunk = min(volume_paths, key=os.path.getmtime)
            ok = os.path.getmtime(estimate[0]) <= os.path.getmtime(first_chunk)
            add("estimate_first", "Кошторис зроблено ДО заміру", ok,
                "порядок доведено за mtime — після checkout/worktree add це ненадійно"
                if ok else
                f"cost-estimate.json новіший за найстаріший чанк заміру "
                f"({pathlib.Path(first_chunk).name})")

    if not volume_ok:
        add("trend_covers_nulls", "Кластери нижче порога перевірені Trends", False,
            "замір не розпарсився — перевіряти нижче-порогові терміни нема на чому "
            "(порожній парсинг ≠ «термінів нижче порога немає»)")
    else:
        dropped = _dropped_by_relevance(run_dir)
        nulls = [t for t in _below_threshold_terms(volume_ok) if t not in dropped]
        if not nulls:
            add("trend_covers_nulls", "Кластери нижче порога перевірені Trends", True,
                f"термінів нижче порога немає ({len(volume_ok)} чанк(ів) розпарсено)")
        else:
            # Спека §5 вимагає «серед заміряних там є саме below_threshold-терміни»,
            # тобто непорожній ПЕРЕТИН. Вимога покрити КОЖЕН null робила чекпойнт
            # непрохідним на чесних прогонах (десятки null, у Trends — одиниці).
            covered = [t for t in nulls if t in _trend_terms(run_dir)]
            missing = [t for t in nulls if t not in covered]
            detail = f"покрито {len(covered)} з {len(nulls)} термінів нижче порога"
            if missing:
                detail += " · не перевірені (приклади): " + ", ".join(missing[:5])
            add("trend_covers_nulls", "Кластери нижче порога перевірені Trends",
                bool(covered), detail)

    try:
        tracked = subprocess.run(["git", "ls-files", run_dir], capture_output=True,
                                 text=True, check=False).stdout.strip()
    except Exception:
        tracked = ""
    add("tracked", "Сирі дані в трекованій теці git", bool(tracked),
        "" if tracked else "тека прогону не в git — сирий вихід загубиться")

    # Доказ за спекою §5 п.7 — ДАТА (grep по даті), не ідентифікатор прогону.
    # Межа довіри свідома: рядок з датою підтверджує лише, що журнал має запис
    # за цей день/місяць — кілька прогонів одного дня RUNS.md (вільний людський
    # журнал, не structured log) так не розрізнити. Раунд із вимогою basename
    # зробив би чекпойнт непрохідним для реального формату RUNS.md («дата ·
    # проєкт-споживач · форма запиту · ...», без імені теки в рядку).
    runs_file = pathlib.Path(runs_path) if runs_path else DEFAULT_RUNS_PATH
    if not runs_file.exists():
        add("runs_row", "RUNS.md має рядок за дату прогону", False,
            f"немає файлу {runs_file}")
    else:
        period = _run_period(run_dir)
        if not period:
            add("runs_row", "RUNS.md має рядок за дату прогону", False,
                "дату прогону не визначити з контенту (ні з імені теки, ні з trend-*.json)")
        else:
            text = runs_file.read_text(encoding="utf-8")
            matched = any(period in line for line in text.splitlines())
            add("runs_row", "RUNS.md має рядок за дату прогону", matched,
                (f"є рядок за {period}; це підтверджує лише запис у журналі за "
                 "цей день/місяць — не те, що рядок саме про ЦЕЙ прогін "
                 "(RUNS.md не розрізняє кілька прогонів одного дня)") if matched else
                f"у {runs_file} немає рядка за {period}")

    return checks


def check_soft(artifact_path: str) -> list:
    text = pathlib.Path(artifact_path).read_text(encoding="utf-8") if artifact_path and \
        pathlib.Path(artifact_path).exists() else ""
    checks = []

    def add(cid, name, ok, detail=""):
        checks.append({"id": cid, "name": name, "ok": bool(ok), "detail": detail})

    m = re.search(r"input:\s*corpus\s+(\S+)", text)
    add("corpus_input", "Лексика взята з корпусу, не з голови", m,
        "" if m else "немає штампа `input: corpus <шлях> (<N> одиниць)`")

    sig = re.search(r"signals:\s*google\s*\+\s*([^\n`]+)", text)
    second = (sig.group(1).strip().lower() if sig else "")
    ok_sig = bool(second) and "google" not in second and "trend" not in second
    add("second_signal", "Другий незалежний сигнал названий", ok_sig,
        "" if ok_sig else "volume і Trends — один source_family; другий сигнал має бути не-google")

    missing = [f for f in HEADER_FIELDS if f not in text]
    if not DATE_STAMP_RE.search(text):
        missing.append("дата (заміряно {дата} / **Заміряно:** {дата})")
    add("header", "Шапка артефакту повна", not missing,
        "" if not missing else "бракує: " + ", ".join(missing))

    ph = re.search(r"phase-a:\s*(done|skipped\s*\(.+?\))", text, re.I)
    add("phase_a", "Фаза A зроблена або пропущена з причиною", ph,
        "" if ph else "немає штампа `phase-a: done|skipped (<причина>)`")

    return checks


def render(hard: list, soft: list) -> tuple:
    """Знаменник ЗАВЖДИ повний (7 жорстких + 4 м'яких).

    Без `--artifact` м'які просто не перевіряли — це не привід худнути
    знаменнику: інакше «7/7 · exit 0» друкується там, де чесна відповідь
    «7/11», і рівно це число потім іде в шапку артефакту.
    """
    lines, passed = [], 0
    for group, title in ((hard, "ЖОРСТКІ"), (soft, "М'ЯКІ")):
        lines.append(f"\n{title}:")
        if group is soft and not soft:
            lines.append("  ? не перевірено — прогін без --artifact")
        for c in group:
            mark = "✓" if c["ok"] else ("✗" if group is hard else "?")
            passed += 1 if c["ok"] else 0
            lines.append(f"  {mark} {c['name']}" + (f" — {c['detail']}" if c["detail"] else ""))
    total = len(hard) + (len(soft) if soft else SOFT_TOTAL)
    failed_hard = [c for c in hard if not c["ok"]]
    failed_soft = [c for c in soft if not c["ok"]]
    head = f"verify: {passed}/{total}"
    if not soft:
        head += f" · {SOFT_TOTAL} м'яких не перевірено (нема --artifact)"
    if failed_hard:
        head += f" · ПРОВАЛ: {len(failed_hard)} жорстких"
    elif failed_soft:
        head += f" · не підтверджено: {len(failed_soft)} м'яких (рішення власника)"
    return head + "\n" + "\n".join(lines), (1 if failed_hard else 0)
