import types
import pytest
from sdm import spyfu


def _out(stdout):
    return types.SimpleNamespace(stdout=stdout, stderr="")


def test_parse_stdout_strips_treg_service_lines():
    text = 'treg: charged $0.001 · call id x\n{"results": [{"domain": "a.com", "commonTerms": 5}]}\ntreg: after using...'
    assert spyfu.summarize("rivals", spyfu.parse_stdout(text)) == [{"domain": "a.com", "common_keywords": 5}]


def test_call_builds_domain_param_per_endpoint():
    seen = {}
    def runner(argv):
        seen["argv"] = argv
        return _out('{"results": []}')
    spyfu.call("paid", "brand-b.example", 5, runner=runner)
    assert "query=brand-b.example" in seen["argv"] and "pageSize=5" in seen["argv"]
    spyfu.call("overview", "brand-b.example", 1, runner=runner)
    assert "domain=brand-b.example" in seen["argv"] and "pastNMonths=1" in seen["argv"]


def test_call_explains_known_failures():
    with pytest.raises(spyfu.TregError, match="login"):
        spyfu.call("paid", "x.com", 1, runner=lambda a: _out("treg: not signed in, or this token is invalid"))
    with pytest.raises(spyfu.TregError, match="вичерпано"):
        spyfu.call("paid", "x.com", 1, runner=lambda a: _out('{"detail": "provider_capacity_unavailable"}'))


def test_detail_without_results_is_error():
    with pytest.raises(spyfu.TregError):
        spyfu.parse_stdout('{"detail": {"error": "no catalog endpoint"}}')


def test_estimate_is_rows_times_price():
    assert spyfu.estimate("history", 10) == 0.03
