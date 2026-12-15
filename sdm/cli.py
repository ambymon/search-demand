"""CLI тула. Сирі відповіді лягають на диск ДО будь-якої обробки."""
import argparse
import concurrent.futures
import csv
import hashlib
import json
import pathlib
import sys
import time

from sdm.budget import BudgetExceeded, BudgetGuard, DEFAULT_CEILING, PHASE_A_CEILING, PRICES, estimate
from sdm.classify import assert_single_language, attach_intent, cluster_by_tokens, split_brand
from sdm.client import DFSClient, DFSError, MAX_KEYWORDS_PER_REQUEST, chunked
from sdm.config import load_credentials, load_gemini_key
from sdm.expand import expand_seeds, IDEAS, RELATED, EXPECTED_RESULTS
from sdm.locations import resolve_location
from sdm.normalize import measurement_window, parse_search_volume, parse_suggestions, sort_by_volume
from sdm.rawio import save_raw as _save_raw
from sdm.serp import PAGE, SERP, parse_serp, serp_name
from sdm.relevance import roots_from_seeds, split_relevant
from sdm.stopwords import load_stopwords
from sdm.themes import aggregate, load_themes
from sdm.trends import batch_with_anchor, combine, peak_months, rescale
from sdm.ads import (ADS_SEARCH, ADVERTISERS, FORMATS, batch_name, batch_row, brand_domains, merge_raws,
                     parse_advertisers, read_targets, summarize_ads)

SEARCH_VOLUME = "keywords_data/google_ads/search_volume/live"
USER_DATA = "appendix/user_data"
TRENDS = "keywords_data/google_trends/explore/live"
SUGGESTIONS = "dataforseo_labs/google/keyword_suggestions/live"
SEARCH_INTENT = "dataforseo_labs/google/search_intent/live"

EXPANDED_LIST = "expanded.txt"
SUGGESTED_LIST = "suggested.txt"


def cmd_doctor(args) -> int:
    client = DFSClient(auth=load_credentials())
    raw = client.get(USER_DATA)
    _save_raw(getattr(args, "out", ""), "user_data", raw)
    balance = raw["tasks"][0]["result"][0]["money"]["balance"]
    print(f"DataForSEO: авторизація OK, баланс ${balance}")
    print("\nСтавки, за якими рахує `cost` (sdm/budget.py::PRICES, заміряні 08.2026):")
    for endpoint, (per_request, per_result) in sorted(PRICES.items()):
        tail = f" + ${per_result} за результат" if per_result else ""
        print(f"  {endpoint:<52} ${per_request} за запит{tail}")
    print(
        "\nПерезамір ставок — РУЧНА процедура, автоматичного прапорця немає:\n"
        f"  1) `python3 -m sdm.cli doctor --out <тека>` кладе повну відповідь\n"
        f"     {USER_DATA} у <тека>/raw/user_data.json — там живе прайс-дерево акаунта;\n"
        "  2) звірити його з PRICES у sdm/budget.py і правити ТАМ, з датою заміру;\n"
        "  3) пастка: прайс-дерево не дзеркалить URL виклику (search_intent лежить у\n"
        "     корені dataforseo_labs, а викликається з сегментом google) — звіряти\n"
        "     ставку за змістом, не за збігом шляху."
    )
    return 0


def _chunk_sizes(pool: int, size: int = MAX_KEYWORDS_PER_REQUEST) -> list:
    """Розміри чанків для пулу з `pool` ключів. Порожній пул = один порожній виклик."""
    if pool <= 0:
        return [0]
    return [len(c) for c in chunked(list(range(pool)), size)]


def cmd_cost(args) -> int:
    """Кошторис ДО виконання, без мережі.

    Рахує ОБИДВА ендпоінти розширення (IDEAS і RELATED) на кожен seed — так само,
    як їх реально викликає `expand_seeds()` у `sdm/expand.py`. Рахунок лише
    одного ендпоінта заниже оцінку приблизно вдвічі: саме на цьому передбачення
    розходилось із фактом (бюджет-гейт `expand_seeds` цього не ловить, бо гейтить
    кожен виклик окремо зі своєю стелею — ламається саме прогноз ДО запуску).

    Замір теж рахується ЧАНКАМИ: `measure` б'є по `ceil(N/1000)` запитів
    `search_volume` (і стільки ж `search_intent`), бо API бере максимум 1000
    ключів за запит. Оцінка «один запит незалежно від пулу» занижувала кошторис
    рівно в кількість чанків.

    `--geo` резолвиться тут же: кошторис для гео, на якому прогін потім упаде
    `LocationNotFound`, — гірший за відсутній.
    """
    resolve_location(args.geo)
    ceiling = PHASE_A_CEILING if args.phase == "a" else DEFAULT_CEILING
    if getattr(args, "cells", 0):
        return _cost_suggest_run(args, ceiling)
    sizes = _chunk_sizes(args.pool)
    plan = [(endpoint, EXPECTED_RESULTS) for endpoint in (IDEAS, RELATED) for _ in range(args.seeds)]
    plan += [(SEARCH_VOLUME, 0) for _ in sizes]
    plan += [(SEARCH_INTENT, n) for n in sizes]
    cost = estimate(plan)
    print(f"Оцінка прогону по {args.geo} (фаза {args.phase}): ${cost:.2f} (стеля ${ceiling:.0f})")
    print(
        f"  розширення: {args.seeds} seed × 2 ендпоінти = {args.seeds * 2} запитів\n"
        f"  замір: пул {args.pool} ключів = {len(sizes)} чанк(ів) × "
        f"(search_volume + search_intent), ліміт {MAX_KEYWORDS_PER_REQUEST} ключів на запит"
    )
    if cost > ceiling:
        print(
            f"Оцінка перевищує стелю фази {args.phase} (${ceiling:.0f}) — "
            "гейт зупинить прогін до виконання."
        )
    if getattr(args, "out", ""):
        _save_raw(args.out, "cost-estimate", {
            "geo": args.geo, "phase": args.phase, "seeds": args.seeds,
            "pool": args.pool, "cost": cost, "ceiling": ceiling,
        })
    return 0


def _cost_suggest_run(args, ceiling: float) -> int:
    """Кошторис прогону через `suggest`: N фраз × ліміт результатів + живий intent на пул.

    Обсяг тут не купується вдруге — `suggest` уже несе дані Google Ads (пілот 12.2026),
    тому `search_volume` у плані немає взагалі.
    """
    sizes = _chunk_sizes(args.intent_pool) if args.intent_pool else []
    plan = [(SUGGESTIONS, args.limit) for _ in range(args.cells)]
    plan += [(SEARCH_INTENT, n) for n in sizes]
    cost = estimate(plan)
    print(f"Оцінка прогону через suggest по {args.geo}: ${cost:.2f} (стеля ${ceiling:.0f})")
    print(f"  suggest: {args.cells} фраз × до {args.limit} результатів\n"
          f"  живий intent: пул {args.intent_pool} ключів = {len(sizes)} чанк(ів)")
    if cost > ceiling:
        print(f"Оцінка перевищує стелю (${ceiling:.0f}) — гейт зупинить прогін до виконання.")
    if getattr(args, "out", ""):
        _save_raw(args.out, "cost-estimate", {
            "geo": args.geo, "mode": "suggest", "cells": args.cells, "limit": args.limit,
            "intent_pool": args.intent_pool, "cost": cost, "ceiling": ceiling,
        })
    return 0


