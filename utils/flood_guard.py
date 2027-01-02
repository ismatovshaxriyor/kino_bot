"""Spam himoyasi: bitta amal haddan tashqari tez takrorlansa, ortiqchasi e'tiborsiz qoldiriladi.

Ban yoki pauza yo'q: har amal alohida hisoblanadi, ya'ni /start ni ko'p bosgan odam kinoni bemalol qidiraveradi.
Ortiqcha bosishga ora-sira hazil javob qaytadi. main.py da hamma handlerdan oldin (group=-3) turadi.
Hisob shu jarayon xotirasida: bot bitta jarayonda ishlaydi, har update uchun Redis/baza so'rovi kerak emas.
"""
import importlib
import logging
import random
import re
import time
from collections import deque

from telegram import Update
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop, ContextTypes

from database import User
from database.user_model import USER_TYPE

from .settings import ADMIN_ID, MANAGER_ID

logger = logging.getLogger(__name__)

WINDOW = 10          # soniya
REPEAT_LIMIT = 5     # bitta buyruq yoki menyu tugmasi
ACTION_LIMIT = 15    # kino ochish, matn yozish, xabar ostidagi tugmalar (varaqlash tez bo'lishi tabiiy)
INLINE_LIMIT = 40    # inline qidiruv har harfda so'rov yuboradi
JOKE_EVERY = 5       # bir odamga hazil xabar shundan tez-tez yuborilmaydi, soniya
ADMIN_TTL = 600      # bazadagi adminlikni qayta so'ramaslik muddati
MAX_TRACKED = 5000   # shundan oshsa eskirgan yozuvlar tozalanadi

# import_module: `from . import user_btns` shu nomli funksiyani qaytaradi
_buttons = vars(importlib.import_module("utils.user_btns"))
MENU_BUTTONS = frozenset(v for k, v in _buttons.items() if k.startswith("BTN_") and isinstance(v, str))

# Tugma bosilganda ham chiqadi (Telegram chegarasi 200 belgi)
JOKES = (
    "😅 Tugma ham charchadi, biroz dam bering.",
    "🎬 Bu janr «Tez va g'azabli» ekan-da?",
    "🐢 Sekinroq, men Flash emasman.",
    "🍿 Popkorn olib keling, ungacha ulguraman.",
    "🤖 Men robotman, lekin menda ham asab bor.",
    "🎮 Bu o'yin emas, ball berilmaydi.",
    "🏆 Eng tez barmoq nominatsiyasi g'olibi — siz!",
    "🥁 Zo'r ritm! Baraban chalib ko'rganmisiz?",
    "🛗 Lift tugmasini ham shunday bosasizmi? U ham tezroq kelmaydi.",
    "📞 Eshitdim, eshitdim! Bir marta bossangiz ham yetadi.",
    "🎥 Kadr! Endi shu sahnani sekinroq takrorlaymiz.",
    "☕ Bir piyola choy iching, tugma qochib ketmaydi.",
    "🧘 Chuqur nafas oling… Endi bir marta bosing.",
    "🦸 Supergeroy tezligi aniqlandi. Plashingiz qayerda?",
    "🔨 Bu tugma, mix emas.",
    "😎 «Matritsa»dagi Neo ham bunchalik tez emasdi.",
    "🎞 Bu filmni ko'rganman: oxirida tugma sinadi.",
    "🐇 Shoshilmang, kino qochib ketmaydi.",
    "🙈 Ko'rmadim, qaytaring. Hazil! Qaytarmang.",
    "🚀 Ilon Mask sizni ishga chaqiryapti: raketa tugmasini bosish kerak ekan.",
    "💪 Barmoq mashqi tugadimi? Endi kino ko'ramizmi?",
    "🕵️ Shubhali tezlik! Sherlok Xolms ishga kirishdi.",
    "🎭 Dramani kinoga qoldiring, tugmaga rahm qiling.",
    "⏳ Yaxshi kino kutishga arziydi, men ham.",
)

_events: dict[tuple[int, str], deque] = {}   # (user_id, amal) -> o'tkazilgan amallar vaqti
_admins: dict[int, tuple[bool, float]] = {}  # user_id -> (adminmi, natija amal qilish muddati)
_jokes: dict[int, tuple[str, float]] = {}    # user_id -> (oxirgi hazil, vaqti)


