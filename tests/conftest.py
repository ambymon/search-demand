import sys
from pathlib import Path

import pytest

# Додай корінь пакета в sys.path для імпорту sdm
root = Path(__file__).parent.parent
sys.path.insert(0, str(root))


@pytest.fixture
def measure_stub():
    """Підміняє мережу: search_volume віддає передані ключі, search_intent — мітки."""
    def _install(monkeypatch, keywords, volume=1000, intent="transactional"):
        monkeypatch.setattr("sdm.cli.load_credentials", lambda: "x")

        def fake_post(self, endpoint, payload):
            if "search_volume" in endpoint:
                return {"cost": 0.09, "tasks": [{"status_code": 20000, "result": [
                    {"keyword": k, "search_volume": volume, "monthly_searches": [{}] * 12,
                     "competition": "LOW", "cpc": 0.5, "location_code": 2792,
                     "language_code": "tr"} for k in keywords]}]}
            if "search_intent" in endpoint:
                return {"cost": 0.012, "tasks": [{"status_code": 20000, "result": [
                    {"items": [{"keyword": k, "keyword_intent": {"label": intent}}
                               for k in keywords]}]}]}
            return {"cost": 0.0, "tasks": [{"status_code": 20000, "result": []}]}

        monkeypatch.setattr("sdm.cli.DFSClient.post", fake_post)
    return _install