SPEND_FILE = "spend"


def _run_guard(out_dir: str, ceiling: float) -> BudgetGuard:
    """Гейт на ТЕКУ прогону: стартує з уже витраченого в `<out>/raw/spend.json`.

    Прогін = кілька викликів (ярус 1, ярус 2, intent…), і кожен створював свій BudgetGuard(40):
    сукупну стелю ніщо не тримало (фінальний рев'ю 12.2026, I5).
    """
    guard = BudgetGuard(ceiling)
    path = pathlib.Path(out_dir or "") / "raw" / f"{SPEND_FILE}.json"
    if out_dir and path.exists():
        guard.spent = float(json.loads(path.read_text()).get("total", 0))
    guard.start = guard.spent
    return guard


def _save_spend(out_dir: str, guard: BudgetGuard) -> None:
    if out_dir:
        _save_raw(out_dir, SPEND_FILE, {"total": round(guard.spent, 6), "ceiling": guard.ceiling})


def _suggest_name(cell: str) -> str:
    """Ім'я сирого файлу фрази. Фраза з дефісом отримує хеш: інакше «bpc 157» і «bpc-157»
    писались в один файл і оплачена відповідь губилась (I4)."""
    name = f"suggest-{cell[:40].replace(' ', '-')}"
    if "-" in cell:
        name += "-" + hashlib.md5(cell.encode("utf-8")).hexdigest()[:6]
    return name


def _reusable(out_dir: str, name: str, payload: dict,
              keys=("keyword", "location_code", "language_code", "limit", "filters")):
    """Уже оплачена відповідь на ту саму фразу з тими самими параметрами — без повторної покупки."""
    path = pathlib.Path(out_dir or "") / "raw" / f"{name}.json"
    if not out_dir or not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    data = ((raw.get("tasks") or [{}])[0].get("data") or {})
    same = all(data.get(k) == payload.get(k) for k in keys)
    return raw if same else None


def _suggest_rows(out_dir: str, location: int = None) -> list:
    """Рядки заміру з сирих відповідей `suggest` у `<out>/raw/suggest-*.json`."""
    files = sorted((pathlib.Path(out_dir or ".") / "raw").glob("suggest-*.json"))
    if not out_dir or not files:
        raise SystemExit(
            "--from-suggest: у <--out>/raw немає suggest-*.json — спершу "
            "`suggest --cells-file … --out <та сама тека>`"
        )
    rows, seen = [], set()
    for f in files:
        for row in parse_suggestions(json.loads(f.read_text(encoding="utf-8"))):
            if location is not None and row.get("geo") not in (None, location):
                raise SystemExit(
                    f"--from-suggest: {f.name} — гео location_code={row.get('geo')}, а прогін --geo "
                    f"дає {location}. Відповіді іншої країни в теці прогону — не та тека?"
                )
            key = (row["keyword"] or "").lower()
            if key and key not in seen:
                seen.add(key)
                rows.append(row)
    return rows


def _read_keywords(args) -> list:
    """Пул для заміру: `--keywords` (кома) і/або `--keywords-file` (рядок на термін).

    Файл — це рівно те, що пише `expand --out <тека>` у `<тека>/expanded.txt`:
    саме цим стиком розширення зшивається із заміром, інакше головний шлях тула
    вимагає ручного переписування тисяч термінів у comma-string.
    """
    raw = []
    if getattr(args, "keywords", None):
        raw += args.keywords.split(",")
    if getattr(args, "keywords_file", None):
        raw += pathlib.Path(args.keywords_file).read_text().splitlines()
    seen, out = set(), []
    for item in raw:
        keyword = " ".join((item or "").split())
        if keyword and keyword.lower() not in seen:
            seen.add(keyword.lower())
            out.append(keyword)
    return out


def _post(client, endpoint: str, payload: list, out_dir: str, name: str) -> dict:
    """`client.post` + запис сирої відповіді, зокрема й тіла ВПАЛОЇ задачі.

    Упала задача приходить із верхнім `20000 Ok` (див. `sdm/client.py`), тому
    без цього тіла на диску причина падіння ніде не видима — а саме так і
    знайшли `40501 Invalid Field: 'keyword'` у `related_keywords`.
    """
    try:
        raw = client.post(endpoint, payload)
    except DFSError as err:
        _save_raw(out_dir, f"{name}-FAILED", err.body or {})
        raise
    _save_raw(out_dir, name, raw)
    return raw


NO_SEEDS_NOTE = (
    "seed'ів не знайдено (нема raw/expand.json із полем seeds) — "
    "фільтр НЕ застосовано, передай --relevance явно"
)


def _relevance_patterns(args) -> tuple:
    """-> (патерни, джерело, нотатка).

    Дефолт бере корені з SEED'ів прогону, які `expand --out` кладе в
    `raw/expand.json`. Раніше він брав `keywords[:15]` — перші 15 рядків уже
    РОЗШИРЕНОГО пулу, тобто вносив у білий список рівно той шум, проти якого
    існує (на одному з прогонів: `toki`, `asgari`, `ücret`, `pasaport`, `green`, `card`
    — «релевантних» рядків удвічі більше, ніж треба, і тема ВАРТІСТЬ — у рази більша).

    Немає seed'ів — фільтр НЕ вмикається, і це гучно фіксується у звіті й у
    stdout. Мовчазний фільтр по забрудненому пулу неприпустимий; явний
    `--relevance` завжди має пріоритет.
    """
    if args.relevance is not None:
        patterns = [p.strip() for p in args.relevance.split(",") if p.strip()]
        if patterns:
            return patterns, "explicit", None
        return [], "disabled", "фільтр вимкнено явно (--relevance \"\")"

    out_dir = getattr(args, "out", "")
    if out_dir:
        path = pathlib.Path(out_dir) / "raw" / "expand.json"
        if path.exists():
            try:
                seeds = (json.loads(path.read_text(encoding="utf-8")) or {}).get("seeds") or []
            except Exception:
                seeds = []
            if seeds:
                return roots_from_seeds(seeds), "seeds", None
    return [], "no-seeds", NO_SEEDS_NOTE


def _money(row: dict) -> str:
    """CPC і діапазон top-of-page bid — оцінка Google, не ставка конкурента."""
    cpc = row.get("cpc")
    lo, hi = row.get("bid_low"), row.get("bid_high")
    cpc_s = "—" if cpc is None else f"{cpc:.2f}"
    bid_s = "—" if lo is None and hi is None else f"{lo or 0:.2f}–{hi or 0:.2f}"
    return f"{cpc_s:>7} {bid_s:>12}"


def _print_row(row: dict, with_intent: bool) -> None:
    flag = "нижче порога" if row["below_threshold"] else ""
    volume = "—" if row["volume"] is None else str(row["volume"])
    if with_intent:
        print(f"{row['keyword']:<32}{volume:>10} {_money(row)}  {(row.get('intent') or '-'):<16}{flag:<18}")
    else:
        print(f"{row['keyword']:<32}{volume:>10} {_money(row)}  {flag:<18}")


