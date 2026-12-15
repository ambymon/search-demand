"""Спільна точка запису сирих відповідей API на диск — ДО будь-якої обробки.

Використовується і `cli.py` (кожна команда), і `expand.py` (кожен окремий виклик
усередині `expand_seeds`, а не лише фінальний дедуплікований підсумок) — інакше
падіння на середині прогону губить уже оплачені відповіді.
"""
import json
import pathlib


def save_raw(out_dir: str, name: str, raw: dict) -> None:
    """Пише `raw` у `<out_dir>/raw/<name>.json`. Без `out_dir` — тихий ноуп."""
    if not out_dir:
        return
    raw_dir = pathlib.Path(out_dir) / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / f"{name}.json").write_text(json.dumps(raw, ensure_ascii=False, indent=2))
