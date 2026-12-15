from sdm.ads import parse_advertisers, summarize_ads
from sdm.budget import estimate
from sdm.ads import ADS_SEARCH
from sdm.normalize import parse_search_volume


def _raw(items):
    return {"cost": 0.006, "tasks": [{"status_code": 20000, "result": [{"items": items}]}]}


def test_summarize_counts_formats_duration_and_activity():
    raw = _raw([
        {"creative_id": "a", "format": "video", "first_shown": "2026-01-01 10:00:00 +00:00",
         "last_shown": "2026-11-20 10:00:00 +00:00", "url": "u1"},
        {"creative_id": "b", "format": "image", "first_shown": "2026-09-01 10:00:00 +00:00",
         "last_shown": "2026-09-10 10:00:00 +00:00", "url": "u2"},
    ])
    s = summarize_ads(raw, today="2026-11-30")
    assert s["ads"] == 2
    assert s["formats"] == {"video": 1, "image": 1}
    assert s["active_30d"] == 1
    assert s["long_running_90d"] == 1
    assert s["longest"][0]["creative_id"] == "a"
    assert s["by_first_month"] == {"2026-01": 1, "2026-09": 1}


def test_summarize_empty_result_is_not_an_error():
    s = summarize_ads({"tasks": [{"status_code": 20000, "result": [{"items": None}]}]}, today="2026-11-30")
    assert s["ads"] == 0 and s["first_shown_min"] is None


def test_parse_advertisers_sorted_by_ads():
    raw = _raw([{"advertiser_id": "X", "title": "Small", "approx_ads_count": 3},
                {"advertiser_id": "Y", "title": "Big", "approx_ads_count": 900, "verified": True}])
    rows = parse_advertisers(raw)
    assert [r["advertiser_id"] for r in rows] == ["Y", "X"] and rows[0]["verified"]


def test_ads_search_price_matches_measured_cost():
    assert round(estimate([(ADS_SEARCH, 120)]), 4) == 0.006


def test_search_volume_exposes_bid_range():
    raw = {"tasks": [{"result": [{"keyword": "k", "search_volume": 10, "cpc": 1.2,
                                  "low_top_of_page_bid": 0.5, "high_top_of_page_bid": 2.1}]}]}
    row = parse_search_volume(raw)[0]
    assert (row["cpc"], row["bid_low"], row["bid_high"]) == (1.2, 0.5, 2.1)


def test_ads_requires_exactly_one_of_ids_or_target():
    import pytest
    from sdm.cli import main
    with pytest.raises(SystemExit):
        main(["ads"])
    with pytest.raises(SystemExit):
        main(["ads", "--advertiser-ids", "A", "--target", "x.com"])


def test_parse_advertisers_keeps_domain_rows():
    rows = parse_advertisers(_raw([{"type": "ads_domain", "domain": "brand-a-old.example"}]))
    assert rows[0]["name"] == "brand-a-old.example" and rows[0]["advertiser_id"] is None


def test_brand_domains_known_and_unknown(tmp_path):
    import json, pytest
    from sdm.ads import brand_domains
    f = tmp_path / "a.json"
    f.write_text(json.dumps({"_note": "x", "brand-a": {"domains": ["brand-a.example", "brand-a-old.example"]}}))
    assert brand_domains("Brand-A", f) == ["brand-a.example", "brand-a-old.example"]
    with pytest.raises(SystemExit):
        brand_domains("_note", f)
    with pytest.raises(SystemExit):
        brand_domains("nope", f)


def test_merge_raws_dedupes_creatives():
    from sdm.ads import merge_raws, _items
    a = _raw([{"creative_id": "1"}, {"creative_id": "2"}])
    b = _raw([{"creative_id": "2"}, {"creative_id": "3"}])
    assert [i["creative_id"] for i in _items(merge_raws([a, b]))] == ["1", "2", "3"]


def test_vision_parse_reply_handles_good_and_broken():
    from sdm.vision import parse_reply
    good = {"candidates": [{"content": {"parts": [{"text": '{"headline": "H", "offer": "20% off"}'}]}}]}
    r = parse_reply(good)
    assert r["headline"] == "H" and r["offer"] == "20% off" and r["price"] is None
    assert "error" in parse_reply({"candidates": []})


def test_combine_estimates_volume_from_anchor():
    from sdm.trends import combine
    rows = combine({"a": 0.5, "v": 1.0}, "v", {"v": {"volume": 1000}, "a": {"volume": 300, "cpc": 2.0}})
    a = [r for r in rows if r["keyword"] == "a"][0]
    assert a["est_volume"] == 500 and a["volume"] == 300 and a["cpc"] == 2.0


def test_peak_months_picks_highest_month():
    from sdm.trends import peak_months
    raw = {"tasks": [{"result": [{"items": [{"keywords": ["k"], "data": [
        {"date_from": "2026-01-04", "values": [10]}, {"date_from": "2026-06-07", "values": [90]}]}]}]}]}
    assert peak_months([raw]) == {"k": "2026-06"}


# --- ads-batch
from sdm.ads import batch_row, read_targets  # noqa: E402


def test_read_targets_strips_and_dedups():
    assert read_targets("# x\nhttps://www.A.com/p\nb.co # c\n\na.com\nnodot\n") == ["a.com", "b.co"]


