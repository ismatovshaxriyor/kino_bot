"""Foydalanuvchi tomoni: 💎 Premium guruh, 🆓 Bepul guruh, admin bilan bog'lanish. Mantiq: services/premium.py."""
import logging
from datetime import timedelta
from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from database import PremiumOrder, PremiumPlan, PremiumSettings, User
from services.card_pay import PAY_MINUTES, cards_of, create_card_order, pretty_card, watcher_alive
from services.catalog_stats import format_catalog, get_catalog_stats
from services.premium import (
    format_minutes, format_price, format_until, is_premium, minutes_left, start_trial, user_label,
)
from handlers.stars_handler import send_stars_invoice
from utils.decorators import ensure_channel_access, user_registered_required
from utils.settings import ADMIN_ID, MANAGER_ID

logger = logging.getLogger(__name__)

UNAVAILABLE = "💎 Premium hozircha ishga tushirilmagan."


def contact_url(settings: PremiumSettings) -> str | None:
    return f"https://t.me/{settings.contact}" if settings.contact else None


def plan_label(plan, card_enabled: bool = True) -> str:
    if not card_enabled:
        return f"{plan.days} kun — ⭐ {plan.stars}"
    return f"{plan.days} kun — {format_price(plan.price)}" + (f" yoki ⭐ {plan.stars}" if plan.stars else "")


