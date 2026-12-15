"""Креди беруться з оточення або з Proton Pass у момент виклику й нікуди не пишуться.

Оточення першим: DATAFORSEO_AUTH (base64 'login:pw') і GEMINI_API_KEY. Непорожня змінна —
pass-cli і pass-ensure-session не викликаються; порожня чи відсутня — чинний шлях через сейф.
"""
import os
import shutil
import subprocess

VAULT = "Shared Vault"
ITEM = "DataForSEO"
# Proton Pass 2.2.4+ відмовляє в читанні айтема без причини доступу й живої сесії —
# і відмова виглядає як порожній секрет: справний ключ читається мертвим; тому нижче —
# pass-ensure-session і PROTON_PASS_AGENT_REASON.
AGENT_REASON = "search-demand: замір пошукового попиту"


def load_credentials() -> str:
    """Повертає base64 'login:pw' для заголовка Basic. Порожній результат — помилка."""
    from_env = os.environ.get("DATAFORSEO_AUTH", "").strip()
    if from_env:
        return from_env
    env = dict(os.environ)
    env.setdefault("PROTON_PASS_AGENT_REASON", AGENT_REASON)
    if shutil.which("pass-ensure-session"):
        subprocess.run(["pass-ensure-session"], capture_output=True, text=True, check=False, env=env)
    out = subprocess.run(
        ["pass-cli", "item", "view", "--vault-name", VAULT, "--item-title", ITEM, "--field", "password"],
        capture_output=True, text=True, check=False, env=env,
    )
    cred = out.stdout.strip()
    if not cred:
        raise RuntimeError(
            f"Не вдалося прочитати креди з Proton Pass (vault={VAULT!r}, item={ITEM!r}). "
            "Перевір `pass-cli login` або `pass-ensure-session` (чи задай DATAFORSEO_AUTH) — "
            "сам секрет тут не друкується."
        )
    return cred


# Сховища пробуються по черзі: спершу перше зі списку, потім запасне.
# Перевизначення: SDM_GEMINI_VAULT / SDM_GEMINI_ITEM / SDM_GEMINI_FIELD.
GEMINI_VAULTS = ["Shared Vault", "Owner Vault"]
GEMINI_ITEM = "Gemini API"
GEMINI_FIELD = "API Key"


def _read(vault: str, item: str, field: str, env: dict) -> str:
    out = subprocess.run(
        ["pass-cli", "item", "view", "--vault-name", vault, "--item-title", item, "--field", field],
        capture_output=True, text=True, check=False, env=env,
    )
    return out.stdout.strip()


def load_gemini_key() -> str:
    """Ключ Gemini для `ads --read` (читання креативів). Секрет не друкується."""
    from_env = os.environ.get("GEMINI_API_KEY", "").strip()
    if from_env:
        return from_env
    env = dict(os.environ)
    env.setdefault("PROTON_PASS_AGENT_REASON", "search-demand: читання рекламних креативів")
    if shutil.which("pass-ensure-session"):
        subprocess.run(["pass-ensure-session"], capture_output=True, text=True, check=False, env=env)
    vaults = [os.environ["SDM_GEMINI_VAULT"]] if os.environ.get("SDM_GEMINI_VAULT") else GEMINI_VAULTS
    item = os.environ.get("SDM_GEMINI_ITEM", GEMINI_ITEM)
    field = os.environ.get("SDM_GEMINI_FIELD", GEMINI_FIELD)
    for vault in vaults:
        key = _read(vault, item, field, env)
        if key:
            return key
    raise RuntimeError(
        f"Не вдалося прочитати ключ Gemini ({' / '.join(vaults)} → {item}/{field}). "
        "Задай GEMINI_API_KEY або SDM_GEMINI_VAULT/SDM_GEMINI_ITEM/SDM_GEMINI_FIELD під свій сейф."
    )