def cmd_measure(args) -> int:
    location = resolve_location(args.geo)
    guard = _run_guard(args.out, PHASE_A_CEILING if args.phase == "a" else DEFAULT_CEILING)
    if args.from_suggest:
        rows = _suggest_rows(args.out, location)
        keywords = [r["keyword"] for r in rows]
        batches = chunked(keywords, MAX_KEYWORDS_PER_REQUEST)
        client = DFSClient(auth=load_credentials()) if args.intent else None
    else:
        keywords = _read_keywords(args)
        if not keywords:
            raise SystemExit("порожній пул: дай --keywords або --keywords-file")
        client = DFSClient(auth=load_credentials())
        batches = chunked(keywords, MAX_KEYWORDS_PER_REQUEST)
        rows = []
    for i, batch in enumerate([] if args.from_suggest else batches):
        cost = estimate([(SEARCH_VOLUME, 0)])
        guard.check(cost)  # гейт ПЕРЕД кожним чанком, не один раз на прогін
        # Сира відповідь КОЖНОГО чанка окремо; упалий чанк не проходить як
        # успішний і не зменшує пул мовчки — `client.post` підніме DFSError.
        raw = _post(client, SEARCH_VOLUME, [{
            "keywords": batch,
            "location_code": location,
            "language_code": args.lang,
            "search_partners": False,
        }], args.out, f"search_volume-{i}")
        guard.record(raw.get("cost", cost))
        _save_spend(args.out, guard)
        rows.extend(parse_search_volume(raw))

    assert_single_language(rows)
    rows = sort_by_volume(rows)

    if args.intent:
        intent_raws = []
        # Живий intent лише для рядків із помітним обсягом: хвіст із 10–50 запитів/міс
        # коштує стільки ж за ключ, а для читання таблиці не важить.
        intent_pool = keywords if not args.intent_min_volume else [
            r["keyword"] for r in rows if (r.get("volume") or 0) >= args.intent_min_volume]
        for i, batch in enumerate(chunked(intent_pool, MAX_KEYWORDS_PER_REQUEST)):
            intent_cost = estimate([(SEARCH_INTENT, len(batch))])
            guard.check(intent_cost)
            intent_raw = _post(client, SEARCH_INTENT, [{
                "keywords": batch,
                "language_code": args.lang,
            }], args.out, f"search_intent-{i}")
            guard.record(intent_raw.get("cost", intent_cost))
            _save_spend(args.out, guard)
            intent_raws.append(intent_raw)
        rows = attach_intent(rows, intent_raws)

    # Бренд-кошик відрізається ПЕРШИМ: запит конкурента не містить кореня ніші,
    # тож фільтр релевантності викидав його в dropped як off-niche — і секція
    # «Бренд-кошик» виходила порожньою там, де бренд-попит насправді є.
    market_rows, brand = split_brand(rows, brands=[b for b in (args.brands or "").split(",") if b])

    patterns, source, note = _relevance_patterns(args)
    stops = [] if args.no_stopwords else load_stopwords(args.lang)
    market, _dropped, relevance_report = split_relevant(market_rows, patterns, stops)
    relevance_report["source"] = source
    relevance_report["note"] = note
    relevance_report["brand_basket"] = len(brand)
    relevance_report["kept_below_threshold"] = sum(1 for r in market if r.get("volume") is None)
    relevance_report["dropped_keywords"] = [r["keyword"] for r in _dropped]
    _save_raw(args.out, "relevance-report", relevance_report)

    themes = aggregate(market, load_themes(args.themes))

    first, last, months = measurement_window(rows)
    window = f"{first}…{last} ({months} міс)" if first else "не визначено (немає monthly_searches)"

    if args.json:
        print(json.dumps({
            "window": window, "geo": args.geo, "lang": args.lang,
            "cost": guard.spent, "themes": themes, "rows": market,
            "brand_basket": [b["keyword"] for b in brand], "relevance": relevance_report,
        }, ensure_ascii=False, indent=2))
        return 0

    print(f"Вікно виміру: {window} · гео {args.geo} (location_code={location}) · мова {args.lang}")
    print(f"Пул: {len(keywords)} ключів у {len(batches)} чанк(ах) по ≤{MAX_KEYWORDS_PER_REQUEST}")

    # Друкується ЗАВЖДИ, і без --out теж: там `save_raw` — тихий ноуп, тож
    # stdout лишається єдиним слідом того, чи фільтр узагалі працював.
    print(
        f"Фільтр релевантності: {source} · лишилось {relevance_report['kept']} з "
        f"{relevance_report['total']} (відсіяно {relevance_report['dropped']}, з них "
        f"омонімів {relevance_report['dropped_homonym']}) · бренд-кошик {len(brand)}"
    )
    if patterns:
        print(f"  патерни: {', '.join(patterns)}")
    if note:
        print(f"  ⚠ {note}")
    print()

    if args.themes:
        print("\nТеми болю (агрегація):")
        print("%-28s %10s %8s %13s   %s" % (
            "тема", "обсяг", "запитів", "нижче порога", "intent"))
        for t in themes:
            print("%-28s %10d %8d %13d   %s (%d%%)" % (
                t["theme"], t["volume"], t["queries"], t["below_threshold"],
                t["intent"] or "—", t["intent_share"]))
    else:
        # колись тут мовчки підставлялась карта одного з прогонів й давала хибні теми.
        print("\n⚠ Теми болю: карту тем не передано — агрегацію за темами пропущено. "
              "Склади карту під Job кейсу й передай --themes <файл> "
              "(формат: examples/themes-example.json).")

    money_hdr = f"{'cpc$':>7} {'bid$ lo–hi':>12}"
    if args.intent:
        print(f"{'запит':<32}{'volume':>10} {money_hdr}  {'intent':<16}{'прапорець':<18}")
    else:
        print(f"{'запит':<32}{'volume':>10} {money_hdr}  {'прапорець':<18}")

    if args.cluster:
        clusters = cluster_by_tokens(market)
        ordered = sorted(
            clusters.items(),
            key=lambda kv: -sum(r["volume"] or 0 for r in kv[1]),
        )
        for name, cluster_rows in ordered:
            total = sum(r["volume"] or 0 for r in cluster_rows)
            unmeasured = sum(1 for r in cluster_rows if r["volume"] is None)
            tail = f", з них {unmeasured} нижче порога" if unmeasured else ""
            print(f"\n▸ кластер «{name}» — сума {total}, {len(cluster_rows)} запитів{tail}")
            for row in sort_by_volume(cluster_rows):
                _print_row(row, args.intent)
        print(
            "\nКластери чорнові (спільний перший токен) — напівфабрикат: "
            "семантичне мапування кластера на біль робить скіл, не тул."
        )
    else:
        for row in market:
            _print_row(row, args.intent)

    if brand:
        print(f"\nБренд-кошик (аналіз конкурентів, не попит на біль) — {len(brand)} запитів:")
        for row in sort_by_volume(brand):
            _print_row(row, args.intent)
    print(f"\nВитрачено: ${guard.spent:.3f}")
    return 0