async def build_premium_page(user: User, settings: PremiumSettings) -> tuple[str, InlineKeyboardMarkup]:
    plans = [p for p in await PremiumPlan.all().order_by("days", "id") if p.stars or settings.card_enabled]
    active = is_premium(user)
    title = escape(settings.premium_chat_title or "Premium guruh")

    lines = [f"💎 <b>{title}</b>", ""]
    if active:
        lines += [f"✅ Premium faol: yana <b>{format_minutes(minutes_left(user))}</b>",
                  f"⏳ Tugash vaqti: {format_until(user.premium_until)}", ""]
    lines.append("Premium nima beradi:")
    lines.append("• kinolarni kanallarga obuna bo'lmasdan ko'rasiz")
    if settings.premium_chat_id:
        lines.append("• yopiq premium guruhga kirasiz")
    if plans:
        lines += ["", "Muddatni uzaytirish uchun tarifni tanlang 👇" if active else "Tarifni tanlang 👇"]

    rows = []
    if active and settings.premium_chat_id:
        rows.append([InlineKeyboardButton("🚪 Premium guruhga kirish", callback_data="prem_join")])
    if not active and not user.trial_used and settings.trial_minutes > 0:
        rows.append([InlineKeyboardButton(f"🎁 {format_minutes(settings.trial_minutes)} bepul sinab ko'rish", callback_data="prem_trial")])
    for plan in plans:
        rows.append([InlineKeyboardButton(plan_label(plan, settings.card_enabled), callback_data=f"prem_plan_{plan.id}")])
    if settings.referral_days > 0:
        rows.append([InlineKeyboardButton(f"🤝 Do'st taklif qilib {settings.referral_days} kun olish", callback_data="prem_ref")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


@user_registered_required
async def premium_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """💎 Premium guruh tugmasi."""
    context.user_data['state'] = None
    settings = await PremiumSettings.get_settings()
    if not settings.enabled:
        await update.message.reply_text(UNAVAILABLE)
        return
    text, markup = await build_premium_page(await User.get(telegram_id=update.effective_user.id), settings)
    await update.message.reply_text(text, reply_markup=markup, parse_mode="HTML")


def referral_text(bot_username: str, telegram_id: int, settings: PremiumSettings, points: int) -> str:
    need = max(settings.referral_need, 1)
    condition = "Har bir do'stingiz" if need == 1 else f"Har {need} ta do'stingiz"
    progress = f"\n📊 Bonusgacha: <b>{points}/{need}</b>" if need > 1 else ""
    return (
        f"🤝 <b>Do'st taklif qiling — {settings.referral_days} kun premium oling</b>\n\n"
        f"👇 Sizning havolangiz:\nhttps://t.me/{bot_username}?start=ref_{telegram_id}\n\n"
        f"{condition} uchun <b>{settings.referral_days} kun</b> beriladi. "
        f"Do'stingiz botga birinchi marta kirishi, kanallarga obuna bo'lishi va kino ochishi kerak.{progress}"
    )


@user_registered_required
async def premium_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """prem_open | prem_trial | prem_plan_<id> | prem_stars_<id> | prem_card_<id> | prem_help_<buyurtma> | prem_ref | prem_join"""
    query = update.callback_query
    try:
        await query.answer()
    except TelegramError:
        pass
    data = query.data
    chat_id = update.effective_chat.id
    settings = await PremiumSettings.get_settings()
    user = await User.get(telegram_id=update.effective_user.id)

    async def send(text, rows=None):
        await context.bot.send_message(
            chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows) if rows else None,
        )

    # Guruhga kirish premium o'chirilgan bo'lsa ham ishlaydi: muddat sotib olgan odam yo'qotmasin
    if data == "prem_join":
        await _join_premium_chat(update, context, user, settings, send)
        return
    if not settings.enabled:
        await send(UNAVAILABLE)
        return

    if data == "prem_open":
        text, markup = await build_premium_page(user, settings)
        await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=markup, parse_mode="HTML")

    elif data == "prem_ref":
        if settings.referral_days > 0:
            await send(referral_text(context.bot.username, user.telegram_id, settings, user.referral_points))

    elif data == "prem_trial":
        until = None
        if settings.trial_minutes > 0 and not is_premium(user):
            until = await start_trial(user.id, settings.trial_minutes)
        if until is None:
            await send("ℹ️ Bepul sinov faqat bir marta beriladi va premium faol bo'lmaganda ishlaydi.")
            return
        rows = [[InlineKeyboardButton("🚪 Premium guruhga kirish", callback_data="prem_join")]] if settings.premium_chat_id else None
        await send(f"🎁 <b>Sinov boshlandi!</b>\n\n⏳ {format_minutes(settings.trial_minutes)} — {format_until(until)} gacha.", rows)
        await open_pending_movie(update, context)

    elif data.startswith(("prem_plan_", "prem_stars_", "prem_card_")):
        method, plan_id = data.removeprefix("prem_").split("_")
        plan = await PremiumPlan.get_or_none(id=int(plan_id))
        if plan is None:
            await send("⚠️ Bu tarif endi mavjud emas. Premium sahifasini qayta oching.")
            return
        if not plan.stars and not settings.card_enabled:
            await send("⚠️ Bu tarif hozircha sotilmayapti.")
        elif method == "plan" and plan.stars and settings.card_enabled:
            await send(
                f"💎 <b>{plan.days} kun premium</b>\n\nTo'lov usulini tanlang:\n"
                "• <b>Stars</b>: avtomatik, premium darhol yoqiladi\n• <b>Karta</b>: Humo yoki Uzcard",
                [[InlineKeyboardButton(f"⭐ {plan.stars} Stars — darhol", callback_data=f"prem_stars_{plan.id}")],
                 [InlineKeyboardButton(f"💳 Karta — {format_price(plan.price)}", callback_data=f"prem_card_{plan.id}")]],
            )
        elif plan.stars and (method == "stars" or not settings.card_enabled):
            await send_stars_invoice(context.bot, user, plan)
        elif cards_of(settings) and await watcher_alive():
            await _send_card_order(user, plan, settings, send)
        else:
            await _create_order(context, user, plan, settings, send)

    elif data.startswith("prem_help_"):
        await _card_help(context, user, int(data.removeprefix("prem_help_")), send)


async def open_pending_movie(update, context) -> None:
    """Obuna o'rniga premiumni tanlagan odam ochmoqchi bo'lgan kinosini darhol ko'radi."""
    pending = context.user_data.pop('pending_movie', None)
    if not pending:
        return
    from handlers.inline_query_handler import find_movie_by_arg
    from utils.movie_open import open_movie

    movie, _error = await find_movie_by_arg(pending)
    if movie is not None:
        user = await User.get(telegram_id=update.effective_user.id)
        await open_movie(context.bot, update.effective_chat.id, user, movie,
                         user_id=user.telegram_id, bot_username=context.bot.username)


