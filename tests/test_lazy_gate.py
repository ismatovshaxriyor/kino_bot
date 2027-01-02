"""Kechiktirilgan obuna tekshiruvi: menyu/ro'yxatlar tekshiruvsiz, kinoni ochish va AI — tekshiruv bilan."""
import asyncio
import importlib
from types import SimpleNamespace

import pytest
from telegram import InlineKeyboardButton
from telegram.error import BadRequest, TimedOut

decorators = importlib.import_module("utils.decorators")
cache_mod = importlib.import_module("utils.cache")
checker_mod = importlib.import_module("utils.checker")
inline_mod = importlib.import_module("handlers.inline_query_handler")
menu_mod = importlib.import_module("handlers.menu_handler")
top_mod = importlib.import_module("handlers.top_handler")
user_h_mod = importlib.import_module("handlers.user_handler")
movie_card = importlib.import_module("utils.movie_card")
start_mod = importlib.import_module("handlers.start_handler")
channel_cb = importlib.import_module("callbacks.channel_callback")

premium_mod = importlib.import_module("services.premium")

from database import Movie, PremiumSettings, User
from database.user_model import USER_TYPE


class _Bot:
    username = "kinobot"

    def __init__(self):
        self.sent = []

    async def send_message(self, **kw):
        self.sent.append(kw)
        return SimpleNamespace(message_id=len(self.sent))

    async def get_chat(self, chat_id):
        return SimpleNamespace(pinned_message=True)


class _Redis:
    """SET NX ning xotiradagi nusxasi."""
    def __init__(self, broken=False):
        self.keys, self.broken = set(), broken

    async def set(self, key, value, nx=False, ex=None):
        if self.broken:
            raise ConnectionError
        assert nx and ex
        if key in self.keys:
            return None
        self.keys.add(key)
        return True


class _Message:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, **kw):
        self.replies.append(text)


def _update(uid=500, callback=None):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=uid),
        effective_chat=SimpleNamespace(id=uid),
        message=None if callback else _Message(),
        callback_query=callback,
    )


def _ctx():
    return SimpleNamespace(bot=_Bot(), user_data={}, args=[])


@pytest.fixture
def gate(monkeypatch):
    """Bitta majburiy kanal; foydalanuvchi a'zo/a'zo emasligi state["subscribed"] bilan boshqariladi."""
    state = {"subscribed": False, "channels": [SimpleNamespace(channel_id=1, username="kanal")]}

    async def get_channels():
        return state["channels"]

    async def is_user_subscribed(bot, user_id, channel, **kw):
        return state["subscribed"]

    async def subscription_rows(bot, channels, not_subscribed):
        return [[InlineKeyboardButton("Kanal", url="https://t.me/kanal")]]

    async def get_or_none(*a, **kw):
        return SimpleNamespace(user_type=USER_TYPE.USER, telegram_id=500, premium_until=state.get("premium_until"))

    async def get_settings():
        return SimpleNamespace(enabled=state.get("premium_enabled", False), contact=None)

    async def reward_referrer(bot, telegram_id):
        state.setdefault("rewarded", []).append(telegram_id)

    monkeypatch.setattr(PremiumSettings, "get_settings", get_settings)
    monkeypatch.setattr(premium_mod, "reward_referrer", reward_referrer)
    monkeypatch.setattr(User, "get", get_or_none)
    monkeypatch.setattr(cache_mod, "get_channels", get_channels)
    monkeypatch.setattr(checker_mod, "is_user_subscribed", is_user_subscribed)
    monkeypatch.setattr(checker_mod, "subscription_rows", subscription_rows)
    monkeypatch.setattr(checker_mod, "is_bot_entry", lambda ch: False)
    monkeypatch.setattr(User, "get_or_none", get_or_none)
    return state


def _run(coro):
    return asyncio.run(coro)


# ---------- ensure_channel_access ----------

def test_not_subscribed_is_blocked_and_resume_saved(gate):
    ctx = _ctx()
    ok = _run(decorators.ensure_channel_access(_update(), ctx, resume="41", action="Kinoni ko'rish"))
    assert ok is False
    assert ctx.user_data["pending_movie"] == "41"
    assert len(ctx.bot.sent) == 1
    assert "Kinoni ko'rish uchun" in ctx.bot.sent[0]["text"]
    assert ctx.bot.sent[0]["chat_id"] == 500


def test_resume_is_not_saved_when_not_given(gate):
    ctx = _ctx()
    assert _run(decorators.ensure_channel_access(_update(), ctx)) is False
    assert "pending_movie" not in ctx.user_data
    assert "Botdan foydalanish uchun" in ctx.bot.sent[0]["text"]


