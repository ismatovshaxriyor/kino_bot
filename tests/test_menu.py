"""Menyu tuzilmasi va marshrutlash: tugma matni aynan o'z handleriga tushishi kerak.

Admin va foydalanuvchi tugmalari bitta regex ro'yxatidan o'tadi (main.py, ro'yxat tartibida birinchi mos kelgan
ishlaydi), shuning uchun yangi tugma matni admin regex'iga tushib qolmasligi muhim.
"""
import importlib
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

# `utils/__init__` star-import qilgani uchun `utils.user_btns` atributi modul emas, ro'yxat — importlib bilan olamiz
ub = importlib.import_module("utils.user_btns")
from utils.admin_btns import get_admin_keyboard

MAIN_SRC = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")

_ROUTE_RE = re.compile(
    r'filters\.Regex\((?:r"(?P<lit>[^"]+)"|re\.escape\((?P<const>BTN_\w+)\))\)\s*&\s*private_filter,\s*(?P<handler>\w+)\)'
)


def routes():
    out = []
    for m in _ROUTE_RE.finditer(MAIN_SRC):
        pattern = m.group("lit") or re.escape(getattr(ub, m.group("const")))
        out.append((pattern, m.group("handler")))
    return out


def route_of(text):
    for pattern, handler in routes():
        if re.search(pattern, text):
            return handler
    return None


def texts(rows):
    return [b.text for row in rows for b in row]


USER_EXPECTED = {
    ub.BTN_MOVIES: "movies_menu_handler",
    ub.BTN_SERIAL: "serial_handler",
    ub.BTN_SERIAL_OLD: "serial_handler",
    ub.BTN_CABINET: "cabinet_menu_handler",
    ub.BTN_BACK_MAIN: "back_to_main_handler",
    ub.BTN_MY_STATS: "my_stats_handler",
    ub.BTN_HISTORY: "history_handler",
    ub.BTN_BY_NAME: "search_by_name_handler",
    ub.BTN_BY_GENRE: "search_by_genre_handler",
    ub.BTN_BY_YEAR: "search_by_year_handler",
    ub.BTN_TOP: "top_handler",
    ub.BTN_AI: "ai_assistant_handler",
    ub.BTN_REFERRAL: "referral_handler",
    ub.BTN_PREMIUM: "premium_handler",
    ub.BTN_PREMIUM_OLD: "premium_handler",
    ub.BTN_FREE_GROUP: "free_group_handler",
    ub.BTN_CONTACT: "contact_admin_handler",
    ub.BTN_ADS: "advertise_handler",
}


def test_routes_were_parsed():
    assert len(routes()) >= 20  # admin + user regex'lari topildi (main.py formati o'zgarsa test ogohlantiradi)


@pytest.mark.parametrize("text, handler", USER_EXPECTED.items())
def test_every_user_button_routes_to_its_own_handler(text, handler):
    assert route_of(text) == handler


def test_user_buttons_do_not_hit_admin_handlers_and_admin_buttons_keep_theirs():
    admin_texts = texts(get_admin_keyboard(111).keyboard)
    assert admin_texts, "admin tugmalari topilmadi"
    user_handlers = set(USER_EXPECTED.values())
    for text in admin_texts:
        assert route_of(text) not in user_handlers, f"{text!r} foydalanuvchi handleriga tushib qoldi"
    assert route_of("🎬 Kinolar") == "get_movies"
    assert route_of("📊 Statistika") == "statistics_handler"
    assert route_of("🔙 Ortga") == "admin_back_handler"
    assert route_of("👑 VIP sozlamalari") == route_of("💎 Premium sozlamalari") == "premium_admin_handler"


@pytest.mark.parametrize("enabled, free_chat, middle", [
    (True, -100, [[(ub.BTN_PREMIUM, "success")], [(ub.BTN_FREE_GROUP, None), (ub.BTN_AI, None)]]),
    (True, None, [[(ub.BTN_PREMIUM, "success")], [(ub.BTN_AI, None)]]),
    (False, None, [[(ub.BTN_AI, None)]]),
])
def test_main_menu_layout_and_colors(monkeypatch, enabled, free_chat, middle):
    import asyncio
    from database import PremiumSettings, User

    async def get_settings():
        return SimpleNamespace(enabled=enabled, free_chat_id=free_chat)

    async def no_user(**kw):
        return None

    monkeypatch.setattr(PremiumSettings, "get_settings", get_settings)
    monkeypatch.setattr(User, "get_or_none", no_user)
    for _ in range(2):  # umumiy ro'yxat o'zgarib, qatorlar ko'payib ketmasin
        sent = asyncio.run(ub.get_user_keyboard(500)).to_dict()["keyboard"]
    assert [[(b["text"], b.get("style")) for b in row] for row in sent] == [
        [(ub.BTN_MOVIES, "primary"), (ub.BTN_SERIAL, "primary")], *middle, [(ub.BTN_CABINET, None)]]


def test_submenus_have_back():
    assert ub.BTN_BACK_MAIN in texts(ub.movies_menu_btns) and ub.BTN_BACK_MAIN in texts(ub.cabinet_btns)
    assert set(texts(ub.movies_menu_btns)) == {ub.BTN_BY_YEAR, ub.BTN_BY_GENRE, ub.BTN_TOP, ub.BTN_BY_NAME, ub.BTN_BACK_MAIN}
    assert set(texts(ub.cabinet_btns)) == {ub.BTN_MY_STATS, ub.BTN_HISTORY, ub.BTN_REFERRAL,
                                             ub.BTN_CONTACT, ub.BTN_ADS, ub.BTN_BACK_MAIN}


def test_old_keyboard_buttons_still_work_for_users_who_have_not_refreshed_their_menu():
    # Telegram eski reply-klaviaturani /start gacha saqlaydi — eski tugmalar ishlashda qolishi kerak
    for old in ("🎭 Janr bo'yicha", "📅 Yil bo'yicha", "🏆 Top kinolar", "🤖 AI yordamchi", "🤝 Do'stlarni taklif qilish"):
        assert route_of(old) is not None


def test_user_stats_text():
    from handlers.menu_handler import format_user_stats

    user = SimpleNamespace(ai_usage=2, ai_usage_date=date(2026, 12, 16), created_at=date(2026, 11, 2))
    text = format_user_stats(user, watched=14, referrals=3, ai_limit=3, today=date(2026, 12, 16))
    assert "02.11.2026" in text and "14 ta" in text and "2/3" in text and "3 kishi" in text
    # ai_usage kechagi kundan qolgan bo'lsa — bugun 0
    assert "0/3" in format_user_stats(user, 14, 3, 3, today=date(2026, 12, 17))