async def _create_order(context, user, plan, settings, send) -> None:
    """Karta orqali: to'lovni admin tasdiqlaydi. Avtomatik yo'l — handlers/stars_handler.py."""
    order = await PremiumOrder.filter(
        user_id=user.id, status=PremiumOrder.PENDING, provider="manual", days=plan.days, price=plan.price,
    ).first()
    is_new = order is None
    if is_new:
        order = await PremiumOrder.create(user=user, days=plan.days, price=plan.price)

    url = contact_url(settings)
    await send(
        f"🧾 <b>Buyurtma #{order.id}</b>\n\n📅 Muddat: <b>{plan.days} kun</b>\n💰 Narxi: <b>{format_price(plan.price)}</b>\n\n"
        + ("To'lov qilish uchun adminga yozing va buyurtma raqamini ayting. " if url else "Admin siz bilan bog'lanadi. ")
        + "To'lov tasdiqlangach premium o'zi yoqiladi.",
        [[InlineKeyboardButton("💬 Adminga yozish", url=url)]] if url else None,
    )
    if not is_new:
        return  # tugma qayta bosilsa adminlar takroriy xabar olmaydi
    for admin_id in {ADMIN_ID, MANAGER_ID}:
        await context.bot.send_message(
            chat_id=admin_id,
            text=f"🧾 <b>Yangi buyurtma #{order.id}</b>\n\n👤 {user_label(user)}\n📅 {plan.days} kun — <b>{format_price(plan.price)}</b>\n\n"
                 "To'lovni olgach tasdiqlang:",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ To'landi", callback_data=f"padm_paid_{order.id}"),
                InlineKeyboardButton("❌ Bekor qilish", callback_data=f"padm_cancel_{order.id}"),
            ]]),
            parse_mode="HTML",
        )


async def _send_card_order(user, plan, settings, send) -> None:
    """Karta orqali avtomatik to'lov: noyob summa beriladi, tushganini cardwatch.py ko'radi."""
    order = await create_card_order(user, plan, settings)
    if order is None:
        await send("⏳ Hozir to'lov qilayotganlar ko'p. 10–15 daqiqadan keyin qayta urinib ko'ring.")
        return
    cards = "\n".join(f"💳 {kind.title()}: <code>{pretty_card(number)}</code>" for kind, number in cards_of(settings).items())
    owner = f"\n👤 {escape(settings.card_owner)}" if settings.card_owner else ""
    until = order.created_at + timedelta(minutes=PAY_MINUTES)
    await send(
        f"🧾 <b>Buyurtma #{order.id}</b> — {plan.days} kun\n\n{cards}{owner}\n\n"
        f"💰 Aynan shu summani o'tkazing:\n<code>{order.pay_amount}</code> so'm\n\n"
        f"⚠️ Oxirgi raqamlari ham muhim: to'lovingiz shu bo'yicha topiladi. {format_price(plan.price)} yuborsangiz, "
        f"avtomatik yoqilmaydi.\n⏳ {format_until(until)[-5:]} gacha to'lang. Tushishi bilan premium o'zi yoqiladi.",
        [[InlineKeyboardButton("❓ To'ladim, lekin yoqilmadi", callback_data=f"prem_help_{order.id}")]],
    )


