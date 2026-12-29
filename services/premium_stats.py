"""📊 Premium statistikasi (faqat ADMIN_ID/MANAGER_ID): guruhlar, sotuv, tariflar, sinov va takliflar."""
import logging
from datetime import datetime, timedelta, timezone as dt_timezone
from html import escape

from telegram.error import TelegramError
from tortoise import Tortoise, timezone

from database import PremiumSettings
from services.premium import TASHKENT, format_price

logger = logging.getLogger(__name__)

# tugma: (nomi, bugundan necha kun orqaga; None = boshidan beri)
PERIODS = {"1": ("Bugun", 0), "7": ("7 kun", 6), "30": ("30 kun", 29), "all": ("Hammasi", None)}
DEFAULT_PERIOD = "30"
SOON_DAYS = 3


def period_start(period: str, now: datetime | None = None) -> datetime:
    """Davr Toshkent vaqti bilan yarim tundan boshlanadi: "Bugun" = 00:00 dan, "7 kun" = bugun va oldingi 6 kun."""
    days = PERIODS[period][1]
    if days is None:
        return datetime(2000, 1, 1, tzinfo=dt_timezone.utc)
    midnight = (now or timezone.now()).astimezone(TASHKENT).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight - timedelta(days=days)


async def _load(since: datetime, premium_chat_id: int | None) -> dict:
    conn = Tortoise.get_connection("default")
    now = timezone.now()
    stats = (await conn.execute_query_dict(
        """
        SELECT count(*)                                                       AS active,
               count(*) FILTER (WHERE EXISTS (SELECT 1 FROM premium_order o
                                WHERE o.user_id = u.id AND o.status = 'paid')) AS active_paid,
               count(*) FILTER (WHERE premium_chat_id = %s)                   AS in_group,
               count(*) FILTER (WHERE premium_until < %s)                     AS ending
        FROM "user" u WHERE premium_until > %s
        """, [premium_chat_id or 0, now + timedelta(days=SOON_DAYS), now],
    ))[0]
    # "again" — shu xariddan oldin ham pul to'lagan odamning xaridi (uzaytirish)
    stats.update((await conn.execute_query_dict(
        """
        SELECT count(*)                                                       AS sales,
               count(DISTINCT user_id)                                        AS buyers,
               count(*) FILTER (WHERE EXISTS (SELECT 1 FROM premium_order p
                                WHERE p.user_id = o.user_id AND p.status = 'paid'
                                  AND (p.paid_at, p.id) < (o.paid_at, o.id)))  AS again,
               COALESCE(sum(price), 0)::bigint                                AS income,
               COALESCE(sum(stars), 0)::bigint                                AS stars,
               count(*) FILTER (WHERE provider = 'card' AND external_id IS NOT NULL) AS card_auto,
               count(*) FILTER (WHERE provider = 'manual' OR (provider = 'card' AND external_id IS NULL)) AS card_admin,
               count(*) FILTER (WHERE provider = 'stars')                     AS by_stars
        FROM premium_order o WHERE status = 'paid' AND paid_at >= %s
        """, [since],
    ))[0])
    stats.update((await conn.execute_query_dict(
        """
        SELECT count(*) FILTER (WHERE status IN ('pending', 'cancelled')) AS unpaid,
               count(*) FILTER (WHERE status = 'refunded')                AS refunded
        FROM premium_order WHERE created_at >= %s
        """, [since],
    ))[0])
    stats.update((await conn.execute_query_dict(
        """
        SELECT count(*) FILTER (WHERE source = 'trial')                    AS trials,
               count(*) FILTER (WHERE source = 'trial' AND EXISTS (SELECT 1 FROM premium_order o
                    WHERE o.user_id = g.user_id AND o.status = 'paid' AND o.paid_at >= g.created_at)) AS trial_bought,
               count(*) FILTER (WHERE source = 'referral')                 AS referrals,
               count(*) FILTER (WHERE source = 'admin')                    AS gifts
        FROM premium_grant g WHERE created_at >= %s
        """, [since],
    ))[0])
    stats["plans"] = await conn.execute_query_dict(
        """
        SELECT days, count(*) AS total FROM premium_order
        WHERE status = 'paid' AND paid_at >= %s GROUP BY days ORDER BY total DESC, days LIMIT 5
        """, [since],
    )
    return stats


