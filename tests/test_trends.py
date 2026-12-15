import pytest
from sdm.trends import batch_with_anchor, rescale


def test_batches_never_exceed_five_terms():
    """Ліміт Trends — 5 термінів на запит."""
    batches = batch_with_anchor([f"k{i}" for i in range(11)], anchor="a")
    assert all(len(b) <= 5 for b in batches)


def test_anchor_is_present_in_every_batch():
    batches = batch_with_anchor([f"k{i}" for i in range(11)], anchor="a")
    assert all("a" in b for b in batches)


def test_anchor_is_not_duplicated_when_already_in_input():
    batches = batch_with_anchor(["a", "k1"], anchor="a")
    assert batches[0].count("a") == 1


def test_rescale_brings_batches_to_one_scale():
    """Якір має різний рівень у різних батчах — саме за ним і зводяться шкали."""
    batches = [
        {"a": 50.0, "k1": 100.0},
        {"a": 25.0, "k2": 50.0},
    ]
    out, unmeasured = rescale(batches, anchor="a")
    assert out["k1"] == pytest.approx(2.0)
    assert out["k2"] == pytest.approx(2.0)
    assert unmeasured == []


def test_rescale_refuses_batch_without_anchor():
    with pytest.raises(ValueError, match="якір"):
        rescale([{"k1": 10.0}], anchor="a")


def test_rescale_refuses_zero_anchor():
    """Якір на нулі робить масштабування неможливим — мовчазне ділення дало б inf."""
    with pytest.raises(ValueError, match="нул"):
        rescale([{"a": 0.0, "k1": 10.0}], anchor="a")


def test_rescale_keeps_the_anchor_in_the_output_at_one():
    """Якір викидався з виводу, через що рядок «1.0× (якір)» в одному з артефактів
    дописували руками. Він має приходити з тула, а не з памʼяті оператора."""
    out, _ = rescale([{"a": 50.0, "k1": 100.0}], anchor="a")
    assert out["a"] == pytest.approx(1.0)


def test_rescale_does_not_rank_terms_without_measurement():
    """C-1: термін без жодної числової точки (None) НЕ отримує 0.0 і не ранжується —
    він іде в окрему категорію «не виміряно». Нуль тут читався б як виміряна
    відсутність попиту й відкидав би саме ті рідкісні болі, заради яких
    другий шар існує."""
    ranked, unmeasured = rescale([{"a": 50.0, "k1": 100.0, "k2": None}], anchor="a")
    assert "k2" not in ranked
    assert unmeasured == ["k2"]
    assert ranked["k1"] == pytest.approx(2.0)


def test_rescale_refuses_unmeasured_anchor():
    """Якір без жодної точки — зводити нема чим; мовчазний фолбек дав би
    ранжування, побудоване на порожнечі."""
    with pytest.raises(ValueError, match="не виміряний"):
        rescale([{"a": None, "k1": 10.0}], anchor="a")