async def _card_help(context, user, order_id: int, send) -> None:
    order = await PremiumOrder.get_or_none(id=order_id, user_id=user.id, provider="card")
    if order is None:
        return
    if order.status == PremiumOrder.PAID:
        await send("✅ Bu buyurtma to'langan, premium yoqilgan.")
        return
    settings = await PremiumSettings.get_settings()
    url = contact_url(settings)
    await send("🔎 Adminga xabar berildi. To'lov chekini tayyorlab turing." + (" Tezroq hal qilish uchun yozing 👇" if url else ""),
               [[InlineKeyboardButton("💬 Adminga yozish", url=url)]] if url else None)
    # Tugma qayta bosilsa adminlar takroriy xabar olmaydi
    asked = context.user_data.setdefault("card_help", [])
    if order.id in asked:
        return
    asked.append(order.id)
    for admin_id in {ADMIN_ID, MANAGER_ID}:
        await context.bot.send_message(
            chat_id=admin_id, parse_mode="HTML",
            text=f"❓ <b>«To'ladim, lekin yoqilmadi»</b>\n\n👤 {user_label(user)}\n🧾 #{order.id} · {order.days} kun · "
                 f"<b>{format_price(order.pay_amount)}</b>\n\nKartani tekshirib, pul tushgan bo'lsa tasdiqlang:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ To'landi", callback_data=f"padm_paid_{order.id}")]]),
        )


async def _join_premium_chat(update, context, user, settings, send) -> None:
    if not is_premium(user):
        await send("💎 Guruhga kirish uchun premium kerak.",
                   [[InlineKeyboardButton("💎 Premium olish", callback_data="prem_open")]] if settings.enabled else None)
        return
    if not settings.premium_chat_id or not settings.premium_chat_link:
        await send("⚠️ Premium guruh hali ulanmagan. Muddatingiz saqlanadi.")
        return
    if settings.group_requires_sub and not await ensure_channel_access(
        update, context, action="Premium guruhga kirish", allow_premium=False,
    ):
        return
    try:
        # Avval muddati tugab chiqarilgan bo'lsa, bloklangan bo'lib qolmasin
        await context.bot.unban_chat_member(
            chat_id=settings.premium_chat_id, user_id=user.telegram_id, only_if_banned=True,
        )
    except TelegramError as e:
        logger.warning("Premium guruhda blokni olib bo'lmadi (%s): %s", user.telegram_id, e)
    await send("👇 Tugmani bosib, qo'shilish so'rovini yuboring. Bot uni darhol tasdiqlaydi.",
               [[InlineKeyboardButton("🚪 Premium guruhga kirish", url=settings.premium_chat_link)]])


@user_registered_required
async def free_group_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """🆓 Bepul guruh: statistika + guruhga kirish + premiumga o'tish."""
    context.user_data['state'] = None
    settings = await PremiumSettings.get_settings()
    if not settings.free_chat_id:
        await update.message.reply_text("🆓 Bepul guruh hozircha ulanmagan.")
        return
    try:
        members = await context.bot.get_chat_member_count(chat_id=settings.free_chat_id)
    except TelegramError as e:
        logger.warning("Bepul guruh a'zolari sonini olib bo'lmadi: %s", e)
        members = None

    text = format_catalog(settings.free_chat_title or "Bepul guruh", members, await get_catalog_stats())
    rows = []
    if settings.free_chat_link:
        rows.append([InlineKeyboardButton("🚪 Guruhga kirish", url=settings.free_chat_link)])
    if settings.enabled:
        rows.append([InlineKeyboardButton("💎 Premiumga o'tish", callback_data="prem_open")])
    await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(rows) if rows else None, parse_mode="HTML")


async def _contact_reply(update, context, text: str) -> None:
    context.user_data['state'] = None
    url = contact_url(await PremiumSettings.get_settings())
    if not url:
        await update.message.reply_text("⚠️ Admin manzili hali kiritilmagan.")
        return
    await update.message.reply_text(
        text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💬 Adminga yozish", url=url)]]), parse_mode="HTML",
    )


@user_registered_required
async def contact_admin_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """📞 Admin bilan bog'lanish."""
    await _contact_reply(update, context, "📞 <b>Admin bilan bog'lanish</b>\n\nSavol yoki taklifingiz bo'lsa, yozing 👇")


@user_registered_required
async def advertise_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """🗞 Reklama berish."""
    await _contact_reply(update, context, "🗞 <b>Botga reklama berish</b>\n\nNarx va shartlarni admin aytadi. Reklamangiz haqida qisqacha yozing 👇")