def cmd_expand(args) -> int:
    seeds = [s.strip() for s in args.seeds.split(",") if s.strip()]
    guard = BudgetGuard(PHASE_A_CEILING if args.phase == "a" else DEFAULT_CEILING)
    client = DFSClient(auth=load_credentials())
    keywords = expand_seeds(
        client, seeds, resolve_location(args.geo), args.lang, guard, out_dir=args.out,
    )
    # seed'и лягають ПОРУЧ із пулом: саме з них `measure` бере дефолтні корені
    # фільтра релевантності. Без цього поля seed'и гинуть разом із сесією, а
    # дефолт мовчки з'їжджає на забруднений розширений пул.
    _save_raw(args.out, "expand", {"seeds": seeds, "keywords": keywords})
    print("\n".join(keywords))
    print(f"\nЗнайдено {len(keywords)} унікальних запитів. Витрачено: ${guard.spent:.3f}")
    if args.out:
        # Список у форматі, який приймає `measure --keywords-file`: розширення
        # без цього стику вимагало ручного переписування пулу в comma-string.
        path = pathlib.Path(args.out) / EXPANDED_LIST
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(keywords) + "\n", encoding="utf-8")
        print(f"Список для заміру: {path} → `measure --keywords-file {path}`")
    return 0


def cmd_suggest(args) -> int:
    """Хвіст запитів, що МІСТЯТЬ фразу (`keyword_suggestions`): комірка матриці або назва сутності.

    Пакетом (`--cells-file`) це основний шлях прогону по сутностях: на пілоті
    12.2026 `expand` дав більшість пулу поза темою, `suggest` — увесь пул у темі, і вже з обсягом,
    рядом, CPC і bid (далі `measure --from-suggest`, без повторної оплати обсягу).
    """
    cells = [args.cell] if args.cell else []
    if args.cells_file:
        cells += pathlib.Path(args.cells_file).read_text(encoding="utf-8").splitlines()
    cells = [" ".join(c.split()) for c in cells if c.strip()]
    if not cells:
        raise SystemExit("дай --cell або --cells-file")
    location = resolve_location(args.geo)
    guard = _run_guard(args.out, DEFAULT_CEILING)
    client = None
    keywords, seen = [], set()
    for cell in dict.fromkeys(cells):  # дублікати фраз не купуються двічі
        payload = {"keyword": cell, "location_code": location, "language_code": args.lang, "limit": args.limit}
        if args.min_volume:
            # Labs фільтрує ДО видачі, а платимо за рядок: хвіст нижче порога не купується.
            payload["filters"] = ["keyword_info.search_volume", ">=", args.min_volume]
        name = _suggest_name(cell)
        raw = _reusable(args.out, name, payload)
        if raw is None:
            cost = estimate([(SUGGESTIONS, args.limit)])
            guard.check(cost)  # гейт ПЕРЕД кожною фразою, сукупно на теку прогону
            client = client or DFSClient(auth=load_credentials())
            raw = _post(client, SUGGESTIONS, [payload], args.out, name)
            guard.record(raw.get("cost", cost))
            _save_spend(args.out, guard)
        found = 0
        for task in raw.get("tasks") or []:
            for result in task.get("result") or []:
                for item in (result or {}).get("items") or []:
                    kw = item.get("keyword")
                    if kw and kw.lower() not in seen:
                        seen.add(kw.lower())
                        keywords.append(kw)
                    found += 1
        print(f"{cell}: {found}")
    print(f"\nУнікальних запитів: {len(keywords)} · фраз: {len(cells)} · Витрачено: ${guard.spent - guard.start:.3f}"
          f" (усього по теці прогону ${guard.spent:.3f} зі стелі ${guard.ceiling:.0f})")
    if args.out:
        path = pathlib.Path(args.out) / SUGGESTED_LIST
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(keywords) + "\n", encoding="utf-8")
        print(f"Список: {path} → `measure --from-suggest --out {args.out}`")
    return 0


def cmd_trend(args) -> int:
    keywords = [k.strip() for k in args.keywords.split(",") if k.strip()]
    guard = BudgetGuard(DEFAULT_CEILING)
    client = DFSClient(auth=load_credentials())
    location = resolve_location(args.geo)
    batches, levels, trend_raws = batch_with_anchor(keywords, anchor=args.anchor), [], []

    for i, batch in enumerate(batches):
        cost = estimate([(TRENDS, 0)])
        guard.check(cost)
        raw = _post(client, TRENDS, [{
            "keywords": batch,
            "location_code": location,
            "language_code": args.lang,
            "date_from": args.date_from,
        }], args.out, f"trend-{i}")
        guard.record(raw.get("cost", cost))
        trend_raws.append(raw)
        levels.append(_average_interest(raw, batch))

    ranked, unmeasured = rescale(levels, anchor=args.anchor)
    window = f"з {args.date_from} по сьогодні"
    peaks = peak_months(trend_raws)

    if args.with_volume:
        pool = list(dict.fromkeys([args.anchor] + keywords))
        cost = estimate([(SEARCH_VOLUME, 0)])
        guard.check(cost)
        raw = _post(client, SEARCH_VOLUME, [{
            "keywords": pool, "location_code": location,
            "language_code": args.lang, "search_partners": False,
        }], args.out, "search_volume")
        guard.record(raw.get("cost", cost))
        volumes = {r["keyword"]: r for r in parse_search_volume(raw)}
        rows = combine(ranked, args.anchor, volumes)
        for r in rows:
            r["peak_month"] = peaks.get(r["keyword"])
        _save_raw(args.out, "combined", {"anchor": args.anchor, "window": window, "rows": rows})
        if args.json:
            print(json.dumps({"anchor": args.anchor, "window": window, "rows": rows,
                              "unmeasured": unmeasured, "cost": guard.spent}, ensure_ascii=False, indent=2))
            return 0
        print(f"Вікно Trends: {window} · гео {args.geo} · якір «{args.anchor}»\n")
        print(f"{'запит':<34}{'обсяг Ads':>11}{'оцінка Trends':>15}{'×якоря':>8}{'cpc$':>7}{'bid$ lo–hi':>13}  пік")
        for r in rows:
            vol = "—" if r["volume"] is None else f"{r['volume']:,}"
            est = "—" if r["est_volume"] is None else f"{r['est_volume']:,}"
            bid = "—" if r["bid_low"] is None and r["bid_high"] is None else f"{r['bid_low'] or 0:.2f}–{r['bid_high'] or 0:.2f}"
            cpc = "—" if r["cpc"] is None else f"{r['cpc']:.2f}"
            print(f"{r['keyword']:<34}{vol:>11}{est:>15}{r['index']:>8.2f}{cpc:>7}{bid:>13}  {r['peak_month'] or '—'}")
        for keyword in unmeasured:
            print(f"{keyword:<34}  Trends: не виміряно")
        print("\nОцінка Trends = індекс × обсяг якоря. Сильне розходження з Ads: Ads склеїв варіанти "
              "запиту або Trends округлив дрібний запит до нуля.")
        print(f"\nВитрачено: ${guard.spent:.3f}")
        return 0

    if args.json:
        print(json.dumps({
            "anchor": args.anchor, "window": window,
            "ranked": ranked, "unmeasured": unmeasured, "cost": guard.spent,
        }, ensure_ascii=False, indent=2))
        return 0

    print(
        f"Вікно: {window} · гео {args.geo} "
        f"(location_code={location}) · мова {args.lang} · якір «{args.anchor}»\n"
    )
    for keyword, value in sorted(ranked.items(), key=lambda x: -x[1]):
        mark = "  ← якір" if keyword == args.anchor else ""
        print(f"{keyword:<32}{value:>8.2f}× якоря{mark}")
    for keyword in unmeasured:
        print(f"{keyword:<32}{'—':>8}  не виміряно (жодної числової точки Trends)")
    if unmeasured:
        print(
            "\n«Не виміряно» ≠ 0: Trends не дав жодної числової точки. "
            "Такий термін не ранжується — він не підтверджений і не спростований."
        )
    print(f"\nВитрачено: ${guard.spent:.3f}")
    return 0


