from telegram import KeyboardButton, ReplyKeyboardMarkup

from .settings import ADMIN_ID, MANAGER_ID


# DIQQAT: bu matnlar main.py dagi admin tugmalari (🎬 Kinolar, 📊 Statistika, 🔙 Ortga ...) regex'lari bilan
# to'qnashmasligi kerak — aks holda foydalanuvchi bosganda admin handleri ishga tushadi (tests/test_menu.py tekshiradi).
BTN_MOVIES = "🍿 Kinolar"
BTN_SERIAL = "📺 Serial"
BTN_CABINET = "👤 Kabinet"
BTN_MY_STATS = "📈 Mening statistikam"
BTN_HISTORY = "📜 Tarix"
BTN_BACK_MAIN = "🏠 Asosiy menyu"
BTN_BY_NAME = "🔍 Nomi bo'yicha"
BTN_BY_GENRE = "🎭 Janr bo'yicha"
BTN_BY_YEAR = "📅 Yil bo'yicha"
BTN_TOP = "🏆 Top kinolar"
BTN_AI = "🤖 AI yordamchi"
BTN_REFERRAL = "🤝 Do'stlarni taklif qilish"
BTN_PREMIUM = "💎 Premium guruh"
BTN_FREE_GROUP = "🆓 Bepul guruh"
BTN_CONTACT = "📞 Admin bilan bog'lanish"
BTN_ADS = "🗞 Reklama berish"

# Asosiy menyu
user_btns = [
    [KeyboardButton(BTN_MOVIES), KeyboardButton(BTN_SERIAL)],
    [KeyboardButton(BTN_CABINET)],
]

# 🍿 Kinolar ichki menyusi
movies_menu_btns = [
    [KeyboardButton(BTN_BY_YEAR), KeyboardButton(BTN_BY_GENRE)],
    [KeyboardButton(BTN_TOP), KeyboardButton(BTN_BY_NAME)],
    [KeyboardButton(BTN_BACK_MAIN)],
]

# 👤 Kabinet ichki menyusi
cabinet_btns = [
    [KeyboardButton(BTN_MY_STATS), KeyboardButton(BTN_HISTORY)],
    [KeyboardButton(BTN_AI)],
    [KeyboardButton(BTN_REFERRAL)],
    [KeyboardButton(BTN_BACK_MAIN)],
]


def movies_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(movies_menu_btns, resize_keyboard=True, one_time_keyboard=False)


def cabinet_keyboard(has_contact: bool = False) -> ReplyKeyboardMarkup:
    """has_contact — admin manzili kiritilgan bo'lsa bog'lanish va reklama tugmalari ham chiqadi."""
    rows = [row[:] for row in cabinet_btns]
    if has_contact:
        rows.insert(-1, [KeyboardButton(BTN_CONTACT), KeyboardButton(BTN_ADS)])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, one_time_keyboard=False)


async def get_user_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    """Oddiy foydalanuvchi klaviaturasi — admin/manager bo'lsa "🔐 Admin panel" tugmasi bilan.

    DB'dan foydalanuvchi turini tekshiradi, shu sabab admin panel/qidiruvdan
    "ortga" qaytaradigan har bir joyda (get_admin_keyboard bilan bir xil
    pattern) shu funksiya ishlatilishi kerak.
    """
    from database import PremiumSettings, User

    is_admin = user_id in (ADMIN_ID, MANAGER_ID)
    if not is_admin:
        user = await User.get_or_none(telegram_id=user_id)
        is_admin = bool(user and user.user_type == "admin")

    keyboard_rows = [row[:] for row in user_btns]
    # Premium/bepul guruh tugmalari faqat admin ularni yoqgan/ulagan bo'lsa ko'rinadi
    settings = await PremiumSettings.get_settings()
    group_row = [KeyboardButton(BTN_PREMIUM)] if settings.enabled else []
    if settings.free_chat_id:
        group_row.append(KeyboardButton(BTN_FREE_GROUP))
    if group_row:
        keyboard_rows.insert(1, group_row)
    if is_admin:
        keyboard_rows.append([KeyboardButton("🔐 Admin panel")])

    return ReplyKeyboardMarkup(keyboard_rows, resize_keyboard=True, one_time_keyboard=False)

