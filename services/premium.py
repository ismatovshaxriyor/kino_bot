"""Premium mantig'i: muddat berish, sinov, taklif bonusi, buyurtma, guruhga kiritish va chiqarish.

Muddat faqat grant_premium() orqali o'zgaradi. To'lov tizimi ulanganda u faqat complete_order() ni chaqiradi.
"""
import logging
from datetime import datetime, timedelta
from html import escape
from math import ceil
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, TelegramError
from tortoise import timezone
from tortoise.exceptions import IntegrityError
from tortoise.expressions import Q
from tortoise.transactions import in_transaction

from database import PremiumGrant, PremiumOrder, PremiumSettings, User

logger = logging.getLogger(__name__)

TASHKENT = ZoneInfo("Asia/Tashkent")
EXPIRE_INTERVAL = 60  # soniya
EXPIRE_BATCH = 50     # bir martada chiqariladiganlar (Telegram limitiga urilmaslik uchun)


# ---------- ko'rinish ----------

def format_price(price: int) -> str:
    return f"{price:,}".replace(",", " ") + " so'm"


def format_minutes(minutes: int) -> str:
    """1500 → "1 kun 1 soat"; 20 → "20 daqiqa"."""
    days, rest = divmod(max(minutes, 0), 1440)
    hours, mins = divmod(rest, 60)
    parts = [f"{days} kun"] if days else []
    if hours:
        parts.append(f"{hours} soat")
    if mins and not days:
        parts.append(f"{mins} daqiqa")
    return " ".join(parts) or "1 daqiqadan kam"


def format_until(until: datetime) -> str:
    return until.astimezone(TASHKENT).strftime("%d.%m.%Y %H:%M")


# ---------- holat ----------

def is_premium(user) -> bool:
    until = getattr(user, "premium_until", None)
    return bool(until and until > timezone.now())


def minutes_left(user) -> int:
    # Yuqoriga yaxlitlanadi: 30 kun olgan odam darhol "29 kun 23 soat" ko'rmasin
    return ceil((user.premium_until - timezone.now()).total_seconds() / 60) if is_premium(user) else 0


async def has_vip_access(user) -> bool:
    """👑 VIP kinolarni ocha oladimi: muddat faol va u sinovdan kelmagan.

    Sinov faqat muddat yo'qligida boshlanadi, keyingi har qanday kun (xarid, taklif, sovg'a) uning ustiga qo'shiladi.
    Shuning uchun oxirgi berilgan muddat sinov bo'lsa, odam hozir faqat sinovda.
    """
    if not is_premium(user):
        return False
    last = await PremiumGrant.filter(user_id=user.id).exclude(source="refund").order_by("-id").first()
    return last is None or last.source != "trial"


# ---------- muddat berish ----------

async def grant_premium(user_id: int, minutes: int, source: str, *, conn=None) -> datetime:
    """Muddatni uzaytiradi (qolgan vaqt ustiga qo'shiladi). user_id — User.id, telegram_id emas."""
    if conn is None:
        async with in_transaction() as conn:
            return await grant_premium(user_id, minutes, source, conn=conn)

    # Qator qulflanadi: bir vaqtda ikkita bonus kelsa, biri ikkinchisini o'chirib yubormaydi
    user = await User.select_for_update().using_db(conn).get(id=user_id)
    now = timezone.now()
    base = user.premium_until if user.premium_until and user.premium_until > now else now
    until = base + timedelta(minutes=minutes)
    await User.filter(id=user_id).using_db(conn).update(premium_until=until)
    await PremiumGrant.create(user_id=user_id, source=source, minutes=minutes, using_db=conn)
    return until


async def revoke_premium(user_id: int, expected_until: datetime) -> int | None:
    """Muddatni darhol tugatadi, olib tashlangan daqiqalarni qaytaradi.

    expected_until — admin tasdiqlash oynasida ko'rgan muddat. U shu orada o'zgargan bo'lsa (masalan, yangi xarid) None.
    """
    async with in_transaction() as conn:
        user = await User.select_for_update().using_db(conn).get(id=user_id)
        if not is_premium(user) or user.premium_until != expected_until:
            return None
        minutes = minutes_left(user)
        await User.filter(id=user_id).using_db(conn).update(premium_until=timezone.now())
        await PremiumGrant.create(user_id=user_id, source="revoke", minutes=-minutes, using_db=conn)
        return minutes


async def leave_premium_chat(bot, user) -> bool:
    """Bot kiritgan odamni VIP guruhdan chiqaradi. Hozir chiqmasa False — expire_members() keyin qayta urinadi."""
    if not user.premium_chat_id:
        return True
    if not await _remove_from_chat(bot, user.premium_chat_id, user.telegram_id):
        return False
    await User.filter(id=user.id, premium_until__lte=timezone.now()).update(premium_chat_id=None)
    return True