def _average_interest(raw: dict, batch: list) -> dict:
    """Середній інтерес по кожному терміну батча. Без даних — `None`, не 0.0.

    Реальна відповідь Trends не носить імені ключового слова в кожній точці —
    зіставлення суто позиційне через `item["keywords"]`: `data[i]["values"][j]`
    відповідає j-му елементу `item["keywords"]`. Порядок береться з відповіді,
    а не з вхідного `batch`, — це гарантований контракт API, а не збіг.

    `missing_data: true` на точці — прапор Google про неповноту вибірки, а не
    "значення відсутнє": точка все одно несе реальне число і рахується нарівні
    з іншими. А ось конкретний `None` усередині `values` для окремого терміну
    виключається з рахунку САМЕ для цього терміну (не тягне його середнє до
    нуля і не зупиняє рахунок для інших термінів тієї самої точки).

    Якщо для терміну взагалі немає жодної точки з числом (`data` порожній або
    всі значення `None`) — фолбек на готове (округлене) поле `averages` за тим
    самим позиційним індексом; це наближення, а не заміна `data`. Якщо немає
    й `averages` (або термін узагалі відсутній у відповіді) — значення лишається
    `None`. Дефолт 0.0 тут фабрикував би доказ: `trend` — єдиний спосіб врятувати
    кластер із `below_threshold`, тобто нуль друкувався б саме на тих рідкісних
    болях, заради яких другий шар і запускають.
    """
    out = {k: None for k in batch}
    for task in raw.get("tasks") or []:
        for result in task.get("result") or []:
            for item in result.get("items") or []:
                keywords = item.get("keywords") or []
                sums = [0.0] * len(keywords)
                counts = [0] * len(keywords)
                for point in item.get("data") or []:
                    for i, value in enumerate(point.get("values") or []):
                        if i < len(keywords) and value is not None:
                            sums[i] += value
                            counts[i] += 1
                averages = item.get("averages") or []
                for i, keyword in enumerate(keywords):
                    if keyword not in out:
                        continue
                    if counts[i]:
                        out[keyword] = sums[i] / counts[i]
                    elif i < len(averages) and averages[i] is not None:
                        out[keyword] = float(averages[i])
    return out


def cmd_verify(args) -> int:
    from sdm.verify import check_hard, check_soft, render
    hard = check_hard(args.run_dir, runs_path=args.runs or None)
    soft = check_soft(args.artifact) if args.artifact else []
    text, code = render(hard, soft)
    print(text)
    return code


def cmd_advertisers(args) -> int:
    """Пошук advertiser_id у Ads Transparency за назвою юрособи/бренду.
    Шукати по назві, не по домену: домен дає 40102 No Search Results (перевірено живим викликом)."""
    payload = {"keyword": args.query}
    if args.geo:
        payload["location_code"] = resolve_location(args.geo)
    client = DFSClient(auth=load_credentials())
    raw = _post(client, ADVERTISERS, [payload], args.out, f"advertisers-{args.query}")
    rows = parse_advertisers(raw)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print(f"{'advertiser_id':<24} {'оголошень':>9}  {'верифік.':<8} назва")
    for r in rows:
        ads = "—" if r["approx_ads"] is None else str(r["approx_ads"])
        print(f"{r['advertiser_id'] or '—':<24} {ads:>9}  {'так' if r['verified'] else '':<8} {r['name']}")
    print(f"\nВитрачено: ${raw.get('cost', 0):.4f}")
    return 0


def cmd_ads(args) -> int:
    """Креативи рекламодавця з Ads Transparency: формати, тривалість показу, активні.
    Грошей (spend, показів) для комерційної реклами США Transparency НЕ дає."""
    ids = [a for a in (args.advertiser_ids or "").split(",") if a]
    if sum(map(bool, (ids, args.target, args.brand))) != 1:
        raise SystemExit("дай рівно одне: --advertiser-ids, --target <домен> або --brand <ключ мапи>")
    if ids:
        queries, label = [{"advertiser_ids": ids}], ids[0]
    else:
        domains = brand_domains(args.brand) if args.brand else [args.target]
        queries, label = [{"target": d} for d in domains], (args.brand or args.target)
    # Стеля depth віддає НАЙСВІЖІШІ креативи; розріз по платформах дістає старих довгожителів.
    platforms = PLATFORMS if args.split_platforms else [args.platform]
    guard = BudgetGuard(DEFAULT_CEILING)
    client = DFSClient(auth=load_credentials())
    location = resolve_location(args.geo) if args.geo else None
    raws = []
    for q in queries:
        for plat in platforms:
            payload = dict(q, depth=args.depth)
            if location:
                payload["location_code"] = location
            if plat:
                payload["platform"] = plat
            if args.format:
                payload["format"] = args.format
            cost = estimate([(ADS_SEARCH, args.depth)])
            guard.check(cost)
            who = q.get("target") or q["advertiser_ids"][0]
            name = f"ads-{who}-{plat or 'all'}-{args.geo or 'anywhere'}".replace(" ", "_")
            try:
                raw = _post(client, ADS_SEARCH, [payload], args.out, name)
            except DFSError as err:
                if "40102" in str(err):  # No Search Results — порожній зріз, не збій
                    continue
                raise
            guard.record(raw.get("cost", cost))
            raws.append(raw)
    name = f"ads-{label}-{'split' if args.split_platforms else (args.platform or 'all')}-{args.geo or 'anywhere'}".replace(" ", "_")
    summary = summarize_ads(merge_raws(raws), today=args.today)
    if args.read:
        summary["read"] = _read_creatives(summary, args.read, args.out)
    _save_raw(args.out, f"{name}-summary", summary)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    capped = "" if args.split_platforms or len(queries) > 1 else (", упертись у стелю" if summary["ads"] >= args.depth else "")
    print(f"Оголошень: {summary['ads']} (depth={args.depth} на зріз, зрізів {len(raws)}{capped})")
    print(f"Формати: {summary['formats']}")
    print(f"Перший показ: {summary['first_shown_min']} · останній: {summary['last_shown_max']}")
    print(f"Активні за 30 днів: {summary['active_30d']} · крутяться ≥90 днів: {summary['long_running_90d']}")
    print("Нові креативи за місяцем першого показу:", summary["by_first_month"])
    print("\nНайдовші (довгий показ ≈ креатив окупається):")
    for a in summary["longest"]:
        print(f"  {a['days']:>4} дн  {a['format']:<6} {a['first_shown'][:10]}…{a['last_shown'][:10]}  {a['url']}")
    for r in summary.get("read") or []:
        print(f"\n  [{r['format']}, {r['days']} дн] {r.get('headline') or r.get('error')}")
        for k in ("description", "offer", "price", "angle", "cta"):
            if r.get(k):
                print(f"     {k}: {r[k]}")
    print(f"\nВитрачено: ${guard.spent:.4f} (DataForSEO; читання Gemini рахується окремо)")
    return 0