def test_subscribed_user_passes_silently(gate):
    gate["subscribed"] = True
    ctx = _ctx()
    assert _run(decorators.ensure_channel_access(_update(), ctx, resume="41")) is True
    assert ctx.bot.sent == [] and ctx.user_data == {}


def test_no_channels_means_no_check(gate):
    gate["channels"] = []
    ctx = _ctx()
    assert _run(decorators.ensure_channel_access(_update(), ctx)) is True
    assert ctx.bot.sent == []


def test_admin_id_is_exempt(gate):
    ctx = _ctx()
    assert _run(decorators.ensure_channel_access(_update(uid=111), ctx)) is True  # conftest: ADMIN_ID=111
    assert ctx.bot.sent == []


def test_already_answered_callback_does_not_break_the_prompt(gate):
    async def answer():
        raise BadRequest("Query is too old")

    ctx = _ctx()
    upd = _update(callback=SimpleNamespace(answer=answer))
    assert _run(decorators.ensure_channel_access(upd, ctx, resume="part_7")) is False
    assert len(ctx.bot.sent) == 1 and ctx.user_data["pending_movie"] == "part_7"


def test_callback_answer_timeout_does_not_lose_the_prompt(gate):
    async def answer():
        raise TimedOut()

    ctx = _ctx()
    upd = _update(callback=SimpleNamespace(answer=answer))
    assert _run(decorators.ensure_channel_access(upd, ctx, resume="part_7")) is False
    assert len(ctx.bot.sent) == 1


def test_stale_movie_is_forgotten_when_ai_is_blocked_later(gate):
    ctx = _ctx()
    _run(decorators.ensure_channel_access(_update(), ctx, resume="41"))
    _run(decorators.ensure_channel_access(_update(), ctx))  # AI: davom ettiriladigan kino yo'q
    assert "pending_movie" not in ctx.user_data


def test_stale_movie_is_forgotten_once_access_is_granted(gate):
    ctx = _ctx()
    _run(decorators.ensure_channel_access(_update(), ctx, resume="41"))
    gate["subscribed"] = True
    assert _run(decorators.ensure_channel_access(_update(), ctx, resume="7")) is True
    assert "pending_movie" not in ctx.user_data


def test_plain_start_after_blocked_movie_shows_menu_not_gate(gate, monkeypatch):
    async def get_or_create(**kw):
        return SimpleNamespace(telegram_id=500, first_name="Ali", last_name=None, username=None), False

    async def no_photo(*a, **kw):
        raise OSError

    async def keyboard(uid):
        return None

    async def find(raw):
        return SimpleNamespace(movie_id=1), None

    monkeypatch.setattr(User, "get_or_create", get_or_create)
    monkeypatch.setattr(start_mod, "_send_start_photo", no_photo)
    monkeypatch.setattr(start_mod, "get_user_keyboard", keyboard)
    monkeypatch.setattr(inline_mod, "find_movie_by_arg", find)
    monkeypatch.setattr(start_mod, "r", _Redis())
    ctx, upd = _ctx(), _update()
    upd.effective_chat = SimpleNamespace(id=500, first_name="Ali", last_name=None, username=None)
    _run(decorators.ensure_channel_access(upd, ctx, resume="41"))
    ctx.bot.sent.clear()

    _run(start_mod.start_handler(upd, ctx))
    texts = [m["text"] for m in ctx.bot.sent]
    assert len(texts) == 2 and "Qaytganingizdan" in texts[0] and "Menyu" in texts[1], "/start yana obuna so'radi"
    assert all(m["direct"] for m in ctx.bot.sent), "menyu navbatga tushsa rasmdan ajralib qoladi"

    _run(start_mod.start_handler(upd, ctx))
    assert len(ctx.bot.sent) == 2, "ketma-ket /start ga qayta javob berildi"


def test_start_still_answers_when_redis_is_down(monkeypatch):
    monkeypatch.setattr(start_mod, "r", _Redis(broken=True))
    assert _run(start_mod._is_repeated_start(500)) is False


