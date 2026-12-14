"""Название бота в одном месте. Меняется настройкой `brand_name` (GOD PANEL → Интерфейс)."""
from database.db import get_setting


class _Brand(str):
    pass


def _get():
    try:
        return (get_setting("brand_name") or "NEXORA").strip()[:24] or "NEXORA"
    except Exception:
        return "NEXORA"


def __getattr__(name):          # `from services.brand import BRAND` всегда отдаёт актуальное имя
    if name == "BRAND":
        return _get()
    raise AttributeError(name)