PLATFORMS = ["google_search", "youtube", "google_play", "google_maps", "google_shopping"]


RETRIES, RETRY_WAIT = 3, 15   # ads-batch: повтори тимчасових HTTP/мережевих помилок, пауза 15 / 30 / 45 с


def cmd_ads_batch(args) -> int:
    """Ads Transparency для СПИСКУ доменів: окремий запит на кожен формат (--formats image,video — усе, крім текстової
    реклами). Окремий формат не дає текстовим оголошенням забити стелю depth.

    Продовжує після обриву: відповідь, що вже лежить у `<out>/raw/`, не оплачується вдруге; порожня видача (40102)
    лишає маркер `-EMPTY`. Стеля бюджету — сукупна на теку (`raw/spend.json`). Таблиця `ads-batch.csv` будується
    з диска, тож після продовження вона повна.
    """
    import threading  # noqa: PLC0415
    fmts = [f for f in args.formats.split(",") if f]
    if not fmts or set(fmts) - set(FORMATS):
        raise SystemExit(f"--formats: лише {', '.join(FORMATS)} через кому")
    if not args.out:
        raise SystemExit("--out обов'язковий: без теки прогону нема ні продовження, ні стелі бюджету")
    domains = read_targets(pathlib.Path(args.targets_file).read_text(encoding="utf-8"))
    raw_dir = pathlib.Path(args.out) / "raw"
    guard, lock, stop = _run_guard(args.out, args.budget), threading.Lock(), threading.Event()
    client = DFSClient(auth=load_credentials())
    location = resolve_location(args.geo) if args.geo else None
    reserve = estimate([(ADS_SEARCH, args.depth)])
    done = {"api": 0, "cache": 0, "empty": 0, "failed": 0}

    def have(name):
        return (raw_dir / f"{name}.json").exists() or (raw_dir / f"{name}-EMPTY.json").exists()

    def one(dom, fmt):
        name = batch_name(dom, fmt, args.geo, args.platform)
        if have(name):
            return "cache"
        if stop.is_set():
            return "skipped"
        with lock:                       # резерв під найдорожчий випадок, потім — фактичний cost
            try:
                guard.check(reserve)
            except BudgetExceeded as err:
                stop.set()
                print(f"⛔ {err}", flush=True)
                return "skipped"
            guard.record(reserve)
        payload = {"target": dom, "depth": args.depth, "format": fmt}
        if args.platform:
            payload["platform"] = args.platform
        if location:
            payload["location_code"] = location
        for attempt in range(RETRIES + 1):
            try:
                raw = _post(client, ADS_SEARCH, [payload], args.out, name)
                actual, res = raw.get("cost", reserve), "api"
            except DFSError as err:
                actual = float((err.body or {}).get("cost") or 0)
                if "40102" in str(err):      # No Search Results — домен не крутить цей формат
                    _save_raw(args.out, f"{name}-EMPTY", {"cost": actual, "error": str(err)})
                    res = "empty"
                else:
                    print(f"  ! {dom} {fmt}: {err}", flush=True)
                    res = "failed"
            except OSError as err:           # HTTPError (402/429/5xx), URLError, TimeoutError — тимчасове
                # епізодичний 40200 «Payment Required» (HTTP 402, cost 0) при двох сесіях на одному ключі
                # і таймаут мережі падали трасою на ВЕСЬ прогін, таблиця зібраного не дописувалась
                code = getattr(err, "code", None)
                if attempt < RETRIES and (code is None or code in (402, 429) or code >= 500):
                    time.sleep(RETRY_WAIT * (attempt + 1))
                    continue
                print(f"  ! {dom} {fmt}: {err}", flush=True)
                actual, res = 0.0, "failed"
            break
        with lock:
            guard.spent = round(guard.spent - reserve + actual, 6)
            _save_spend(args.out, guard)
        return res

    jobs = [(d, f) for d in domains for f in fmts]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for i, res in enumerate(pool.map(lambda j: one(*j), jobs), 1):
            if res in done:
                done[res] += 1
            if i % 100 == 0:
                print(f"  {i}/{len(jobs)} · витрачено ${guard.spent:.3f}", flush=True)

    rows = []
    for dom in domains:
        per = {}
        for f in fmts:
            name = batch_name(dom, f, args.geo, args.platform)
            p = raw_dir / f"{name}.json"
            if p.exists():
                per[f] = json.loads(p.read_text())
            elif (raw_dir / f"{name}-EMPTY.json").exists():
                per[f] = None
        if len(per) == len(fmts):
            rows.append(batch_row(dom, per, args.depth, today=args.today))
    out_csv = pathlib.Path(args.out) / (f"ads-batch-{args.platform}.csv" if args.platform else "ads-batch.csv")
    if rows:
        with open(out_csv, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, list(rows[0].keys()), delimiter=";")
            w.writeheader()
            w.writerows(rows)
    any_ads = sum(any(r[f"{f}_ads"] for f in fmts) for r in rows)
    print(f"доменів {len(domains)}, зібрано повністю {len(rows)} → {out_csv}")
    print(f"запитів: нових {done['api'] + done['empty']} (з них порожніх {done['empty']}), з кешу {done['cache']}, "
          f"помилок {done['failed']}")
    print(f"мають креативи {'/'.join(fmts)}: {any_ads} · " +
          " · ".join(f"{f}: {sum(r[f + '_ads'] > 0 for r in rows)} (у стелі {sum(r[f + '_capped'] for r in rows)})" for f in fmts))
    print(f"Витрачено за теку: ${guard.spent:.4f} (стеля ${args.budget})")
    return 1 if stop.is_set() or done["failed"] else 0


def _read_creatives(summary: dict, n: int, out_dir: str) -> list:
    """Читає N найдовших креативів Gemini. Кеш за creative_id у raw/vision-*.json."""
    from sdm.vision import fetch_image, read_creative
    key, rows = load_gemini_key(), []
    for ad in [a for a in summary["longest_all"] if a.get("image_url")][:n]:
        cache = pathlib.Path(out_dir or ".") / "raw" / f"vision-{ad['creative_id']}.json"
        if out_dir and cache.exists():
            read = json.loads(cache.read_text())
        else:
            try:
                img, mime = fetch_image(ad["image_url"])
                read = read_creative(img, mime, key)
            except Exception as err:  # noqa: BLE001 — один битий креатив не валить решту
                read = {"error": str(err)[:120]}
            _save_raw(out_dir, f"vision-{ad['creative_id']}", read)
        rows.append({**{k: ad[k] for k in ("creative_id", "format", "days", "url")}, **read})
    return rows


