import asyncio
from functools import wraps
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from telegram.ext import ContextTypes
from utils import MANAGER_ID, ADMIN_ID

class PermissionDenied(Exception):
    pass


def admin_required(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        from database import User
        user_id = update.effective_user.id
        user = await User.get_or_none(telegram_id=user_id)

        if not ((user and user.user_type == 'admin') or user_id in (ADMIN_ID, MANAGER_ID)):
            text = "⛔ Sizda bu amalni bajarish uchun ruxsat yo'q."
            if update.callback_query:
                await update.callback_query.answer(text, show_alert=True)
            elif update.message:
                await update.message.reply_text(text)
            return None

        return await func(update, context, *args, **kwargs)
    return wrapper


async def ensure_channel_access(update: Update, context: ContextTypes.DEFAULT_TYPE, *,
                                resume: str | None = None, action: str = "Botdan foydalanish",
                                allow_premium: bool = True) -> bool:
    """
    Foydalanuvchi barcha majburiy kanallarga a'zo bo'lsa True qaytaradi.
    A'zo bo'lmasa kanallar ro'yxatini ko'rsatadi va False qaytaradi (chaqiruvchi to'xtashi kerak).

    Tekshiruv "kechiktirilgan": u faqat kinoni ochish va AI kabi nuqtalarda chaqiriladi,
    menyu va ro'yxatlar tekshiruvsiz ishlaydi.
    resume — kino argumenti ("41", "movie_41" yoki "part_<id>"): a'zo bo'lgach "✅ Tekshirish"
    bosilganda shu kino o'zi ochiladi.
    allow_premium=False — premium egasidan ham obuna so'raladi (premium guruhga kirishda).
    """
    from utils.cache import get_channels
    from utils.checker import is_user_subscribed
    from services.premium import is_premium, reward_referrer

    # Oldingi to'silgan urinishdan qolgan kino endi eskirgan: "✅ Tekshirish" faqat oxirgi so'ralganini ochsin
    context.user_data.pop('pending_movie', None)

    user_id = update.effective_user.id
    channels = await get_channels()

    if not channels:
        # Kanallar yo'q bo'lsa, tekshiruvsiz o'tkazish
        await reward_referrer(context.bot, user_id)
        return True

    # Admin yoki managerlar majburiy a'zolik tekshiruvidan ozod
    if user_id in (ADMIN_ID, MANAGER_ID):
        return True
    from database import User
    from database.user_model import USER_TYPE
    user = await User.get_or_none(telegram_id=user_id)
    if user and user.user_type == USER_TYPE.ADMIN:
        return True
    if allow_premium and is_premium(user):
        return True

    # Har bir kanal uchun Telegram API so'rovi tarmoq orqali ketadi —
    # ketma-ket (sequential) tekshirish kanallar soni ortgani sayin har
    # bir foydalanuvchi amalini chiziqli sekinlashtiradi. Parallel
    # yuborib, eng sekin so'rov vaqtigacha kutamiz (N marta emas, 1 marta).
    membership_results = await asyncio.gather(*(
        is_user_subscribed(context.bot, user_id, channel)
        for channel in channels
    ))
    not_subscribed = [
        channel for channel, is_member in zip(channels, membership_results) if not is_member
    ]
    if not not_subscribed:
        await reward_referrer(context.bot, user_id)
        return True

    # A'zo bo'lmagan kanallar (+ tekshirilmaydigan botlar) ro'yxatini ko'rsatish
    from utils.checker import is_bot_entry, subscription_rows
    rows = await subscription_rows(context.bot, channels, not_subscribed)
    if allow_premium:
        from database import PremiumSettings
        if (await PremiumSettings.get_settings()).enabled:
            rows.append([InlineKeyboardButton("👑 VIP — obunasiz ko'rish", callback_data="prem_open")])
    keyboard = InlineKeyboardMarkup(rows)
    bot_hint = ("\n🤖 <i>Bot bo'lsa, unga o'tib /start bosing.</i>\n"
                if any(is_bot_entry(ch) for ch in channels) else "")

    chat = update.effective_chat
    if chat is None:
        return False
    if resume is not None:
        context.user_data['pending_movie'] = resume
    if update.callback_query:
        try:
            await update.callback_query.answer()
        except TelegramError:
            pass  # allaqachon javoblangan yoki tarmoq xatosi — so'rov xabari baribir yuborilsin
    # update.message tahrirlangan xabar va callback'larda None bo'ladi — chat_id orqali yuboramiz
    await context.bot.send_message(
        chat_id=chat.id,
        text=f"⚠️ <b>{action} uchun quyidagi kanallarga a'zo bo'ling:</b>\n\n"
             "<i>(Agar kanal yoki guruh yopiq bo'lsa, unga qo'shilish so'rovi yuboring)</i>\n"
             f"{bot_hint}\n"
             "A'zo bo'lgach yoki so'rov yuborgach, pastdagi <b>\"✅ Tekshirish\"</b> tugmasini bosing.",
        reply_markup=keyboard,
        parse_mode="HTML",
    )
    return False


async def send_vip_prompt(bot, chat_id: int, user, movie) -> None:
    """VIP kino yopiq bo'lsa chiqadigan xabar."""
    from html import escape
    from database import PremiumSettings
    from services.premium import is_premium

    enabled = (await PremiumSettings.get_settings()).enabled
    reason = ("Bepul sinovda VIP kinolar ochilmaydi. Ko'rish uchun tarif oling 👇" if is_premium(user) and enabled
              else "Bu kinoni faqat VIP foydalanuvchilar ko'ra oladi 👇" if enabled
              else "Bu kino hozircha yopiq.")
    await bot.send_message(
        chat_id=chat_id, parse_mode="HTML", text=f"👑 <b>{escape(movie.movie_name)}</b> — VIP kino\n\n{reason}",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("👑 VIP olish", callback_data="prem_open")]]) if enabled else None,
    )


