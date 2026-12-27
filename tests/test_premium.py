"""Premium: matn/son formatlari va obuna tekshiruvidagi premium qoidalari (baza oqimlari integratsiyada sinaladi)."""
import importlib
from datetime import timedelta
from types import SimpleNamespace

import pytest
from tortoise import timezone

from tests.test_lazy_gate import _ctx, _run, _update, decorators, gate  # noqa: F401 (gate — fixture)

premium = importlib.import_module("services.premium")
admin = importlib.import_module("admins.premium_admin")


@pytest.mark.parametrize("minutes, text", [
    (20, "20 daqiqa"), (60, "1 soat"), (90, "1 soat 30 daqiqa"), (2880, "2 kun"), (1500, "1 kun 1 soat"),
    (1445, "1 kun"), (0, "1 daqiqadan kam"), (-5, "1 daqiqadan kam"),
])
def test_format_minutes(minutes, text):
    assert premium.format_minutes(minutes) == text


def test_format_price():
    assert premium.format_price(15000) == "15 000 so'm" and premium.format_price(1250000) == "1 250 000 so'm"


@pytest.mark.parametrize("text, expected", [
    ("30 15000", (30, 15000)), ("30 15 000", (30, 15000)), ("30 - 15.000", (30, 15000)), ("7: 5,000", (7, 5000)),
    ("30", None), ("abc", None), ("30 so'm", None), ("-30 100", None), ("", None),
])
def test_parse_plan(text, expected):
    assert admin.parse_two_numbers(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("@kino_admin", "kino_admin"), ("kino_admin", "kino_admin"), ("https://t.me/kino_admin", "kino_admin"),
    ("t.me/kino_admin/", "kino_admin"), ("@ab", None), ("@kino admin", None), ("javascript:x", None), ("", None),
])
def test_parse_contact(text, expected):
    assert admin.parse_contact(text) == expected


def test_is_premium():
    now = timezone.now()
    assert premium.is_premium(SimpleNamespace(premium_until=now + timedelta(minutes=1)))
    assert not premium.is_premium(SimpleNamespace(premium_until=now - timedelta(seconds=1)))
    assert not premium.is_premium(SimpleNamespace(premium_until=None)) and not premium.is_premium(None)


def test_minutes_left_rounds_up():
    user = SimpleNamespace(premium_until=timezone.now() + timedelta(days=30))
    assert premium.format_minutes(premium.minutes_left(user)) == "30 kun"


def test_premium_user_opens_movies_without_subscription_but_not_the_group(gate):  # noqa: F811
    gate["premium_until"] = timezone.now() + timedelta(days=1)
    ctx = _ctx()
    assert _run(decorators.ensure_channel_access(_update(), ctx, resume="41")) is True
    assert ctx.bot.sent == []
    assert "rewarded" not in gate, "obunasiz premium foydalanuvchi uchun taklif bonusi berilmasligi kerak"
    assert _run(decorators.ensure_channel_access(_update(), ctx, allow_premium=False)) is False


def _buttons(message):
    return [b.callback_data for row in message["reply_markup"].inline_keyboard for b in row]


def test_gate_offers_premium_only_when_enabled(gate):  # noqa: F811
    ctx = _ctx()
    _run(decorators.ensure_channel_access(_update(), ctx))
    assert "prem_open" not in _buttons(ctx.bot.sent[-1])
    gate["premium_enabled"] = True
    _run(decorators.ensure_channel_access(_update(), ctx))
    assert "prem_open" in _buttons(ctx.bot.sent[-1])


def test_referrer_is_rewarded_only_after_subscription(gate):  # noqa: F811
    ctx = _ctx()
    _run(decorators.ensure_channel_access(_update(), ctx))
    assert "rewarded" not in gate
    gate["subscribed"] = True
    _run(decorators.ensure_channel_access(_update(), ctx))
    assert gate["rewarded"] == [500]
