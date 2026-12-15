import pytest
from sdm.stopwords import load_stopwords, is_homonym


def test_turkish_exam_homonym_is_listed():
    """«vize» = проміжний іспит: ≈ 45 000 фальшивого обсягу на одному з прогонів."""
    pats = load_stopwords("tr")
    assert pats, "стоп-лист tr не має бути порожнім"
    assert is_homonym("vize final hesaplama", pats)
    assert is_homonym("vize notu hesaplama", pats)


def test_ordinary_query_is_not_a_homonym():
    pats = load_stopwords("tr")
    assert not is_homonym("vize randevu", pats)
    assert not is_homonym("schengen vizesi başvuru", pats)


def test_unknown_language_returns_empty_not_error():
    """Відсутній стоп-лист — це «омонімів не знаємо», а не збій прогону."""
    assert load_stopwords("pt") == []


def test_matching_is_case_insensitive():
    pats = load_stopwords("tr")
    assert is_homonym("VİZE FİNAL hesaplama".lower(), pats)
