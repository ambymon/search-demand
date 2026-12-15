"""`sdm serp` — хто стоїть в органіці й у товарній рекламі на запит.

Проба: DataForSEO `serp/google/organic/live/advanced` віддає більшість органічних посилань
через редирект `google.com/goto?url=…`, і поле `domain` = google.com. Справжній домен — у breadcrumb.
Текстової реклами (`paid`) у видачі скрейпера нема навіть на «car insurance quotes»; товарна
(`shopping`) приходить на запитах із наміром купити.
"""
import json
import pathlib

import pytest

from sdm.cli import main
from sdm.serp import SERP, parse_serp, serp_domain, serp_name

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
RAW = json.loads((FIXTURES / "us_serp_buy_nmn.json").read_text())


def test_organic_domain_comes_from_breadcrumb_when_link_is_google_redirect():
    organic = [r for r in parse_serp(RAW) if r["type"] == "organic"]
    domains = [r["domain"] for r in organic]
    assert "google.com" not in domains
    assert {"amazon.com", "vitaminshoppe.com", "brand-f.example", "iherb.com"} <= set(domains)


def test_organic_rank_is_position_among_organic_results():
    organic = [r for r in parse_serp(RAW) if r["type"] == "organic"]
    assert [r["rank"] for r in organic] == list(range(1, len(organic) + 1))
    assert all(r["keyword"] == "buy nmn" for r in organic)


def test_shopping_rows_carry_seller_price_and_rank():
    shop = [r for r in parse_serp(RAW) if r["type"] == "shopping"]
    sellers = [r["seller"] for r in shop]
    assert sellers[:2] == ["Brand G", "Brand H"]
    assert "Brand D" in sellers
    assert shop[0]["price"] == 50 and shop[0]["rank"] == 1


@pytest.mark.parametrize("item,expected", [
    ({"domain": "google.com", "url": "https://google.com/goto?url=x", "breadcrumb": "222.8K+ views"}, None),
    ({"domain": "google.com", "url": "https://google.com/goto?url=x",
      "breadcrumb": "https://www.youtube.com · Apr 16, 2024"}, "youtube.com"),
    ({"domain": "google.com", "url": "https://google.com/goto?url=x",
      "breadcrumb": "https://pmc.ncbi.nlm.nih.gov › articles › PMC1"}, "pmc.ncbi.nlm.nih.gov"),
    ({"domain": "www.brand-e.example", "url": "https://www.brand-e.example/", "breadcrumb": None}, "brand-e.example"),
])
def test_serp_domain_handles_redirects_videos_and_plain_links(item, expected):
    assert serp_domain(item) == expected


def test_serp_name_differs_for_hyphen_and_space_and_is_file_safe():
    a, b = serp_name("bpc-157"), serp_name("bpc 157")
    assert a != b
    assert "/" not in serp_name("c15:0 / brand-x") and ":" not in serp_name("c15:0")


def _paid_raw(tmp_path, keyword):
    raw = json.loads(json.dumps(RAW))
    raw["tasks"][0]["data"]["keyword"] = keyword
    (tmp_path / "raw").mkdir(parents=True, exist_ok=True)
    (tmp_path / "raw" / f"{serp_name(keyword)}.json").write_text(json.dumps(raw))


def test_serp_reuses_paid_response_and_writes_csv(tmp_path, monkeypatch):
    _paid_raw(tmp_path, "buy nmn")
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: pytest.fail("купує вже оплачене"))
    rc = main(["serp", "--keywords", "buy nmn", "--geo", "US", "--lang", "en", "--out", str(tmp_path)])
    assert rc == 0
    lines = (tmp_path / "serp.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0].split(";")[:4] == ["keyword", "type", "rank", "domain"]
    assert any(";shopping;" in l and "Brand G" in l for l in lines)


def test_serp_buys_one_task_per_post_and_saves_raw(tmp_path, monkeypatch):
    calls = []

    def fake_post(self, endpoint, payload):
        calls.append((endpoint, payload))
        raw = json.loads(json.dumps(RAW))
        raw["tasks"][0]["data"].update(payload[0])
        return raw

    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", fake_post)
    kws = tmp_path / "kw.txt"
    kws.write_text("buy nmn\nnmn powder\nbuy nmn\n", encoding="utf-8")
    rc = main(["serp", "--keywords-file", str(kws), "--geo", "US", "--lang", "en", "--out", str(tmp_path)])
    assert rc == 0
    assert sorted(p[0]["keyword"] for _, p in calls) == ["buy nmn", "nmn powder"]
    assert all(e == SERP and len(p) == 1 and p[0]["depth"] == 10 and p[0]["location_code"] == 2840
               for e, p in calls)
    assert (tmp_path / "raw" / f"{serp_name('nmn powder')}.json").exists()
    assert json.loads((tmp_path / "raw" / "spend.json").read_text())["total"] > 0


def test_serp_budget_gate_fires_before_any_call(tmp_path, monkeypatch):
    from sdm.budget import BudgetExceeded
    called = []
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", lambda self, e, p: called.append(e) or RAW)
    with pytest.raises(BudgetExceeded):
        main(["serp", "--keywords", "a,b,c", "--geo", "US", "--lang", "en", "--out", str(tmp_path),
              "--ceiling", "0.003"])
    assert called == []