def cmd_spyfu(args) -> int:
    """SpyFu через treg. Оцінки-моделі, не дані Google."""
    from sdm import spyfu
    domains = brand_domains(args.brand)[:1] if args.brand else [args.domain]
    if not domains[0]:
        raise SystemExit("дай --domain або --brand")
    guard = BudgetGuard(DEFAULT_CEILING)
    cost = spyfu.estimate(args.kind, args.rows)
    guard.check(cost)
    extra = {"keywordFilter": args.keyword_filter} if args.keyword_filter and args.kind == "history" else {}
    if args.kind == "paid":
        # Без фільтра топ за обсягом у великого рекламодавця — ретейл (`sephora`, `gnc`):
        # пілотний прогін. `sortBy=MonthlyCost` API не приймає (400).
        if args.include:
            extra["includeTerms"] = args.include
        if args.exclude:
            extra["excludeTerms"] = args.exclude
    try:
        body = spyfu.call(args.kind, domains[0], args.rows, args.country, extra)
    except spyfu.TregError as err:
        raise SystemExit(f"SpyFu: {err}")
    guard.record(cost)
    name = f"spyfu-{args.kind}-{domains[0]}-{args.country.lower()}" + (f"-inc-{args.include}" if args.include else "")
    _save_raw(args.out, name, body)
    rows = spyfu.summarize(args.kind, body)
    if args.json:
        print(json.dumps({"domain": domains[0], "kind": args.kind, "total": body.get("totalMatchingResults"),
                          "rows": rows}, ensure_ascii=False, indent=2))
        return 0
    total = body.get("totalMatchingResults")
    print(f"SpyFu {args.kind} · {domains[0]} · {args.country}" + (f" · усього {total:,}" if total else ""))
    print("(модель SpyFu: обсяг × CTR × CPC, не дані Google)\n")
    for r in rows:
        if args.kind == "paid":
            print(f"{r['keyword']:<36}{r['volume'] or 0:>10,}  cpc {r['cpc_exact'] or 0:>5.2f}  ${r['cost_month'] or 0:>10,.0f}/міс  конкурентів {r['rivals']}")
        elif args.kind == "history":
            print(f"{r['date']}  поз.{r['position']}  {r['title']}\n    {r['body'][:140]}\n    ключі: {', '.join(r['keywords'][:8])}")
        elif args.kind == "overview":
            print(f"{r['month']}  бюджет ${r['budget_month'] or 0:,}/міс · платних кліків {r['paid_clicks'] or 0:,} · платних ключів {r['paid_keywords'] or 0:,}")
        else:
            print(f"{r['domain']:<40} спільних платних ключів {r['common_keywords']}")
    print(f"\nВитрачено: ≈${guard.spent:.4f} (treg)")
    return 0


SERP_CSV = "serp.csv"
SERP_KEYS = ("keyword", "location_code", "language_code", "device", "depth")


