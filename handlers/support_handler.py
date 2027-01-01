"""✍️ Adminga bot ichida yozish va admin javobi.

Foydalanuvchi xabari (matn, rasm, chek, ovozli) ADMIN_ID/MANAGER_ID ga nusxalanadi, "↩️ Javob berish" bilan javob qaytadi.
Holat user_data['state'] da: "SUPPORT_contact" / "SUPPORT_ads" (foydalanuvchi) yoki "SUPPORT_REPLY_<telegram_id>" (admin).
"""
import importlib
import logging
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import Forbidden, TelegramError
from telegram.ext import ApplicationHandlerStop, ContextTypes

from database import PremiumSettings, User
from services.premium import user_label
from utils.admin_btns import get_admin_keyboard
from utils.decorators import user_registered_required
from utils.profile import refresh_profile
from utils.settings import ADMIN_ID, MANAGER_ID

logger = logging.getLogger(__name__)

TOPICS = {"contact": "📞 Yangi murojaat", "ads": "🗞 Reklama bo'yicha murojaat"}
LIMIT, LIMIT_SECONDS = 5, 600  # bir odam 10 daqiqada ko'pi bilan 5 ta murojaat yuboradi

# `utils/__init__` star-import qilgani uchun `utils.user_btns` atributi modul emas, ro'yxat
USER_LABELS = {v for k, v in vars(importlib.import_module("utils.user_btns")).items() if k.startswith("BTN_")}


def contact_rows(settings: PremiumSettings, topic: str = "contact") -> list[list[InlineKeyboardButton]]:
    """Admin bilan bog'lanishning ikki yo'li: shaxsiy chat (manzil kiritilgan bo'lsa) va bot ichida."""
    rows = [[InlineKeyboardButton("✍️ Shu yerda yozish", callback_data=f"sup_{topic}")]]
    if settings.contact:
        rows.insert(0, [InlineKeyboardButton("💬 Adminga yozish", url=f"https://t.me/{settings.contact}")])
    return rows


@user_registered_required
async def contact_admin_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """📞 Admin bilan bog'lanish."""
    context.user_data['state'] = None
    await update.message.reply_text(
        "📞 <b>Admin bilan bog'lanish</b>\n\nSavol yoki taklifingiz bo'lsa, yozing 👇", parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(contact_rows(await PremiumSettings.get_settings())),
    )


@user_registered_required
async def advertise_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """🗞 Reklama berish."""
    context.user_data['state'] = None
    settings = await PremiumSettings.get_settings()
    rows = contact_rows(settings, "ads")
    text = "🗞 <b>Botga reklama berish</b>\n\nNarx va shartlarni admin aytadi. Reklamangiz haqida qisqacha yozing 👇"
    if settings.ads_link:
        rows.insert(0, [InlineKeyboardButton("📢 Reklama kanali", url=settings.ads_link)])
        text = "🗞 <b>Botga reklama berish</b>\n\nReklama kanalimizni ko'ring yoki adminga yozing 👇"
    await update.message.reply_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows))


@user_registered_required
async def support_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """sup_contact | sup_ads | sup_reply_<telegram_id>"""
    query = update.callback_query
    action = query.data.removeprefix("sup_")
    chat_id = update.effective_chat.id
    if action.startswith("reply_"):
        if update.effective_user.id not in (ADMIN_ID, MANAGER_ID):
            await query.answer("⛔ Ruxsat yo'q", show_alert=True)
            return
        await query.answer()
        target = await User.get_or_none(telegram_id=int(action.removeprefix("reply_")))
        if target is None:
            await context.bot.send_message(chat_id=chat_id, text="⚠️ Foydalanuvchi topilmadi.")
            return
        context.user_data['state'] = f"SUPPORT_REPLY_{target.telegram_id}"
        await context.bot.send_message(
            chat_id=chat_id, parse_mode="HTML",
            text=f"↩️ {user_label(target)}\n\nJavobingizni bitta xabarda yuboring (matn, rasm, fayl).\n\n❌ Bekor qilish: /cancel",
        )
    elif action in TOPICS:
        await query.answer()
        context.user_data['state'] = f"SUPPORT_{action}"
        await context.bot.send_message(
            chat_id=chat_id,
            text="✍️ Xabaringizni bitta xabarda yuboring: matn, rasm, chek yoki ovozli xabar. "
                 "Admin javobi shu yerga keladi.\n\n❌ Bekor qilish: /cancel",
        )


