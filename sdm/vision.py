"""Читання креативу Ads Transparency моделлю Gemini.

Transparency віддає навіть ТЕКСТОВІ оголошення картинкою (`preview_image.url`),
тож текст оголошення, офер і ціну без vision не дістати.
"""
import base64
import json
import os
from urllib.request import Request, urlopen

MODEL = os.environ.get("SDM_VISION_MODEL", "gemini-3.8-flash")
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

PROMPT = (
    "This is a Google ad creative (search text ad, display banner or video thumbnail). "
    "Return JSON with keys: headline (verbatim), description (verbatim), offer "
    "(discount/free gift/trial or null), price (verbatim or null), product, angle "
    "(the main persuasion angle in 3-6 words), cta (verbatim or null). Use null when absent."
)
FIELDS = ["headline", "description", "offer", "price", "product", "angle", "cta"]


def fetch_image(url: str) -> tuple:
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r:
        return r.read(), (r.headers.get("Content-Type") or "image/png").split(";")[0]


def parse_reply(body: dict) -> dict:
    """Відповідь Gemini → словник FIELDS. Зламаний JSON не валить прогін: `error`."""
    try:
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        data = json.loads(text)
        if isinstance(data, list):
            data = data[0] if data else {}
    except (KeyError, IndexError, ValueError, TypeError) as err:
        return {"error": f"не розібрано: {err}"}
    return {k: data.get(k) for k in FIELDS}


def read_creative(image: bytes, mime: str, key: str) -> dict:
    payload = {
        "contents": [{"parts": [
            {"text": PROMPT},
            {"inline_data": {"mime_type": mime, "data": base64.b64encode(image).decode()}},
        ]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0},
    }
    req = Request(
        ENDPOINT.format(model=MODEL), data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key}, method="POST",
    )
    with urlopen(req, timeout=120) as r:
        return parse_reply(json.loads(r.read().decode()))