def cmd_serp(args) -> int:
    """Перша сторінка видачі на кожен запит: органіка (справжні домени) + товарна реклама.

    Текстову рекламу скрейпер не бачить (проба 12.2026) — «хто купує ключ» звідси не зібрати,
    лише хто стоїть в органіці і хто продає через Shopping. Деталі — `sdm/serp.py`.
    """
    keywords = _read_keywords(args)
    if not keywords:
        raise SystemExit("дай --keywords або --keywords-file")
    if not args.out:
        raise SystemExit("serp потребує --out: сирі відповіді й serp.csv лягають туди")
    location = resolve_location(args.geo)
    pages = max(1, -(-args.depth // PAGE))
    payloads, raws = {}, {}
    for kw in keywords:
        payload = {"keyword": kw, "location_code": location, "language_code": args.lang,
                   "device": args.device, "depth": args.depth}
        raw = _reusable(args.out, serp_name(kw), payload, keys=SERP_KEYS)
        if raw is None:
            payloads[kw] = payload
        else:
            raws[kw] = raw
    guard = _run_guard(args.out, args.ceiling)
    unit = estimate([(SERP, 0)]) * pages
    guard.check(unit * len(payloads))  # гейт на весь прогін ДО першого виклику
    failed = []
    if payloads:
        client = DFSClient(auth=load_credentials())
        with concurrent.futures.ThreadPoolExecutor(args.workers) as ex:
            futures = {ex.submit(_post, client, SERP, [p], args.out, serp_name(kw)): kw
                       for kw, p in payloads.items()}
            for fut in concurrent.futures.as_completed(futures):
                kw = futures[fut]
                try:
                    raws[kw] = fut.result()
                    guard.record(raws[kw].get("cost", unit))
                except DFSError as err:
                    failed.append((kw, str(err)))
                _save_spend(args.out, guard)
    rows = [r for kw in keywords if kw in raws for r in parse_serp(raws[kw])]
    path = pathlib.Path(args.out) / SERP_CSV
    cols = ["keyword", "type", "rank", "domain", "seller", "price", "title"]
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, cols, delimiter=";")
        w.writeheader()
        w.writerows({k: ("" if r[k] is None else r[k]) for k in cols} for r in rows)
    organic = {}
    for r in rows:
        if r["type"] == "organic" and r["domain"]:
            organic.setdefault(r["domain"], set()).add(r["keyword"])
    print(f"Запитів: {len(keywords)} · куплено {len(payloads) - len(failed)} · з диска {len(keywords) - len(payloads)}"
          f" · впало {len(failed)} · Витрачено ${guard.spent - guard.start:.3f} (тека ${guard.spent:.3f})")
    for kw, err in failed:
        print(f"  ✗ {kw}: {err}")
    print(f"Рекламних (paid) рядків: {sum(r['type'] == 'paid' for r in rows)} · shopping: "
          f"{sum(r['type'] == 'shopping' for r in rows)}")
    for d, ks in sorted(organic.items(), key=lambda kv: -len(kv[1]))[:15]:
        print(f"  {len(ks):>4}  {d}")
    print(f"Рядки: {path}")
    return 1 if failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m sdm.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("doctor")
    p.add_argument("--out", default="", help="куди покласти сиру відповідь user_data (прайс-дерево)")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("cost")
    p.add_argument("--seeds", type=int, default=10)
    p.add_argument("--cells", type=int, default=0, help="прогін через suggest: скільки фраз (сутностей/комірок)")
    p.add_argument("--limit", type=int, default=1000, help="suggest: максимум результатів на фразу")
    p.add_argument("--intent-pool", dest="intent_pool", type=int, default=0,
                   help="suggest-прогін: скільки ключів піде в живий intent")
    p.add_argument(
        "--pool", type=int, default=EXPECTED_RESULTS,
        help=f"скільки ключів піде в measure; чанкується по {MAX_KEYWORDS_PER_REQUEST}",
    )
    p.add_argument("--geo", required=True)
    p.add_argument("--phase", choices=["a", "b"], default="b")
    p.add_argument("--out", default="", help="куди покласти cost-estimate.json (для verify)")
    p.set_defaults(fn=cmd_cost)

    p = sub.add_parser("measure")
    p.add_argument("--keywords", default="", help="через кому")
    p.add_argument(
        "--keywords-file", dest="keywords_file", default="",
        help="файл, по одному терміну на рядок — те, що пише `expand --out` (expanded.txt)",
    )
    p.add_argument("--geo", required=True)
    p.add_argument("--lang", required=True)
    p.add_argument("--brands", default="")
    p.add_argument("--phase", choices=["a", "b"], default="b")
    p.add_argument("--out", default="")
    p.add_argument(
        "--intent", action=argparse.BooleanOptionalAction, default=True,
        help="intent-розподіл обов'язковий за спекою §5 п.3; --no-intent для дешевого смоуку",
    )
    p.add_argument(
        "--cluster", action=argparse.BooleanOptionalAction, default=True,
        help="чорнове групування виводу за спільним першим токеном (спека §4.1); --no-cluster для пласкої таблиці",
    )
    p.add_argument("--relevance", default=None,
                   help="патерни через кому; типово — корені seed'ів із <out>/raw/expand.json "
                        "(нема seed'ів → фільтр не вмикається, і це друкується); "
                        "\"\" вимикає фільтр явно")
    p.add_argument("--no-stopwords", action="store_true", help="не застосовувати стоп-лист омонімів мови")
    p.add_argument("--themes", default=None, help="файл карти тем під Job кейсу; без нього агрегація за темами пропускається")
    p.add_argument("--from-suggest", dest="from_suggest", action="store_true",
                   help="рядки з <--out>/raw/suggest-*.json замість платного search_volume")
    p.add_argument("--intent-min-volume", dest="intent_min_volume", type=int, default=0,
                   help="живий intent лише для запитів з обсягом ≥ N (0 = для всіх)")
    p.add_argument("--json", action="store_true", help="машиночитаний вивід замість таблиці")
    p.set_defaults(fn=cmd_measure)

    p = sub.add_parser("expand")
    p.add_argument("--seeds", required=True, help="через кому")
    p.add_argument("--geo", required=True)
    p.add_argument("--lang", required=True)
    p.add_argument("--phase", choices=["a", "b"], default="a")
    p.add_argument("--out", default="")
    p.set_defaults(fn=cmd_expand)

    p = sub.add_parser("serp", help="перша сторінка видачі: органіка + товарна реклама")
    p.add_argument("--keywords", default="", help="через кому")
    p.add_argument("--keywords-file", dest="keywords_file", default="", help="запит на рядок")
    p.add_argument("--geo", required=True)
    p.add_argument("--lang", required=True)
    p.add_argument("--device", choices=["desktop", "mobile"], default="desktop")
    p.add_argument("--depth", type=int, default=10, help="результатів; ціна — за кожні 10")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--ceiling", type=float, default=DEFAULT_CEILING, help="стеля на теку прогону, $")
    p.add_argument("--out", default="")
    p.set_defaults(fn=cmd_serp)

    p = sub.add_parser("suggest")
    p.add_argument("--cell", default="", help="дослівне формулювання L2/L3 або назва сутності")
    p.add_argument("--cells-file", dest="cells_file", default="", help="фраза на рядок")
    p.add_argument("--limit", type=int, default=1000, help="максимум результатів на фразу (це і є ціна)")
    p.add_argument("--min-volume", dest="min_volume", type=int, default=0,
                   help="лише запити з обсягом ≥ N (фільтр Labs до видачі; ховає ранні малі сигнали)")
    p.add_argument("--geo", required=True)
    p.add_argument("--lang", required=True)
    p.add_argument("--out", default="")
    p.set_defaults(fn=cmd_suggest)

    p = sub.add_parser("trend")
    p.add_argument("--keywords", required=True)
    p.add_argument("--anchor", required=True, help="частотний термін, присутній у кожному батчі")
    p.add_argument("--geo", required=True)
    p.add_argument("--lang", required=True)
    p.add_argument("--date-from", dest="date_from", default="2025-08-01")
    p.add_argument("--with-volume", dest="with_volume", action="store_true",
                   help="+ один search_volume (USD 0.09): зведена таблиця обсяг/оцінка Trends/CPC/пік")
    p.add_argument("--out", default="")
    p.add_argument("--json", action="store_true", help="машиночитаний вивід замість таблиці")
    p.set_defaults(fn=cmd_trend)

    p = sub.add_parser("advertisers", help="Ads Transparency: advertiser_id за назвою")
    p.add_argument("--query", required=True, help="назва юрособи/бренду, не домен")
    p.add_argument("--geo", default="")
    p.add_argument("--out", default="")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_advertisers)

    p = sub.add_parser("ads", help="Ads Transparency: креативи рекламодавця")
    p.add_argument("--advertiser-ids", dest="advertiser_ids", default="", help="через кому")
    p.add_argument("--target", default="", help="домен рекламодавця замість id")
    p.add_argument("--brand", default="", help="ключ із sdm/data/advertisers.json — усі домени бренду")
    p.add_argument("--split-platforms", dest="split_platforms", action="store_true",
                   help="окремий запит на кожну платформу: обходить стелю depth (дорожче в ~5 разів)")
    p.add_argument("--read", type=int, default=0, help="прочитати Gemini N найдовших креативів")
    p.add_argument("--geo", default="", help="порожньо = anywhere")
    p.add_argument("--platform", default="",
                   choices=["", "google_search", "google_play", "youtube", "google_maps", "google_shopping"])
    p.add_argument("--depth", type=int, default=120)
    p.add_argument("--format", default="", choices=["", "text", "image", "video"], help="порожньо = усі формати")
    p.add_argument("--today", default=None, help="YYYY-MM-DD для «активні за 30 днів»; типово сьогодні")
    p.add_argument("--out", default="")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_ads)

    p = sub.add_parser("ads-batch", help="Ads Transparency для списку доменів, окремо по форматах; продовжує після обриву")
    p.add_argument("--targets-file", dest="targets_file", required=True, help="домен на рядок, # — коментар")
    p.add_argument("--formats", default="image,video", help="через кому з text,image,video; типово все, крім text")
    p.add_argument("--platform", default="", choices=["", "google_search", "google_play", "youtube", "google_maps", "google_shopping"],
                   help="лише один майданчик (напр. google_shopping — щоб відняти картки Shopping з image); таблиця ads-batch-<майданчик>.csv")
    p.add_argument("--geo", default="", help="порожньо = anywhere")
    p.add_argument("--depth", type=int, default=120)
    p.add_argument("--budget", type=float, default=15.0, help="сукупна стеля USD на теку прогону")
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--today", default=None)
    p.add_argument("--out", default="")
    p.set_defaults(fn=cmd_ads_batch)

    p = sub.add_parser("spyfu", help="SpyFu через treg: paid | history | overview | rivals")
    p.add_argument("kind", choices=["paid", "history", "overview", "rivals"])
    p.add_argument("--domain", default="")
    p.add_argument("--brand", default="", help="ключ мапи; береться ПЕРШИЙ (поточний) домен")
    p.add_argument("--rows", type=int, default=10, help="рядків (для overview — місяців); це і є ціна")
    p.add_argument("--country", default="US")
    p.add_argument("--keyword-filter", dest="keyword_filter", default="", help="history: лише оголошення на ключах з цим словом")
    p.add_argument("--include", default="", help="paid: лише ключі з цими словами (includeTerms)")
    p.add_argument("--exclude", default="", help="paid: без ключів з цими словами (excludeTerms)")
    p.add_argument("--out", default="")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_spyfu)

    p = sub.add_parser("verify")
    p.add_argument("run_dir")
    p.add_argument("--artifact", default=None)
    p.add_argument("--runs", default=None, help="шлях до RUNS.md; типово поруч із пакетом sdm")
    p.set_defaults(fn=cmd_verify)

    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