def _is_menu_button(text: str | None, user_id: int) -> bool:
    return bool(text) and (text in USER_LABELS or text == "🔐 Admin panel" or any(
        text == button.text for row in get_admin_keyboard(user_id).keyboard for button in row))


async def _deliver(bot, chat_id: int, title: str, message, button: InlineKeyboardButton) -> None:
    """Sarlavha + xabar nusxasi. direct=True: nusxa navbatsiz ketadi, sarlavha undan keyin kelib qolmasin."""
    await bot.send_message(chat_id=chat_id, text=title, parse_mode="HTML", direct=True)
    await bot.copy_message(chat_id=chat_id, from_chat_id=message.chat_id, message_id=message.message_id,
                           reply_markup=InlineKeyboardMarkup([[button]]))


async def support_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Boshqa handlerlardan oldin (group=-1) ishlaydi; murojaat kutilmayotgan bo'lsa xabar o'z yo'lida davom etadi."""
    message, data = update.message, context.user_data
    state, album = data.get('state') or "", message.media_group_id
    first = state.startswith("SUPPORT_")
    if first:
        if message.text and message.text.startswith("/"):
            if not message.text.startswith("/cancel"):  # /cancel — cancel_state_handler ishi
                data['state'] = None
            return
        # Holat await'dan oldin yopiladi: ketma-ket kelgan ikkinchi xabar ikkinchi murojaat bo'lib ketmasin
        data['state'] = None
        if _is_menu_button(message.text, update.effective_user.id):
            return
        if album:
            data['support_album'] = (album, state)
    elif album and data.get('support_album', (None,))[0] == album:
        state = data['support_album'][1]  # albomning qolgan rasmlari alohida update bo'lib keladi
    else:
        return

    if state.startswith("SUPPORT_REPLY_"):
        await _send_reply(update, context, int(state.removeprefix("SUPPORT_REPLY_")), first)
    else:
        await _send_request(update, context, state.removeprefix("SUPPORT_"), first)
    raise ApplicationHandlerStop


async def _send_request(update, context, topic: str, first: bool) -> None:
    message, data = update.message, context.user_data
    if first:
        now = time.time()
        recent = [t for t in data.get('support_times', []) if t > now - LIMIT_SECONDS]
        if len(recent) >= LIMIT:
            data.pop('support_album', None)
            await message.reply_text("⏳ Ko'p xabar yubordingiz. 10 daqiqadan keyin qayta yozing.")
            return
        data['support_times'] = recent + [now]
    user = await User.get_or_none(telegram_id=update.effective_user.id)
    if user is None:
        await message.reply_text("⚠️ Avval /start bosing.")
        return
    await refresh_profile(user, update.effective_user)

    button = InlineKeyboardButton("↩️ Javob berish", callback_data=f"sup_reply_{user.telegram_id}")
    delivered = False
    for admin_id in {ADMIN_ID, MANAGER_ID}:
        try:
            await _deliver(context.bot, admin_id, f"<b>{TOPICS[topic]}</b>\n\n👤 {user_label(user)}", message, button)
            delivered = True
        except TelegramError as e:
            logger.warning("Murojaatni adminga (%s) yuborib bo'lmadi: %s", admin_id, e)
    if first:
        await message.reply_text("✅ Xabaringiz adminga yuborildi. Javob shu yerga keladi." if delivered
                                 else "❌ Xabar yuborilmadi. Birozdan keyin qayta urinib ko'ring.")


async def _send_reply(update, context, telegram_id: int, first: bool) -> None:
    message, admin = update.message, update.effective_user
    if admin.id not in (ADMIN_ID, MANAGER_ID):
        return
    try:
        await _deliver(context.bot, telegram_id, "💬 <b>Admin javobi:</b>", message,
                       InlineKeyboardButton("✍️ Javob yozish", callback_data="sup_contact"))
    except Forbidden:
        await message.reply_text("❌ Yuborilmadi: foydalanuvchi botni bloklagan.")
        return
    except TelegramError as e:
        logger.warning("Admin javobini yuborib bo'lmadi (%s): %s", telegram_id, e)
        await message.reply_text("❌ Javob yuborilmadi. Birozdan keyin qayta urinib ko'ring.")
        return
    if not first:
        return
    await message.reply_text("✅ Javob yuborildi.")
    user = await User.get_or_none(telegram_id=telegram_id)
    for other in {ADMIN_ID, MANAGER_ID} - {admin.id}:  # ikki admin bitta odamga ikki marta javob yozmasin
        await context.bot.send_message(chat_id=other, parse_mode="HTML",
                                       text=f"ℹ️ Bu murojaatga javob berildi: {user_label(user) if user else telegram_id}")
