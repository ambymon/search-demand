"""SpyFu через treg: платні ключі домену, історія оголошень з ключами, бюджет, конкуренти.

Цифри SpyFu — МОДЕЛЬ (обсяг × CTR × CPC), не дані Google. Брати для «хто і на що»,
а ціну кліку — з `measure` (CPC SpyFu нижчий за Keyword Planner у рази, 11.2026).
Спільний ключ treg вигорав (09.2026: 503 provider_capacity_unavailable) — не будувати
на ньому щоденний cron без фолбеку.
"""
import json
import subprocess

# endpoint treg -> (параметр домену, ціна за рядок USD, параметр кількості рядків)
ENDPOINTS = {
    "paid": ("spyfu.google.domain.paid_keywords", "query", 0.002, "pageSize"),
    "history": ("spyfu.google.domain.ad_history", "domain", 0.003, "pageSize"),
    "overview": ("spyfu.google.domain.overview", "domain", 0.001, "pastNMonths"),
    "rivals": ("spyfu.google.domain.ppc_competitors", "domain", 0.0002, "pageSize"),
}


class TregError(Exception):
    pass


def estimate(kind: str, rows: int) -> float:
    return round(ENDPOINTS[kind][2] * rows, 6)


def parse_stdout(text: str) -> dict:
    """stdout `treg call` = JSON + службові рядки `treg: charged …` → лише JSON."""
    start = text.find("{")
    if start < 0:
        raise TregError(text.strip()[:300] or "порожня відповідь treg")
    body, _ = json.JSONDecoder().raw_decode(text[start:])
    if "detail" in body and "results" not in body:
        raise TregError(json.dumps(body["detail"], ensure_ascii=False)[:300])
    return body


def call(kind: str, domain: str, rows: int, country: str = "US", extra: dict = None, runner=None) -> dict:
    endpoint, dom_param, _, rows_param = ENDPOINTS[kind]
    params = {dom_param: domain, "countryCode": country, rows_param: rows, **(extra or {})}
    argv = ["treg", "call", endpoint]
    for k, v in params.items():
        argv += ["-p", f"{k}={v}"]
    run = runner or (lambda a: subprocess.run(a, capture_output=True, text=True, timeout=180))
    out = run(argv)
    text = (out.stdout or "") + (out.stderr or "")
    if "not signed in" in text:
        raise TregError("treg не залогінений: `treg login --token <токен>`")
    if "provider_capacity_unavailable" in text:
        raise TregError("спільний ключ SpyFu у treg вичерпано — повтори пізніше або свій ключ")
    return parse_stdout(out.stdout or text)


def summarize(kind: str, body: dict) -> list:
    res = body.get("results") or []
    if kind == "paid":
        return [{"keyword": r.get("keyword"), "volume": r.get("searchVolume"),
                 "cpc_exact": r.get("exactCostPerClick"), "cost_month": r.get("exactMonthlyCost"),
                 "rivals": r.get("paidCompetitors")} for r in res]
    if kind == "history":
        return [{"date": str(r.get("searchDateId")), "title": r.get("title"),
                 "body": (r.get("body") or "").split("\\n")[0], "keywords": r.get("keywords") or [],
                 "position": r.get("position")} for r in res]
    if kind == "overview":
        return [{"month": f"{r.get('searchYear')}-{r.get('searchMonth'):02d}" if r.get("searchMonth") else None,
                 "budget_month": r.get("monthlyBudget"), "paid_clicks": r.get("monthlyPaidClicks"),
                 "paid_keywords": r.get("totalAdsPurchased"), "organic_clicks": r.get("monthlyOrganicClicks")}
                for r in res]
    return [{"domain": r.get("domain"), "common_keywords": r.get("commonTerms")} for r in res]