def _classify(update: Update) -> tuple[str, int, float] | None:
    """(amal, chegara, vaqt) yoki None — to'lov, guruhga qo'shilish, a'zolik kabi hisobga olinmaydigan update.

    Xabarda Telegram vaqti olinadi: bot o'chiq turganda yig'ilgan xabarlar birdan kelsa, spam deb hisoblanmasin.
    """
    if update.inline_query:
        return "inline", INLINE_LIMIT, time.time()
    if update.callback_query:
        # "umovie_41" va "umovie_42" — bitta amal
        return "cb:" + re.split(r"\d", update.callback_query.data or "", maxsplit=1)[0], ACTION_LIMIT, time.time()
    message = update.message or update.edited_message
    if not message or message.successful_payment:
        return None
    text = message.text or ""
    if message.chat.type != "private" and not text.startswith("/"):
        return None  # guruhdagi oddiy suhbat
    stamp = (message.edit_date or message.date).timestamp()
    if text.startswith("/"):
        command, *args = text.split()
        command = command.split("@")[0].lower()
        if command == "/kino" or (command == "/start" and args):
            return "movie", ACTION_LIMIT, stamp  # kino havolasi oddiy /start bilan aralashmasin
        return command, REPEAT_LIMIT, stamp
    if text in MENU_BUTTONS:
        return text, REPEAT_LIMIT, stamp
    return "text", ACTION_LIMIT, stamp


def _prune(now: float) -> None:
    for key in [k for k, q in _events.items() if not q or q[-1] < now - WINDOW]:
        del _events[key]
    for uid in [u for u, (_, until) in _admins.items() if until < now]:
        del _admins[uid]
    for uid in [u for u, (_, at) in _jokes.items() if at < now - WINDOW]:
        del _jokes[uid]


def _allowed(user_id: int, action: str, limit: int, stamp: float) -> bool:
    """Faqat o'tkazilgan amallar sanaladi: bosishda davom etsa ham, har WINDOW da `limit` tasi baribir ishlaydi."""
    queue = _events.setdefault((user_id, action), deque())
    while queue and queue[0] <= stamp - WINDOW:
        queue.popleft()
    if len(queue) >= limit:
        return False
    queue.append(stamp)
    return True


async def _is_admin(user_id: int, now: float) -> bool:
    """Admin ketma-ket kino forward qilganda birortasi yo'qolmasin. Bazadan faqat chegara oshganda so'raladi."""
    if user_id in (ADMIN_ID, MANAGER_ID):
        return True
    known = _admins.get(user_id)
    if known and known[1] > now:
        return known[0]
    try:
        user = await User.get_or_none(telegram_id=user_id)
    except Exception as e:
        logger.warning("Spam himoyasi: adminlikni tekshirib bo'lmadi: %s", e)
        return True  # bilmasak cheklamaymiz
    result = bool(user and user.user_type == USER_TYPE.ADMIN)
    _admins[user_id] = (result, now + ADMIN_TTL)
    return result


async def _joke(update: Update, context: ContextTypes.DEFAULT_TYPE, user_id: int, now: float) -> None:
    if update.inline_query:
        return
    last, at = _jokes.get(user_id, ("", 0.0))
    query = update.callback_query
    if not query and now - at < JOKE_EVERY:
        return
    text = random.choice([j for j in JOKES if j != last])
    _jokes[user_id] = (text, now)
    try:
        if query:
            await query.answer(text)  # har doim javob beriladi, aks holda tugma "aylanib" qoladi
        else:
            # direct=True: hazil navbatda oldingi javoblar ortida qolib ketmasin
            await context.bot.send_message(chat_id=update.effective_chat.id, text=text, direct=True)
    except TelegramError:
        pass


async def flood_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user or user.is_bot:
        return
    found = _classify(update)
    if not found:
        return
    action, limit, stamp = found
    now = time.time()
    if len(_events) > MAX_TRACKED:
        _prune(now)

    # Albom (10 tagacha rasm) foydalanuvchi uchun bitta amal
    message = update.message
    if message and message.media_group_id:
        if context.user_data.get("flood_album") == message.media_group_id:
            return
        context.user_data["flood_album"] = message.media_group_id

    if _allowed(user.id, action, limit, stamp):
        return
    # Buyruq va menyu tugmasi takrori adminda ham foydasiz, shuning uchun istisno faqat qolgan amallarda
    if limit != REPEAT_LIMIT and await _is_admin(user.id, now):
        return
    await _joke(update, context, user.id, now)
    raise ApplicationHandlerStop