def test_batch_row_formats_cap_and_advertisers():
    img = _raw([{"creative_id": str(i), "format": "image", "title": "Brand LLC", "first_shown": f"2026-0{1 + i % 3}-01 00:00:00 +00:00",
                 "last_shown": "2026-11-20 00:00:00 +00:00"} for i in range(3)])
    row = batch_row("x.com", {"image": img, "video": None}, depth=3, today="2026-11-30")
    assert (row["image_ads"], row["image_capped"], row["image_first"], row["image_active_30d"]) == (3, 1, "2026-01-01", 3)
    assert (row["video_ads"], row["video_capped"], row["video_first"], row["video_by_month"]) == (0, 0, "", "")
    assert row["first_any"] == "2026-01-01" and row["advertisers"] == "Brand LLC"


def _batch(monkeypatch, tmp_path, post, *extra):
    from sdm.cli import main
    monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")
    monkeypatch.setattr("sdm.cli.DFSClient.post", post)
    t = tmp_path / "t.txt"
    t.write_text("a.com\nb.com\n")
    return main(["ads-batch", "--targets-file", str(t), "--out", str(tmp_path / "run"), "--workers", "1", *extra])


def test_ads_batch_resume_empty_and_table(monkeypatch, tmp_path):
    from sdm.client import DFSError
    calls = []

    def post(self, endpoint, payload):
        p = payload[0]
        calls.append((p["target"], p["format"]))
        assert "location_code" not in p and p["depth"] == 120
        if p["target"] == "b.com":
            raise DFSError("40102: No Search Results.", body={"cost": 0.002})
        return {"cost": 0.002, "tasks": [{"status_code": 20000, "result": [{"items": [
            {"creative_id": p["format"], "format": p["format"], "title": "A Inc",
             "first_shown": "2026-05-01 00:00:00 +00:00", "last_shown": "2026-11-01 00:00:00 +00:00"}]}]}]}
    assert _batch(monkeypatch, tmp_path, post) == 0
    assert sorted(calls) == [("a.com", "image"), ("a.com", "video"), ("b.com", "image"), ("b.com", "video")]
    import csv, json
    rows = list(csv.DictReader(open(tmp_path / "run" / "ads-batch.csv"), delimiter=";"))
    assert [(r["domain"], r["image_ads"], r["video_ads"]) for r in rows] == [("a.com", "1", "1"), ("b.com", "0", "0")]
    assert json.loads((tmp_path / "run" / "raw" / "spend.json").read_text())["total"] == 0.008
    calls.clear()                                   # повторний запуск — нічого не оплачується вдруге
    assert _batch(monkeypatch, tmp_path, post) == 0 and calls == []


def test_ads_batch_stops_at_budget(monkeypatch, tmp_path):
    calls = []

    def post(self, endpoint, payload):
        calls.append(payload[0]["target"])
        return {"cost": 0.006, "tasks": [{"status_code": 20000, "result": [{"items": []}]}]}
    assert _batch(monkeypatch, tmp_path, post, "--budget", "0.013") == 1     # резерв 0.006 на запит → лише 2 запити
    assert len(calls) == 2


def test_ads_batch_rejects_unknown_format(monkeypatch, tmp_path):
    import pytest
    with pytest.raises(SystemExit):
        _batch(monkeypatch, tmp_path, lambda *a: {}, "--formats", "banner")


def test_ads_batch_platform_names_payload_and_table(monkeypatch, tmp_path):
    from sdm.ads import batch_name
    assert batch_name("a.com", "image", "US") == "ads-a.com-image-US"
    assert batch_name("a.com", "image", "US", "google_shopping") == "ads-a.com-image-google_shopping-US"
    seen = []

    def post(self, endpoint, payload):
        seen.append(payload[0].get("platform"))
        return {"cost": 0.002, "tasks": [{"status_code": 20000, "result": [{"items": []}]}]}
    assert _batch(monkeypatch, tmp_path, post, "--formats", "image", "--platform", "google_shopping") == 0
    assert seen == ["google_shopping", "google_shopping"]
    assert (tmp_path / "run" / "ads-batch-google_shopping.csv").exists()
    assert (tmp_path / "run" / "raw" / "ads-a.com-image-google_shopping-anywhere.json").exists()


def test_ads_batch_retries_transient_http_and_survives_persistent(monkeypatch, tmp_path):
    """епізодичний 40200 «Payment Required» (HTTP 402, cost 0) і таймаут мережі падали трасою на весь прогін —
    таблиця зібраного не дописувалась. Тепер: повтор із паузою, стійка помилка — «failed», решта йде далі."""
    import io
    from urllib.error import HTTPError
    monkeypatch.setattr("sdm.cli.RETRY_WAIT", 0)
    seen = {}

    def post(self, endpoint, payload):
        p = payload[0]
        k = (p["target"], p["format"])
        seen[k] = seen.get(k, 0) + 1
        if p["target"] == "a.com" and seen[k] == 1:          # раз 402, потім успіх
            raise HTTPError("u", 402, "Payment Required", {}, io.BytesIO(b"{}"))
        if p["target"] == "b.com" and p["format"] == "video":  # стійкий таймаут
            raise TimeoutError("The read operation timed out")
        return {"cost": 0.002, "tasks": [{"status_code": 20000, "result": [{"items": []}]}]}
    assert _batch(monkeypatch, tmp_path, post) == 1          # є невдалий запит → код 1, але без траси
    assert seen[("a.com", "image")] == 2 and seen[("b.com", "video")] == 4
    import csv
    rows = list(csv.DictReader(open(tmp_path / "run" / "ads-batch.csv"), delimiter=";"))
    assert [r["domain"] for r in rows] == ["a.com"]          # b.com неповний — у таблицю не йде, повтор дозбере