async def can_open_movie(user, movie, user_id: int) -> bool:
    """VIP cheklovi (kanal obunasi emas): oddiy kino hammaga, VIP kino admin va to'liq VIP egasiga ochiq."""
    from services.premium import has_vip_access
    from utils.movie_card import is_privileged, is_vip_movie

    return not await is_vip_movie(movie) or is_privileged(user, user_id) or await has_vip_access(user)


async def ensure_movie_access(update: Update, context: ContextTypes.DEFAULT_TYPE, movie, *, resume: str) -> bool:
    """Kinoni ochishdan oldingi yagona tekshiruv: avval VIP, keyin majburiy kanallar."""
    from database import User

    user = await User.get_or_none(telegram_id=update.effective_user.id)
    if await can_open_movie(user, movie, update.effective_user.id):
        return await ensure_channel_access(update, context, resume=resume, action="Kinoni ko'rish")

    context.user_data.pop('pending_movie', None)
    if update.callback_query:
        try:
            await update.callback_query.answer()
        except TelegramError:
            pass
    await send_vip_prompt(context.bot, update.effective_chat.id, user, movie)
    return False


def channel_subscription_required(func):
    """Funksiya boshida ensure_channel_access() ni chaqiruvchi decorator (hozir faqat AI yordamchi uchun)."""
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        if not await ensure_channel_access(update, context):
            return None
        return await func(update, context, *args, **kwargs)
    return wrapper


def user_registered_required(func):
    """
    Foydalanuvchi bazada mavjudligini tekshiradi.
    Mavjud bo'lmasa /start bosishni so'raydi.
    """
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        from database import User

        user_id = update.effective_user.id
        user = await User.get_or_none(telegram_id=user_id)
        if user is not None:
            return await func(update, context, *args, **kwargs)

        text = "⚠️ Siz hali ro'yxatdan o'tmagansiz.\n\nIltimos avval /start buyrug'ini bosing."
        if update.callback_query:
            await update.callback_query.answer("Avval /start bosing", show_alert=True)
            await context.bot.send_message(chat_id=update.effective_chat.id, text=text)
        elif update.message:
            await update.message.reply_text(text)
        return None

    return wrapper
