import pytest
from sdm.relevance import roots_from_seeds, split_relevant


def test_roots_come_from_seeds_not_from_thin_air():
    roots = roots_from_seeds(["vize randevu", "başvuru takip"])
    assert "vize" in roots and "randevu" in roots and "takip" in roots


def test_short_tokens_are_not_roots():
    """Корінь із двох літер зробить релевантним увесь пул."""
    assert "10" not in roots_from_seeds(["10. madde vize reddi"])


def test_foreign_niche_is_dropped():
    """Живий кейс: seed «başvuru takip» витяг TOKİ, іспити й держслужбу."""
    rows = [
        {"keyword": "vize randevu"},
        {"keyword": "toki başvuru sonuç"},
        {"keyword": "kpss başvuru takip"},
        {"keyword": "schengen vizesi başvuru"},
    ]
    rel, dropped, _ = split_relevant(rows, patterns=["vize", "schengen"], stopwords=[])
    assert [r["keyword"] for r in rel] == ["vize randevu", "schengen vizesi başvuru"]
    assert len(dropped) == 2


def test_homonyms_are_dropped_even_when_they_match_a_root():
    """«vize final hesaplama» містить корінь «vize», але це іспит, не віза."""
    rows = [{"keyword": "vize randevu"}, {"keyword": "vize final hesaplama"}]
    rel, dropped, _ = split_relevant(rows, patterns=["vize"], stopwords=[r"\bfinal\b"])
    assert [r["keyword"] for r in rel] == ["vize randevu"]
    assert dropped[0]["reason"] == "homonym"


def test_report_carries_counts_and_examples():
    rows = [{"keyword": "vize randevu"}, {"keyword": "toki başvuru"}]
    _, _, report = split_relevant(rows, patterns=["vize"], stopwords=[])
    assert report["total"] == 2 and report["kept"] == 1 and report["dropped"] == 1
    assert report["dropped_examples"], "звіт без прикладів не дає перевірити фільтр очима"
    assert report["filter_enabled"] is True


def test_nfkd_homonym_case_is_dropped_via_split_relevant():
    """split_relevant мусить викликати is_homonym з sdm.stopwords, не inline-regex.

    'İ'.lower() у Python дає 'i' + окремий комбінований символ (не звичайну i),
    тому буквальний \\bfinal\\b без NFKD-нормалізації з is_homonym не збігається.
    Раніше split_relevant мав власну inline-перевірку — цей кейс проходив повз неї.
    """
    rows = [{"keyword": "vize FİNAL hesaplama"}]
    rel, dropped, _ = split_relevant(rows, patterns=["vize"], stopwords=[r"\bfinal\b"])
    assert rel == []
    assert dropped and dropped[0]["reason"] == "homonym"


def test_disabled_filter_is_recorded_not_silent():
    """Порожній фільтр — легітимний вибір, але він має лишити слід."""
    rows = [{"keyword": "toki başvuru"}]
    rel, dropped, report = split_relevant(rows, patterns=[], stopwords=[])
    assert len(rel) == 1 and not dropped
    assert report["filter_enabled"] is False