async def start_trial(user_id: int, minutes: int) -> datetime | None:
    """Sinovni bir marta beradi; avval ishlatilgan yoki muddat hozir faol bo'lsa None."""
    async with in_transaction() as conn:
        if not await User.filter(
            Q(premium_until__isnull=True) | Q(premium_until__lte=timezone.now()), id=user_id, trial_used=False,
        ).using_db(conn).update(trial_used=True):
            return None
        return await grant_premium(user_id, minutes, "trial", conn=conn)


async def complete_order(order_id: int, *, external_id: str | None = None, allow_cancelled: bool = False) -> tuple[PremiumOrder, datetime] | None:
    """Buyurtmani to'langan deb belgilab, muddat beradi. Qayta chaqirilsa None — muddat ikki marta berilmaydi."""
    open_statuses = PremiumOrder.UNPAID if allow_cancelled else (PremiumOrder.PENDING,)
    async with in_transaction() as conn:
        changed = await PremiumOrder.filter(id=order_id, status__in=open_statuses).using_db(conn).update(
            status=PremiumOrder.PAID, paid_at=timezone.now(), external_id=external_id,
        )
        if not changed:
            return None
        order = await PremiumOrder.get(id=order_id, using_db=conn).select_related("user")
        until = await grant_premium(order.user_id, order.days * 1440, "order", conn=conn)
        return order, until


async def complete_stars_payment(order_id: int, charge_id: str, stars: int) -> tuple[PremiumOrder, datetime] | None:
    """Stars to'lovini hisoblaydi. Bitta charge_id faqat bir marta hisoblanadi (takror bo'lsa None)."""
    if await PremiumOrder.filter(external_id=charge_id).exists():
        return None
    done = await complete_order(order_id, external_id=charge_id)
    if done is not None:
        return done
    if await PremiumOrder.filter(external_id=charge_id).exists():
        return None
    # Bitta hisob ikki qurilmada bir vaqtda to'langan: pul ikki marta yechilgan, demak muddat ham ikkinchi marta beriladi
    try:
        async with in_transaction() as conn:
            first = await PremiumOrder.get(id=order_id, using_db=conn).select_related("user")
            order = await PremiumOrder.create(
                user_id=first.user_id, days=first.days, price=0, stars=stars, provider="stars",
                status=PremiumOrder.PAID, paid_at=timezone.now(), external_id=charge_id, using_db=conn,
            )
            until = await grant_premium(first.user_id, first.days * 1440, "order", conn=conn)
            return await PremiumOrder.get(id=order.id, using_db=conn).select_related("user"), until
    except IntegrityError:
        return None


async def refund_stars_order(bot, order_id: int) -> PremiumOrder | None:
    """Stars'ni qaytaradi va berilgan muddatni ayiradi. Allaqachon qaytarilgan bo'lsa None; Telegram rad etsa TelegramError."""
    order = await PremiumOrder.get_or_none(id=order_id, provider="stars", status=PremiumOrder.PAID).select_related("user")
    if order is None:
        return None
    try:
        await bot.refund_star_payment(user_id=order.user.telegram_id, telegram_payment_charge_id=order.external_id)
    except BadRequest as e:
        if "already_refunded" not in str(e).lower().replace(" ", "_"):
            raise
    async with in_transaction() as conn:
        if not await PremiumOrder.filter(id=order_id, status=PremiumOrder.PAID).using_db(conn).update(status=PremiumOrder.REFUNDED):
            return None
        await grant_premium(order.user_id, -order.days * 1440, "refund", conn=conn)
    return order


async def reward_referrer(bot, telegram_id: int) -> None:
    """Taklif bilan kelgan odam obunadan o'tdi — taklif qiluvchiga hisob yozadi, yetarli bo'lsa kun beradi.

    /start emas, obunadan keyin chaqiriladi: aks holda soxta akkauntlar bilan kun yig'ish oson bo'lardi.
    Xato foydalanuvchining kino ochishiga xalaqit bermasligi kerak, shuning uchun faqat logga yoziladi.
    """
    try:
        if not await User.filter(telegram_id=telegram_id, referral_rewarded=False, referred_by_id__isnull=False).exists():
            return
        settings = await PremiumSettings.get_settings()
        if not settings.enabled or settings.referral_days <= 0:
            return

        until = None
        async with in_transaction() as conn:
            invited = await User.filter(telegram_id=telegram_id).using_db(conn).first()
            if not await User.filter(id=invited.id, referral_rewarded=False).using_db(conn).update(referral_rewarded=True):
                return
            referrer = await User.select_for_update().using_db(conn).get_or_none(id=invited.referred_by_id)
            if referrer is None:
                return
            points = referrer.referral_points + 1
            need = max(settings.referral_need, 1)
            reward = points >= need
            await User.filter(id=referrer.id).using_db(conn).update(referral_points=points - need if reward else points)
            if reward:
                until = await grant_premium(referrer.id, settings.referral_days * 1440, "referral", conn=conn)

        if until:
            text = (f"🎉 <b>Do'stingiz botga qo'shildi!</b>\n\nSizga <b>{settings.referral_days} kun</b> VIP berildi.\n"
                    f"⏳ Amal qiladi: <b>{format_until(until)}</b> gacha")
        else:
            text = f"👍 Do'stingiz botga qo'shildi! Bonusgacha yana <b>{need - points}</b> ta do'st qoldi."
        await bot.send_message(chat_id=referrer.telegram_id, text=text, parse_mode="HTML")
    except Exception:
        logger.exception("Taklif bonusini hisoblashda xato (telegram_id=%s)", telegram_id)


