"""Foydalanuvchi menyusi: 🍿 Kinolar / 📺 Serial / 👤 Kabinet bo'limlari.

Asosiy menyuda faqat shu 3 ta tugma bor (utils/user_btns.py), qolgan funksiyalar ichki menyularda.
"""
from datetime import date

from telegram import Update
from telegram.ext import ContextTypes

from database import PremiumSettings, User, UserMovieHistory
from services.premium import format_minutes, format_until, is_premium, minutes_left
from utils import get_user_keyboard, movies_menu_keyboard, cabinet_keyboard
from utils.decorators import user_registered_required


@user_registered_required
async def movies_menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """🍿 Kinolar — qidirish usullari menyusi."""
    context.user_data['state'] = None
    await update.message.reply_text(
        "🍿 <b>Kinolar</b>\n\nQidirish usulini tanlang 👇",
        reply_markup=movies_menu_keyboard(),
        parse_mode="HTML",
    )


@user_registered_required
async def cabinet_menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """👤 Kabinet — shaxsiy bo'lim menyusi."""
    context.user_data['state'] = None
    settings = await PremiumSettings.get_settings()
    user = await User.get(telegram_id=update.effective_user.id)
    await update.message.reply_text(
        f"👤 <b>Kabinet</b>\n\n{premium_status(user, settings.enabled)}Shaxsiy bo'limni tanlang 👇",
        reply_markup=cabinet_keyboard(has_contact=bool(settings.contact)),
        parse_mode="HTML",
    )


def premium_status(user, enabled: bool) -> str:
    """Kabinetdagi premium qatori (premium yoqilmagan va muddat bo'lmasa bo'sh)."""
    if is_premium(user):
        return f"💎 Premium: yana <b>{format_minutes(minutes_left(user))}</b> ({format_until(user.premium_until)} gacha)\n\n"
    return "💎 Premium: <b>yo'q</b>\n\n" if enabled else ""


async def back_to_main_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """🏠 Asosiy menyu (tekshiruvsiz: foydalanuvchi har doim qaytib chiqa olsin)."""
    context.user_data['state'] = None
    await update.message.reply_text(
        "🏠 <b>Asosiy menyu</b>",
        reply_markup=await get_user_keyboard(update.effective_user.id),
        parse_mode="HTML",
    )


@user_registered_required
async def serial_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """📺 Serial — admin '📺 Serial' deb belgilagan kinolar ro'yxati (sahifalanadi)."""
    # callbacks handlers'ni import qilgan modulga bog'liq bo'lmaslik uchun (aylanma import) — kech import
    from callbacks.user_callbacks import get_movies_by_filter, get_movies_keyboard

    context.user_data['state'] = None
    movies, total, total_pages = await get_movies_by_filter("series", "all", 1)
    if not movies:
        await update.message.reply_text("📭 Hozircha seriallar qo'shilmagan.")
        return

    keyboard = await get_movies_keyboard(movies, 1, total_pages, "series", "all")
    await update.message.reply_text(
        f"📺 <b>Seriallar</b>\n\n📊 Jami: {total} ta",
        reply_markup=keyboard,
        parse_mode="HTML",
    )


def format_user_stats(user: User, watched: int, referrals: int, ai_limit: int, today: date | None = None) -> str:
    today = today or date.today()
    ai_used = user.ai_usage if user.ai_usage_date == today else 0
    joined = user.created_at.strftime("%d.%m.%Y") if user.created_at else "—"
    return (
        "📈 <b>Mening statistikam</b>\n\n"
        f"📅 Botga qo'shilgan sana: <b>{joined}</b>\n"
        f"🎬 Ko'rganlaringiz: <b>{watched} ta</b>\n"
        f"🤖 Bugungi AI so'rovlar: <b>{ai_used}/{ai_limit}</b>\n"
        f"🤝 Taklif qilgan do'stlaringiz: <b>{referrals} kishi</b>"
    )


@user_registered_required
async def my_stats_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """📈 Mening statistikam."""
    from handlers.common_handler import DAILY_LIMIT

    user = await User.get(telegram_id=update.effective_user.id)
    watched = await UserMovieHistory.filter(user=user).count()
    referrals = await User.filter(referred_by=user).count()
    await update.message.reply_text(
        format_user_stats(user, watched, referrals, DAILY_LIMIT), parse_mode="HTML"
    )
