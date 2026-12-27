"""Karta xabarlarini o'qish: faqat aniq kirim qabul qilinadi, shubhalisi rad etiladi."""
import importlib
from types import SimpleNamespace

import pytest

cp = importlib.import_module("services.card_pay")
watch = importlib.import_module("cardwatch")

HUMO = "🎉 To'ldirish\n➕ 15.007,00 UZS\n📍 UB Visa to Humo P2P>\n💳 HUMOCARD *1111\n🕓 15:55 27.11.2026\n💰 412.350,00 UZS"
UZCARD = "🟢 Perevod na kartu\n➕ 15 007.00 UZS\n💳 ***5678\n📍 CLICK P2P\n🕓 27.12.26 12:00\n💵 81 000.00 UZS"


@pytest.mark.parametrize("text, expected", [
    (HUMO, (15007, "1111")),
    (HUMO.replace("To'ldirish", "To‘ldirish"), (15007, "1111")),
    (HUMO.replace("To'ldirish", "Пополнение"), (15007, "1111")),
    (UZCARD, (15007, "5678")),
    (UZCARD.replace("Perevod na kartu", "Пополнение").replace(" ", "\u00a0"), (15007, "5678")),
    ("To'ldirish | + 58,200.00 UZS | 15:55 27.11.2026 | Karta: ****7349", (58200, "7349")),
    ("🟢 Popolnenie\n➕ 5000,00 UZS\n💳 UZCARD ***1234", (5000, "1234")),
    ("🎉 To'ldirish\n➕ 1.250.000,00 UZS\n💳 HUMOCARD *1111", (1250000, "1111")),
    # kirim emas yoki shubhali
    (HUMO.replace("🎉 To'ldirish", "❌ Karta amaliyotlarini bekor qilish"), None),
    (HUMO.replace("🎉 To'ldirish", "💸 To'lov").replace("➕", "➖"), None),
    (HUMO.replace("➕", "➖"), None),
    (UZCARD.replace("Perevod na kartu", "GNK CASHBACK"), None),
    (HUMO.replace("15.007,00 UZS\n📍", "100,00 USD\n📍"), None),
    (HUMO.replace("15.007,00", "15.007,32"), None),
    (HUMO + "\n➕ 5.000,00 UZS", None),
    (HUMO + "\n💳 VISA *2222", None),
    (HUMO.replace("💳 HUMOCARD *1111\n", ""), None),
    ("Assalomu alaykum! To'ldirish xizmati", None), ("", None), (None, None),
])
def test_parse_notice(text, expected):
    assert cp.parse_notice(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("9860 0000 0000 0018", ("humo", "9860000000000018")), ("8600-0000-0000-0007", ("uzcard", "8600000000000007")),
    ("9860000000000009", None), ("986000000000000", None), ("abcd", None),
])
def test_parse_card(text, expected):
    assert cp.parse_card(text) == expected


def test_only_the_bank_bots_own_messages_count():
    ids = {10: "humo"}
    msg = lambda **k: SimpleNamespace(**{**dict(out=False, fwd_from=None, sender_id=10, chat_id=10), **k})  # noqa: E731
    assert watch.is_bank_message(msg(), ids) == "humo"
    assert watch.is_bank_message(msg(sender_id=99, chat_id=99), ids) is None
    assert watch.is_bank_message(msg(out=True), ids) is None
    assert watch.is_bank_message(msg(fwd_from=object()), ids) is None
