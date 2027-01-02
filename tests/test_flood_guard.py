"""Umumiy spam himoyasi: ortiqcha takror e'tiborsiz qoladi, boshqa amallar ishlayveradi, ban yo'q."""
import asyncio
import importlib
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest
from telegram.ext import ApplicationHandlerStop

fg = importlib.import_module("utils.flood_guard")
from database import User
from database.user_model import USER_TYPE

START = 1_800_000_000.0


@pytest.fixture
def env(monkeypatch):
    state = NS(now=START, sent=[], alerts=[], user=NS(user_type=USER_TYPE.USER), queries=0)
    for store in (fg._events, fg._jokes, fg._admins):
        store.clear()

    async def get_or_none(**kw):
        state.queries += 1
        await asyncio.sleep(0)  # parallel update'lar shu yerda aralashadi
        if isinstance(state.user, Exception):
            raise state.user
        return state.user

    async def send_message(**kw):
        state.sent.append(kw)

    async def answer(text, **kw):
        state.alerts.append(text)

    monkeypatch.setattr(fg, "time", NS(time=lambda: state.now))
    monkeypatch.setattr(User, "get_or_none", get_or_none)
    state.ctx = NS(bot=NS(send_message=send_message), user_data={})
    state.answer = answer
    return state


def _update(env, kind="message", uid=500, at=None, data="upage_1", **msg):
    update = NS(effective_user=NS(id=uid, is_bot=False), effective_chat=NS(id=uid), inline_query=None, callback_query=None,
                message=None, edited_message=None)
    if kind == "message":
        fields = dict(successful_payment=None, chat=NS(type="private"), text="salom", edit_date=None,
                      date=datetime.fromtimestamp(at or env.now, timezone.utc), media_group_id=None)
        update.message = NS(**{**fields, **msg})
    elif kind == "callback":
        update.callback_query = NS(answer=env.answer, data=data)
    elif kind == "inline":
        update.inline_query = NS()
    return update


def _passes(env, *a, **kw) -> bool:
    try:
        asyncio.run(fg.flood_guard(_update(env, *a, **kw), env.ctx))
        return True
    except ApplicationHandlerStop:
        return False


def test_normal_speed_is_never_limited(env):
    for i in range(300):  # 5 daqiqa davomida sekundiga bittadan
        assert _passes(env) and _passes(env, "callback", data=f"upage_{i}")
        env.now += 1
    assert env.queries == 0, "oddiy foydalanuvchi uchun bazaga so'rov ketmasligi kerak"


def test_start_spam_does_not_block_anything_else(env):
    results = [_passes(env, text="/start") for _ in range(50)]
    assert results == [True] * fg.REPEAT_LIMIT + [False] * (50 - fg.REPEAT_LIMIT)
    assert _passes(env, text="/start 41"), "kino havolasi ochilishi kerak"
    assert _passes(env, text="/kino 41") and _passes(env, text="41") and _passes(env, "inline")
    assert all(_passes(env, text=b) for b in fg.MENU_BUTTONS)
    assert _passes(env, "callback", data="umovie_41")
    assert _passes(env, text="/start", uid=501)
    env.now += fg.WINDOW
    assert _passes(env, text="/start"), "ban yo'q: oyna o'tishi bilan yana ishlaydi"


def test_constant_spam_still_gets_some_answers(env):
    passed = 0
    for _ in range(600):  # bir daqiqa, sekundiga 10 ta
        passed += _passes(env, "callback")
        env.now += 0.1
    assert passed >= 6 * fg.ACTION_LIMIT - 1


def test_jokes_vary_and_do_not_flood_the_chat(env):
    for _ in range(300):  # 30 soniya, sekundiga 10 ta
        _passes(env, text="/start", at=START)
        env.now += 0.1
    texts = [m["text"] for m in env.sent]
    assert 5 <= len(texts) <= 7
    assert all(a != b for a, b in zip(texts, texts[1:]))
    assert all(m["direct"] for m in env.sent)


def test_every_ignored_button_is_answered(env):
    ignored = sum(not _passes(env, "callback") for _ in range(30))
    assert ignored == 30 - fg.ACTION_LIMIT == len(env.alerts)


def test_inline_spam_is_ignored_silently(env):
    assert sum(_passes(env, "inline") for _ in range(100)) == fg.INLINE_LIMIT
    assert not env.sent and not env.alerts


def test_jokes_fit_telegram_toast():
    assert len(set(fg.JOKES)) == len(fg.JOKES) >= 20
    assert all(len(j) <= 200 for j in fg.JOKES)


def test_payment_and_group_chat_always_pass(env):
    while _passes(env):
        pass
    assert _passes(env, successful_payment=NS())
    assert _passes(env, "other"), "pre_checkout, qo'shilish so'rovi va a'zolik to'silmasin"
    assert _passes(env, chat=NS(type="supergroup"))


def test_admins_can_forward_many_movies(env):
    for uid in (fg.ADMIN_ID, fg.MANAGER_ID):
        assert all(_passes(env, uid=uid) for _ in range(100))
    env.user = NS(user_type=USER_TYPE.ADMIN)
    assert all(_passes(env) for _ in range(100))
    assert env.queries == 1


def test_database_error_does_not_block(env):
    env.user = RuntimeError("db")
    assert all(_passes(env) for _ in range(60))


def test_backlog_after_downtime_is_not_spam(env):
    """Bot o'chiq turganda 10 daqiqada yig'ilgan xabarlar birdan keladi."""
    assert all(_passes(env, at=START - 600 + i * 10) for i in range(60))


def test_album_counts_as_one_action(env):
    assert all(_passes(env, media_group_id=f"a{n}") for n in range(5) for _ in range(10))


def test_stale_records_are_pruned(env, monkeypatch):
    monkeypatch.setattr(fg, "MAX_TRACKED", 10)
    for uid in range(1000, 1011):
        _passes(env, uid=uid)
    env.now += fg.WINDOW + 1
    _passes(env, uid=2000)
    assert len(fg._events) == 1


def test_guard_is_wired_before_every_other_handler():
    source = open("main.py", encoding="utf-8").read()
    assert "TypeHandler(Update, flood_guard), group=-3" in source
