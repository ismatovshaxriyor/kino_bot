"""👑 VIP kino belgilari va ✍️ bot ichidagi murojaat oqimi (baza oqimlari integratsiyada sinaladi)."""
import importlib
from types import SimpleNamespace

import pytest
from telegram.error import Forbidden
from telegram.ext import ApplicationHandlerStop

from database import User
from tests.test_lazy_gate import _run

support = importlib.import_module("handlers.support_handler")
card = importlib.import_module("utils.movie_card")
ub = importlib.import_module("utils.user_btns")


class Bot:
    def __init__(self, blocked=()):
        self.log, self.blocked = [], blocked

    async def send_message(self, chat_id, text, **kw):
        if chat_id in self.blocked:
            raise Forbidden("bot was blocked by the user")
        self.log.append(("text", chat_id, text))

    async def copy_message(self, chat_id, message_id, reply_markup, **kw):
        self.log.append(("copy", chat_id, message_id, reply_markup.inline_keyboard[0][0].callback_data))


@pytest.fixture
def users(monkeypatch):
    async def get_or_none(telegram_id):
        return SimpleNamespace(telegram_id=telegram_id, first_name="Ali", last_name=None, username="ali")
    monkeypatch.setattr(User, "get_or_none", get_or_none)


def _msg(uid=500, text=None, album=None, mid=7):
    replies = []

    async def reply_text(t, **kw):
        replies.append(t)

    tg = SimpleNamespace(id=uid, first_name="Ali", last_name=None, username="ali")
    return SimpleNamespace(effective_user=tg, replies=replies, message=SimpleNamespace(
        text=text, media_group_id=album, chat_id=uid, message_id=mid, reply_text=reply_text))


def _ctx(bot, **data):
    return SimpleNamespace(bot=bot, user_data=data)


def _send(update, ctx) -> bool:
    """True — xabarni murojaat oqimi oldi, False — boshqa handlerlarga o'tdi."""
    try:
        _run(support.support_input(update, ctx))
    except ApplicationHandlerStop:
        return True
    return False


def test_request_reaches_both_admins_with_reply_button(users):
    bot = Bot()
    ctx, upd = _ctx(bot, state="SUPPORT_contact"), _msg(text="Salom")
    assert _send(upd, ctx)
    assert {c[1] for c in bot.log if c[0] == "copy"} == {111, 222}
    assert all(c[3] == "sup_reply_500" for c in bot.log if c[0] == "copy")
    assert [c[0] for c in bot.log] == ["text", "copy"] * 2, "sarlavha nusxadan oldin kelishi kerak"
    assert ctx.user_data["state"] is None and "yuborildi" in upd.replies[0]
    assert not _send(_msg(text="41"), ctx), "keyingi xabar (kino kodi) oddiy yo'lidan ketishi kerak"


def test_one_blocked_admin_does_not_lose_the_request(users):
    upd = _msg(text="Salom")
    assert _send(upd, _ctx(Bot(blocked={111}), state="SUPPORT_ads")) and upd.replies[0].startswith("✅")
    upd = _msg(text="Salom")
    assert _send(upd, _ctx(Bot(blocked={111, 222}), state="SUPPORT_ads")) and upd.replies[0].startswith("❌")


@pytest.mark.parametrize("text, state_after", [
    (ub.BTN_MOVIES, None), ("🔐 Admin panel", None), ("/start", None), ("/kino 41", None), ("/cancel", "SUPPORT_contact"),
])
def test_menu_buttons_and_commands_are_not_sent_to_admin(users, text, state_after):
    bot = Bot()
    ctx = _ctx(bot, state="SUPPORT_contact")
    assert not _send(_msg(text=text), ctx)
    assert bot.log == [] and ctx.user_data["state"] == state_after


def test_album_is_forwarded_whole_but_confirmed_once(users):
    bot = Bot()
    ctx = _ctx(bot, state="SUPPORT_contact")
    first, second = _msg(album="a1", mid=1), _msg(album="a1", mid=2)
    assert _send(first, ctx) and _send(second, ctx)
    assert sorted(c[2] for c in bot.log if c[0] == "copy") == [1, 1, 2, 2]
    assert len(first.replies) == 1 and second.replies == []
    assert not _send(_msg(album="boshqa"), ctx)


def test_rate_limit(users):
    bot = Bot()
    ctx = _ctx(bot)
    for _ in range(support.LIMIT + 1):
        ctx.user_data["state"] = "SUPPORT_contact"
        upd = _msg(text="x")
        assert _send(upd, ctx)
    assert "Ko'p xabar" in upd.replies[0] and len([c for c in bot.log if c[0] == "copy"]) == support.LIMIT * 2


def test_admin_reply_goes_to_user_and_other_admin_is_told(users):
    bot = Bot()
    upd = _msg(uid=111, text="Javob")
    assert _send(upd, _ctx(bot, state="SUPPORT_REPLY_500"))
    assert ("copy", 500, 7, "sup_contact") in bot.log
    assert bot.log[-1][1] == 222 and upd.replies == ["✅ Javob yuborildi."]


def test_ordinary_user_cannot_reply_as_admin(users):
    bot = Bot()
    assert _send(_msg(uid=500, text="x"), _ctx(bot, state="SUPPORT_REPLY_600")) and bot.log == []


def test_reply_to_user_who_blocked_the_bot(users):
    upd = _msg(uid=111, text="Javob")
    assert _send(upd, _ctx(Bot(blocked={500}), state="SUPPORT_REPLY_500")) and "bloklagan" in upd.replies[0]


def test_vip_icon_in_lists():
    movie = SimpleNamespace(movie_name="Kino", movie_year=2020, is_vip=True, parent_movie_id=None, rating_count=0)
    assert card.movie_button_text(movie).startswith("👑 Kino")
    movie.is_vip = False
    assert card.movie_button_text(movie).startswith("🎬 Kino")