async def _members(bot, chat_id: int | None) -> int | None:
    if not chat_id:
        return None
    try:
        return await bot.get_chat_member_count(chat_id=chat_id)
    except TelegramError as e:
        logger.warning("Guruh a'zolari sonini olib bo'lmadi (%s): %s", chat_id, e)
        return None


def _group_line(icon: str, label: str, chat_id, title, members: int | None) -> str:
    if not chat_id:
        return f"{icon} {label}: <i>ulanmagan</i>"
    count = f"<b>{members}</b> a'zo" if members is not None else "<i>sonini olib bo'lmadi, bot guruhdami?</i>"
    return f"{icon} {escape(title or label)}: {count}"


def format_stats(stats: dict, settings: PremiumSettings, period: str, premium_members: int | None, free_members: int | None) -> str:
    lines = [
        "📊 <b>Premium statistikasi</b>", "",
        "<b>Guruhlar</b>",
        _group_line("💎", "Premium guruh", settings.premium_chat_id, settings.premium_chat_title, premium_members),
    ]
    if settings.premium_chat_id:
        lines.append(f"   bot kiritgan va muddati borlar: <b>{stats['in_group']}</b>")
        lines.append(f"   premiumi bor, guruhga kirmagan: <b>{stats['active'] - stats['in_group']}</b>")
    lines += [
        _group_line("🆓", "Bepul guruh", settings.free_chat_id, settings.free_chat_title, free_members), "",
        "<b>Hozir</b>",
        f"👥 Premium faol: <b>{stats['active']}</b> (pul to'lagan: <b>{stats['active_paid']}</b>)",
        f"⏳ {SOON_DAYS} kun ichida tugaydi: <b>{stats['ending']}</b>", "",
        f"<b>Sotuv: {PERIODS[period][0].lower() if period != 'all' else 'boshidan beri'}</b>",
        f"💰 Tushum: <b>{format_price(stats['income'])}</b> + ⭐ <b>{stats['stars']}</b>",
        f"🧾 Xaridlar: <b>{stats['sales']}</b> ({stats['buyers']} kishi, uzaytirish: {stats['again']})",
    ]
    if stats["sales"]:
        lines.append(f"   karta avto: {stats['card_auto']} · admin tasdiqlagan: {stats['card_admin']} · Stars: {stats['by_stars']}")
        lines += [f"   {p['days']} kunlik: {p['total']} ta" for p in stats["plans"]]
    lines.append(f"🚫 To'lanmagan buyurtma: <b>{stats['unpaid']}</b>")
    if stats["refunded"]:
        lines.append(f"↩️ Qaytarilgan: <b>{stats['refunded']}</b>")
    share = f" ({round(stats['trial_bought'] * 100 / stats['trials'])}%)" if stats["trials"] else ""
    lines += [
        "", "<b>Bepul berilgan</b>",
        f"🎁 Sinov olgan: <b>{stats['trials']}</b>, keyin sotib olgan: <b>{stats['trial_bought']}</b>{share}",
        f"🤝 Taklif bonusi: <b>{stats['referrals']}</b> marta",
        f"👤 Admin sovg'asi: <b>{stats['gifts']}</b> marta", "",
        f"<i>{timezone.now().astimezone(TASHKENT):%d.%m.%Y, %H:%M}</i>",
    ]
    return "\n".join(lines)


async def premium_stats_text(bot, period: str) -> str:
    settings = await PremiumSettings.get_settings()
    stats = await _load(period_start(period), settings.premium_chat_id)
    return format_stats(stats, settings, period,
                        await _members(bot, settings.premium_chat_id), await _members(bot, settings.free_chat_id))