def test_check_button_tells_unregistered_user_to_press_start(gate, monkeypatch):
    """Deploydan oldingi eski so'rov xabari: foydalanuvchi hali bazada yo'q, menyusi ham yo'q."""
    edits = []

    async def all_channels():
        return [SimpleNamespace(channel_id=1, username="kanal")]

    async def missing(*a, **kw):
        return None

    async def answer():
        pass

    async def edit(text, **kw):
        edits.append(text)

    gate["subscribed"] = True
    monkeypatch.setattr(channel_cb, "is_bot_entry", lambda ch: True)
    monkeypatch.setattr(channel_cb.Channels, "all", all_channels)
    monkeypatch.setattr(User, "get_or_none", missing)
    upd = _update(callback=SimpleNamespace(answer=answer, edit_message_text=edit))
    _run(channel_cb.check_subscription_callback(upd, _ctx()))
    assert "/start" in edits[-1]


# ---------- qaysi handlerlar tekshiriladi ----------

@pytest.mark.parametrize("module, name", [
    (menu_mod, "movies_menu_handler"),
    (menu_mod, "cabinet_menu_handler"),
    (user_h_mod, "search_by_name_handler"),
    (top_mod, "top_handler"),
])
def test_browsing_handlers_work_without_subscription(gate, module, name):
    upd, ctx = _update(), _ctx()
    _run(getattr(module, name)(upd, ctx))
    assert upd.message.replies, f"{name} javob bermadi"
    assert ctx.bot.sent == [], f"{name} obuna so'rab qo'ydi"


def test_ai_assistant_still_requires_subscription(gate):
    upd, ctx = _update(), _ctx()
    _run(user_h_mod.ai_assistant_handler(upd, ctx))
    assert upd.message.replies == []
    assert "a'zo bo'ling" in ctx.bot.sent[0]["text"]


# ---------- find_movie_by_arg ----------

def test_find_movie_by_arg(monkeypatch):
    async def get_or_none(**kw):
        return SimpleNamespace(**kw) if next(iter(kw.values())) in (5, 41) else None

    monkeypatch.setattr(Movie, "get_or_none", get_or_none)
    find = inline_mod.find_movie_by_arg

    movie, err = _run(find("part_5"))
    assert movie.movie_id == 5 and err is None
    movie, err = _run(find("41"))
    assert movie.movie_code == 41 and err is None
    movie, err = _run(find("movie_41"))
    assert movie.movie_code == 41
    movie, err = _run(find("part_999"))
    assert movie is None and "topilmadi" in err
    movie, err = _run(find("999"))
    assert movie is None and "999" in err and "topilmadi" in err
    movie, err = _run(find("abc"))
    assert movie is None and "noto'g'ri" in err


# ---------- Tarix tugmasi ----------

def test_history_button_is_just_the_name():
    movie = SimpleNamespace(movie_name="Saraning sanati", movie_year=2020, parent_movie_id=None,
                            part_number=None, rating_count=3, average_rating=4.5)
    assert movie_card.history_button_text(movie) == "🎬 Saraning sanati"
    part = SimpleNamespace(movie_name="Saraning sanati", movie_year=2020, parent_movie_id=1,
                           part_number=7, rating_count=0, average_rating=0)
    assert movie_card.history_button_text(part) == "🎬 7-qism · Saraning sanati"


@pytest.mark.parametrize("name, expected", [  # bazadagi haqiqiy yozilish shakllari
    ("Kalmar o'yini (Squid Game)", "Kalmar o'yini"),
    ("Qasoskorlar: Qiyomat kuni", "Qasoskorlar: Qiyomat kuni"),
    ("Adolat tarafdori  (Equalizer) (2022)", "Adolat tarafdori"),
    ("John Wick (Jon Uik)\n(2014)", "John Wick"),
    ("Jerri Maguayer(Jerry Maguire)»", "Jerri Maguayer"),
    ("Bornning ultimatumi (The Bourne Ultimatum - 3-qism)", "Bornning ultimatumi (3-qism)"),
    ("Wall Street (Uoll-strit) — 1-qism", "Wall Street — 1-qism"),
    ("(Squid Game)", "(Squid Game)"),
])
def test_uzbek_name(name, expected):
    assert movie_card.uzbek_name(name) == expected


@pytest.mark.parametrize("pinned, error, expected", [
    (None, None, [7]),                       # hali hech narsa qadalmagan
    (SimpleNamespace(message_id=3), None, []),  # oldin qadalgan: qayta qadalmaydi
    (None, TimedOut(), []),                  # Telegram xatosi /start ni buzmaydi
])
def test_start_pins_only_when_nothing_is_pinned(pinned, error, expected):
    pins = []

    class Bot:
        async def get_chat(self, chat_id):
            if error:
                raise error
            return SimpleNamespace(pinned_message=pinned)

        async def pin_chat_message(self, chat_id, message_id, **kw):
            pins.append(message_id)

    _run(start_mod._pin_once(Bot(), 500, 7))
    assert pins == expected
