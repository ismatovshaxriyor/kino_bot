import logging
import os
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from database import User
from utils import error_notificator, get_user_keyboard
from utils.profile import refresh_profile
from utils.redis_manager import r

logger = logging.getLogger(__name__)

START_COOLDOWN = 3  # soniya: shu oraliqda qayta bosilgan oddiy /start ga javob berilmaydi


# Start rasmi: loyiha ildiziga nisbatan yo'l. Boshqa bot nusxasida .env dagi START_IMAGE bilan almashtiriladi.
START_IMAGE_PATH = Path(__file__).resolve().parent.parent / os.environ.get("START_IMAGE", "IMG_7403.PNG")

# Telegram birinchi yuklashda qaytargan file_id — keyingi /start larda fayl qayta yuklanmaydi
_start_image_file_id: str | None = None


async def _send_start_photo(message, caption, reply_markup):
    global _start_image_file_id

    if _start_image_file_id:
        try:
            return await message.reply_photo(
                photo=_start_image_file_id, caption=caption, parse_mode="HTML", reply_markup=reply_markup,
            )
        except BadRequest:
            # file_id eskirgan (masalan, token almashgan) — fayldan qayta yuklaymiz
            _start_image_file_id = None

    if not START_IMAGE_PATH.exists():
        raise FileNotFoundError(f"{START_IMAGE_PATH.name} topilmadi")
    with START_IMAGE_PATH.open("rb") as img:
        sent = await message.reply_photo(
            photo=img, caption=caption, parse_mode="HTML", reply_markup=reply_markup,
        )
    _start_image_file_id = sent.photo[-1].file_id
    return sent


def _start_caption(first_name: str, created: bool) -> str:
    if created:
        return (
            "👋 <b>Xush kelibsiz!</b>\n\n"
            f"Assalomu alaykum, <b>{first_name}</b>.\n"
            "🔎 Kino izlash uchun pastdagi tugmadan foydalaning.\n"
            "🎯 Yoki kino kodini chatga yuboring."
        )
    return (
        "👋 <b>Qaytganingizdan xursandmiz!</b>\n\n"
        f"Salom, <b>{first_name}</b>.\n"
        "🔎 Kino izlash uchun pastdagi tugmadan foydalaning.\n"
        "🎯 Yoki kino kodini chatga yuboring."
    )


async def _is_repeated_start(telegram_id: int) -> bool:
    """Ketma-ket bosilgan /start. SET NX atomar: update'lar parallel ishlansa ham faqat bittasi o'tadi."""
    try:
        return not await r.set(f"start:{telegram_id}", "1", nx=True, ex=START_COOLDOWN)
    except Exception as e:
        logger.warning("/start takrorini tekshirib bo'lmadi: %s", e)
        return False


async def _pin_once(bot, chat_id: int, message_id: int):
    """Salomlashuv xabarini faqat chatda hali qadalgan xabar bo'lmasa qadaydi (har /start da qayta qadalmasin)."""
    try:
        if (await bot.get_chat(chat_id)).pinned_message:
            return
        await bot.pin_chat_message(chat_id=chat_id, message_id=message_id, disable_notification=True)
    except TelegramError:
        # Qadash ikkinchi darajali: xato bo'lsa ham menyu yuborilishi kerak
        pass


async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/start obuna so'ramaydi: foydalanuvchi darhol ro'yxatga olinadi, kanalga a'zolik faqat kinoni ochishda tekshiriladi.

    Kino/referal faqat shu buyruqning argumentidan olinadi. user_data['pending_movie'] bu yerda o'qilmaydi:
    aks holda to'silgan kinodan keyin oddiy /start menyu o'rniga yana obuna so'rardi.
    """
    first_name = update.effective_chat.first_name
    last_name = update.effective_chat.last_name
    username = update.effective_chat.username
    telegram_id = update.effective_chat.id
    start_arg = context.args[0] if context.args else ""

    # Barcha statelarni to'liq tozalash
    context.user_data.clear()

    try:
        referrer = None
        if start_arg.startswith("ref_"):
            ref_id_raw = start_arg[len("ref_"):]
            if ref_id_raw.isdecimal() and int(ref_id_raw) != telegram_id:
                referrer = await User.get_or_none(telegram_id=int(ref_id_raw))

        defaults = {
            'first_name': first_name,
            'last_name': last_name if last_name else None,
            'username': username if username else None,
        }
        if referrer:
            defaults['referred_by'] = referrer

        user, created = await User.get_or_create(telegram_id=telegram_id, defaults=defaults)

        if not created:
            await refresh_profile(user, update.effective_chat)

        if start_arg.isdecimal():
            from handlers.inline_query_handler import inline_movie_command_handler
            return await inline_movie_command_handler(update, context)

        if await _is_repeated_start(telegram_id):
            return

        inline_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔎 Kino izlash", switch_inline_query_current_chat="")]
        ])
        caption = _start_caption(first_name, created)
        welcome_message = None

        try:
            welcome_message = await _send_start_photo(update.message, caption, inline_keyboard)
        except (BadRequest, OSError):
            # Fallback: old text welcome if image cannot be sent.
            welcome_message = await context.bot.send_message(
                chat_id=telegram_id, text=caption, parse_mode="HTML", direct=True,
            )

        if welcome_message:
            await _pin_once(context.bot, telegram_id, welcome_message.message_id)

        # direct=True: rasm navbatsiz ketadi, menyu navbatda qolib undan ajralib qolmasin
        await context.bot.send_message(
            chat_id=telegram_id, text="👇 Menyu:", reply_markup=await get_user_keyboard(telegram_id), direct=True,
        )

    except Exception as e:
        await error_notificator.notify(context, e, update)


