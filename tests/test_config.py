"""Читання кредів із сейфа: сесія + причина доступу."""
import subprocess

import pytest

from sdm import config


@pytest.fixture(autouse=True)
def _no_env_keys(monkeypatch):
    """Ключі з оточення перемагають сейф — у тестах їх прибираємо, щоб перевіряти шлях через pass-cli."""
    monkeypatch.delenv("DATAFORSEO_AUTH", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


class _Done:
    def __init__(self, stdout=""):
        self.stdout = stdout
        self.returncode = 0


def _record(calls, cred="bG9naW46cHc="):
    def fake_run(cmd, **kw):
        calls.append((cmd, kw.get("env")))
        return _Done(cred if cmd[0] == "pass-cli" else "")
    return fake_run


def test_raises_session_before_reading(monkeypatch):
    calls = []
    monkeypatch.setattr(config.shutil, "which", lambda name: "/usr/local/bin/" + name)
    monkeypatch.setattr(config.subprocess, "run", _record(calls))
    config.load_credentials()
    assert [c[0][0] for c in calls] == ["pass-ensure-session", "pass-cli"]


def test_no_ensure_session_on_path_reads_directly(monkeypatch):
    calls = []
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(config.subprocess, "run", _record(calls))
    assert config.load_credentials() == "bG9naW46cHc="
    assert [c[0][0] for c in calls] == ["pass-cli"]


def test_sets_default_agent_reason(monkeypatch):
    calls = []
    monkeypatch.delenv("PROTON_PASS_AGENT_REASON", raising=False)
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(config.subprocess, "run", _record(calls))
    config.load_credentials()
    assert calls[0][1]["PROTON_PASS_AGENT_REASON"].startswith("search-demand")


def test_keeps_caller_agent_reason(monkeypatch):
    calls = []
    monkeypatch.setenv("PROTON_PASS_AGENT_REASON", "свій")
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(config.subprocess, "run", _record(calls))
    config.load_credentials()
    assert calls[0][1]["PROTON_PASS_AGENT_REASON"] == "свій"


def test_empty_read_still_raises(monkeypatch):
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(config.subprocess, "run", _record([], cred=""))
    with pytest.raises(RuntimeError, match="pass-ensure-session"):
        config.load_credentials()


def test_gemini_key_tries_shared_vault_then_owner(monkeypatch):
    import types
    from sdm import config
    seen = []
    def fake_run(argv, **kw):
        if argv[0] == "pass-cli":
            vault = argv[argv.index("--vault-name") + 1]
            seen.append(vault)
            return types.SimpleNamespace(stdout="k" if vault == "Owner Vault" else "")
        return types.SimpleNamespace(stdout="")
    monkeypatch.setattr(config.subprocess, "run", fake_run)
    monkeypatch.setattr(config.shutil, "which", lambda _: None)
    monkeypatch.delenv("SDM_GEMINI_VAULT", raising=False)
    assert config.load_gemini_key() == "k"
    assert seen == ["Shared Vault", "Owner Vault"]


def test_gemini_vault_override(monkeypatch):
    import types, pytest
    from sdm import config
    monkeypatch.setattr(config.subprocess, "run", lambda a, **k: types.SimpleNamespace(stdout=""))
    monkeypatch.setattr(config.shutil, "which", lambda _: None)
    monkeypatch.setenv("SDM_GEMINI_VAULT", "Mine")
    with pytest.raises(RuntimeError, match="Mine"):
        config.load_gemini_key()


def test_env_auth_wins_and_skips_pass(monkeypatch):
    monkeypatch.setenv("DATAFORSEO_AUTH", "bG9naW46cHc=")
    monkeypatch.setattr(config.subprocess, "run", lambda *a, **k: pytest.fail("pass-cli викликано"))
    assert config.load_credentials() == "bG9naW46cHc="


def test_empty_env_auth_falls_back_to_pass(monkeypatch):
    calls = []
    monkeypatch.setenv("DATAFORSEO_AUTH", "")
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(config.subprocess, "run", _record(calls, cred="cGFzczpwdw=="))
    assert config.load_credentials() == "cGFzczpwdw=="
    assert [c[0][0] for c in calls] == ["pass-cli"]


def test_gemini_env_key_wins_and_skips_pass(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "env-gemini-key")
    monkeypatch.setattr(config.subprocess, "run", lambda *a, **k: pytest.fail("pass-cli викликано"))
    assert config.load_gemini_key() == "env-gemini-key"


def test_empty_gemini_env_key_falls_back_to_pass(monkeypatch):
    import types
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.delenv("SDM_GEMINI_VAULT", raising=False)
    monkeypatch.setattr(config.shutil, "which", lambda _: None)
    monkeypatch.setattr(config.subprocess, "run", lambda a, **k: types.SimpleNamespace(stdout="from-pass"))
    assert config.load_gemini_key() == "from-pass"
