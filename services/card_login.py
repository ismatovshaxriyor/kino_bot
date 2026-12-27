"""🔗 Karta egasining akkauntini admin panelidan ulash: bot QR kod yuboradi, egasi uni telefonidan skanerlaydi.

Kirish kodi chatda so'ralmaydi (Telegram chatga yozilgan kodni o'zi bekor qiladi). Yangi sessiya vaqtinchalik faylda
ochiladi va faqat kirish tugagach card.session ga aylanadi: cardwatch yarim tayyor faylni hech qachon ko'rmaydi.
"""
import asyncio
import logging
import os
from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.error import TelegramError

import cardwatch

logger = logging.getLogger(__name__)

PASSWORD_STATE = "PREM_CARD2FA"
LOGIN_SECONDS = 300
PASSWORD_TRIES = 3

QR_TEXT = (
    "🔗 <b>Karta akkauntini ulash</b>\n\n"
    "Karta egasi telefonida: <b>Telegram → Sozlamalar → Qurilmalar → Qurilma ulash</b> va shu QR kodni skanerlaydi.\n\n"
    "QR kod boshqa ekranda (kompyuter yoki ikkinchi telefonda) ochiq bo'lishi kerak. U har 30 soniyada o'zi yangilanadi, "
    "jami 5 daqiqa vaqt bor.\n\n⚠️ Bu rasmni hech kimga yubormang."
)

_task: asyncio.Task | None = None
_password: asyncio.Future | None = None


def is_connected() -> bool:
    return cardwatch.SESSION_FILE.exists()


def request_disconnect() -> None:
    """Sessiyani cardwatch ushlab turibdi, shuning uchun uni o'sha jarayonning o'zi yopadi."""
    cardwatch.LOGOUT_FILE.touch()


def stop_login() -> None:
    if _task and not _task.done():
        _task.cancel()


def give_password(text: str) -> bool:
    if _password is None or _password.done():
        return False
    _password.set_result(text)
    return True


def start_login(application, bot, chat_id: int, user_data: dict) -> None:
    global _task
    stop_login()
    _task = application.create_task(_login(bot, chat_id, user_data, _task))


def _qr_png(url: str) -> BytesIO:
    import qrcode
    buffer = BytesIO()
    qrcode.make(url).save(buffer, "PNG")
    buffer.seek(0)
    return buffer


async def _login(bot, chat_id: int, user_data: dict, previous: asyncio.Task | None) -> None:
    if previous is not None and not previous.done():
        await asyncio.wait([previous], timeout=15)  # eski urinish vaqtinchalik faylni bo'shatsin
    client = photo = None
    result = "❌ Ulab bo'lmadi. Birozdan keyin qayta urinib ko'ring."
    try:
        cardwatch.LOGIN_FILE.unlink(missing_ok=True)
        client = cardwatch.make_client(cardwatch.LOGIN_FILE)
        async with asyncio.timeout(LOGIN_SECONDS):
            await client.connect()
            qr = await client.qr_login()
            photo = await bot.send_photo(chat_id=chat_id, photo=_qr_png(qr.url), caption=QR_TEXT, parse_mode="HTML",
                                         protect_content=True, reply_markup=_STOP)
            await _wait_scan(client, qr, bot, photo, chat_id, user_data)
            me = await client.get_me()
        await client.disconnect()
        cardwatch.LOGOUT_FILE.unlink(missing_ok=True)
        os.replace(cardwatch.LOGIN_FILE, cardwatch.SESSION_FILE)
        logger.info("Karta akkaunti panel orqali ulandi")
        result = (f"✅ Ulandi: {me.first_name or 'akkaunt'}.\n\nBir-ikki daqiqada «💳 Karta to'lovi» bo'limida "
                  "«Avtomatik tasdiqlash: 🟢 ishlayapti» chiqadi (karta raqami ham kiritilgan bo'lsa).")
    except TimeoutError:
        result = "⌛ Vaqt tugadi, akkaunt ulanmadi. Qayta urinib ko'ring."
    except asyncio.CancelledError:
        result = "❌ Ulash bekor qilindi."
    except WrongPassword:
        result = "❌ Parol noto'g'ri. Birozdan keyin qayta urinib ko'ring."
    except Exception as e:
        logger.error("Karta akkauntini ulab bo'lmadi: %s", type(e).__name__)
        if type(e).__name__ == "ApiIdInvalidError":
            result = "❌ API ID yoki API hash noto'g'ri. «🔑 API kalit» orqali qayta kiriting."
    finally:
        if user_data.get("state") == PASSWORD_STATE:
            user_data["state"] = None
        if client is not None:
            await _drop_client(client)
        if photo is not None:
            try:
                await bot.delete_message(chat_id=chat_id, message_id=photo.message_id)
            except TelegramError:
                pass
    await bot.send_message(chat_id=chat_id, text=result, reply_markup=_CARD_PAGE)


async def _wait_scan(client, qr, bot, photo, chat_id: int, user_data: dict) -> None:
    from telethon.errors import SessionPasswordNeededError
    while True:
        try:
            await qr.wait()
            return
        except asyncio.TimeoutError:
            await qr.recreate()
            await bot.edit_message_media(chat_id=chat_id, message_id=photo.message_id, reply_markup=_STOP,
                                         media=InputMediaPhoto(_qr_png(qr.url), caption=QR_TEXT, parse_mode="HTML"))
        except SessionPasswordNeededError:
            await _ask_password(client, bot, chat_id, user_data)
            return


class WrongPassword(Exception):
    pass


async def _ask_password(client, bot, chat_id: int, user_data: dict) -> None:
    global _password
    from telethon.errors import PasswordHashInvalidError
    question = ("🔐 Akkauntda ikki bosqichli parol bor. Shu parolni yuboring.\n\n"
                "Xabaringiz darhol o'chiriladi, parol hech qayerda saqlanmaydi.")
    for _ in range(PASSWORD_TRIES):
        _password = asyncio.get_running_loop().create_future()
        user_data["state"] = PASSWORD_STATE
        await bot.send_message(chat_id=chat_id, text=question, reply_markup=_STOP)
        try:
            await client.sign_in(password=await _password)
            return
        except PasswordHashInvalidError:
            question = "⚠️ Parol noto'g'ri. Qayta yuboring."
        finally:
            _password = None
    raise WrongPassword


async def _drop_client(client) -> None:
    """Tugallanmagan urinishdan akkauntda ochiq sessiya ham, faylda kalit ham qolmasin."""
    try:
        if cardwatch.LOGIN_FILE.exists():
            if client.is_connected() and await client.is_user_authorized():
                await client.log_out()
        await client.disconnect()
    except Exception as e:
        logger.warning("Tugallanmagan ulanishni yopib bo'lmadi: %s", type(e).__name__)
    cardwatch.LOGIN_FILE.unlink(missing_ok=True)


_STOP = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Bekor qilish", callback_data="padm_cardstop")]])
_CARD_PAGE = InlineKeyboardMarkup([[InlineKeyboardButton("💳 Karta to'lovi", callback_data="padm_card")]])
