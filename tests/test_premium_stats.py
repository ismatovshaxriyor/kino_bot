"""Premium statistikasi: davr chegarasi va matn (SQL qismi Postgres'da alohida sinaladi)."""
import importlib
from datetime import datetime, timezone
from types import SimpleNamespace

ps = importlib.import_module("services.premium_stats")

EMPTY = dict(active=0, active_paid=0, in_group=0, ending=0, sales=0, buyers=0, again=0, income=0, stars=0, card_auto=0,
             card_admin=0, by_stars=0, unpaid=0, refunded=0, trials=0, trial_bought=0, referrals=0, gifts=0, plans=[])


def settings(**k):
    return SimpleNamespace(**{**dict(premium_chat_id=None, premium_chat_title=None, free_chat_id=None, free_chat_title=None), **k})


def test_period_starts_at_tashkent_midnight():
    now = datetime(2026, 12, 28, 20, 30, tzinfo=timezone.utc)  # Toshkentda 29-dekabr 01:30
    assert ps.period_start("1", now) == datetime(2026, 12, 28, 19, 0, tzinfo=timezone.utc)
    assert ps.period_start("7", now) == datetime(2026, 12, 22, 19, 0, tzinfo=timezone.utc)
    assert ps.period_start("all", now).year == 2000


def test_empty_and_unlinked():
    text = ps.format_stats(EMPTY, settings(), "all", None, None)
    assert text.count("ulanmagan") == 2 and "%" not in text and "boshidan beri" in text


def test_numbers_and_escaping():
    stats = {**EMPTY, "active": 5, "in_group": 3, "trials": 8, "trial_bought": 2, "sales": 1, "plans": [{"days": 30, "total": 1}]}
    text = ps.format_stats(stats, settings(premium_chat_id=-1, premium_chat_title="A<b>"), "30", 12, None)
    assert "A&lt;b&gt;: <b>12</b>" in text and "kirmagan: <b>2</b>" in text and "(25%)" in text and "30 kunlik: 1 ta" in text