# ---------- premium guruh ----------

async def handle_premium_join_request(bot, request) -> bool:
    """Premium guruhga qo'shilish so'rovini hal qiladi. Guruh premium guruh bo'lmasa False.

    So'rov egasi tekshiriladi, shuning uchun havola boshqalarga tarqalsa ham premiumsiz odam kira olmaydi.
    """
    settings = await PremiumSettings.get_settings()
    if settings.premium_chat_id is None or request.chat.id != settings.premium_chat_id:
        return False

    telegram_id = request.from_user.id
    user = await User.get_or_none(telegram_id=telegram_id)
    try:
        if user and is_premium(user):
            # Avval belgilaymiz: tasdiqlangandan keyin yozib ulgurmasak, odam guruhda muddatsiz qolib ketardi
            await User.filter(id=user.id).update(premium_chat_id=request.chat.id)
            await bot.approve_chat_join_request(chat_id=request.chat.id, user_id=telegram_id)
        else:
            await bot.decline_chat_join_request(chat_id=request.chat.id, user_id=telegram_id)
            await bot.send_message(
                chat_id=telegram_id,
                text="👑 Bu guruh faqat VIP foydalanuvchilar uchun. VIP olish uchun pastdagi tugmani bosing.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("👑 VIP olish", callback_data="prem_open")]]),
            )
    except TelegramError as e:
        logger.warning("VIP guruh so'rovini hal qilib bo'lmadi (%s): %s", telegram_id, e)
    return True


async def _remove_from_chat(bot, chat_id: int, telegram_id: int) -> bool:
    """Guruhdan chiqaradi (ban + unban: keyin qayta sotib olib kira oladi). Qayta urinish kerak bo'lsa False."""
    try:
        await bot.ban_chat_member(chat_id=chat_id, user_id=telegram_id)
        await bot.unban_chat_member(chat_id=chat_id, user_id=telegram_id, only_if_banned=True)
        return True
    except (BadRequest, Forbidden) as e:
        text = str(e).lower()
        # Guruh admini yoki guruhda yo'q odam — chiqaradigan narsa yo'q, har daqiqa urinavermaymiz
        if any(s in text for s in ("administrator of the chat", "chat owner", "user not found", "participant_id_invalid", "chat not found", "bot was kicked")):
            return True
        logger.warning("VIP guruhdan chiqarib bo'lmadi (%s, %s): %s", chat_id, telegram_id, e)
        return False
    except TelegramError as e:
        logger.warning("VIP guruhdan chiqarishda vaqtinchalik xato (%s): %s", telegram_id, e)
        return False


async def expire_members(bot) -> int:
    """Muddati tugaganlarni premium guruhdan chiqaradi. Premium o'chirib qo'yilgan bo'lsa ham ishlaydi."""
    expired = await User.filter(premium_chat_id__isnull=False, premium_until__lte=timezone.now()) \
        .order_by("premium_until").limit(EXPIRE_BATCH)
    removed = 0
    for user in expired:
        fresh = await User.get(id=user.id)
        if is_premium(fresh):
            continue  # ro'yxat olingandan keyin uzaytirgan
        if not await _remove_from_chat(bot, user.premium_chat_id, user.telegram_id):
            continue
        # Shu orada qayta sotib olib kirgan bo'lsa belgisini o'chirmaymiz (premium_until sharti)
        await User.filter(id=user.id, premium_until__lte=timezone.now()).update(premium_chat_id=None)
        removed += 1
        await bot.send_message(
            chat_id=user.telegram_id,
            text="⏰ <b>VIP muddatingiz tugadi.</b>\n\nDavom ettirish uchun pastdagi tugmani bosing.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("👑 VIP'ni uzaytirish", callback_data="prem_open")]]),
            parse_mode="HTML",
        )
    return removed


async def _expire_job(context) -> None:
    try:
        await expire_members(context.bot)
        from services.card_pay import release_expired_orders
        await release_expired_orders()
    except Exception:
        logger.exception("VIP muddatini tekshirishda xato")


def register_premium_jobs(job_queue) -> None:
    job_queue.run_repeating(_expire_job, interval=EXPIRE_INTERVAL, first=30, name="premium_expire")


def user_label(user) -> str:
    # Ism ham havola: username o'zgargan yoki yo'q bo'lsa ham profil ochiladi
    name = f'<a href="tg://user?id={user.telegram_id}">{escape(user.first_name or "Nomsiz")}</a>'
    return f"{name}{f' (@{user.username})' if user.username else ''} · <code>{user.telegram_id}</code>"
