from telegram import KeyboardButton, ReplyKeyboardMarkup

from .settings import ADMIN_ID, MANAGER_ID


# DIQQAT: bu matnlar main.py dagi admin tugmalari (🎬 Kinolar, 📊 Statistika, 🔙 Ortga ...) regex'lari bilan
# to'qnashmasligi kerak — aks holda foydalanuvchi bosganda admin handleri ishga tushadi (tests/test_menu.py tekshiradi).
BTN_MOVIES = "🍿 Kinolar"
BTN_SERIAL = "📺 Seriallar"
BTN_SERIAL_OLD = "📺 Serial"  # eski klaviaturalarda qolgan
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
BTN_PREMIUM = "👑 VIP guruh"
BTN_PREMIUM_OLD = "💎 Premium guruh"  # Telegram eski klaviaturani /start gacha saqlaydi
BTN_FREE_GROUP = "🆓 Bepul guruh"
BTN_CONTACT = "📞 Admin bilan bog'lanish"
BTN_ADS = "🗞 Reklama berish"


def colored(text: str, style: str) -> KeyboardButton:
    """Rangli tugma: "primary" — ko'k, "success" — yashil, "danger" — qizil (Bot API `style`).

    PTB 22.6 da alohida parametr yo'q, shuning uchun api_kwargs. Eski Telegram ilovalari tugmani oddiy rangda ko'rsatadi.
    """
    return KeyboardButton(text, api_kwargs={"style": style})


# Asosiy menyu (o'rtadagi guruh/AI qatorlari get_user_keyboard() da qo'shiladi)
user_btns = [
    [colored(BTN_MOVIES, "primary"), colored(BTN_SERIAL, "primary")],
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
    [KeyboardButton(BTN_REFERRAL)],
    [KeyboardButton(BTN_CONTACT), KeyboardButton(BTN_ADS)],
    [KeyboardButton(BTN_BACK_MAIN)],
]


def movies_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(movies_menu_btns, resize_keyboard=True, one_time_keyboard=False)


def cabinet_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(cabinet_btns, resize_keyboard=True, one_time_keyboard=False)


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
    middle = [[colored(BTN_PREMIUM, "success")]] if settings.enabled else []
    middle.append(([KeyboardButton(BTN_FREE_GROUP)] if settings.free_chat_id else []) + [KeyboardButton(BTN_AI)])
    keyboard_rows[1:1] = middle
    if is_admin:
        keyboard_rows.append([KeyboardButton("🔐 Admin panel")])

    return ReplyKeyboardMarkup(keyboard_rows, resize_keyboard=True, one_time_keyboard=False)

