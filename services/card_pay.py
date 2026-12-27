"""💳 Karta orqali avtomatik to'lov: @HUMOcardbot / @CardXabarBot xabarini buyurtma bilan solishtirish.

Har bir buyurtmaga noyob summa beriladi (15 000 → 15 007). Shu summa kartaga tushgani haqidagi xabarni
cardwatch.py (karta egasining akkaunti) o'qiydi va process_notice() ga beradi.
"""
import logging
import re
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from tortoise import timezone
from tortoise.exceptions import IntegrityError

from database import CardPayment, PremiumOrder, PremiumSettings
from services.premium import complete_order, format_price, format_until, user_label
from utils.settings import ADMIN_ID, MANAGER_ID

logger = logging.getLogger(__name__)

BANK_BOTS = {"humo": "HUMOcardbot", "uzcard": "CardXabarBot"}
PAY_MINUTES = 30    # foydalanuvchiga ko'rsatiladigan muddat
HOLD_MINUTES = 60   # summa shuncha vaqt band turadi (kechikkan o'tkazma boshqa odamniki bo'lib qolmasin)
HEARTBEAT_KEY = "cardwatch:alive"
HEARTBEAT_TTL = 180

# ---------- xabarni o'qish ----------

_INCOME = ("to'ldirish", "пополнение", "popolnenie", "зачисление", "zachislenie", "поступление", "kirim",
           "top-up", "top up", "перевод на карту", "perevod na kartu")
# Bular ham "➕" bilan keladi, lekin to'lov emas (bekor qilingan xarid, keshbek)
_NOT_PAYMENT = ("bekor", "отмен", "otmen", "возврат", "vozvrat", "cancel", "refund", "reversal", "cashback", "кэшбек", "кешбэк", "keshbek")
_AMOUNT_RE = re.compile(r"(?P<sign>[➕➖+\-−])\s*(?P<num>\d[\d.,'\s]*?)\s*(?P<cur>uzs|so'm|сум|sum|usd|eur|rub)\b")
_LAST4_RE = re.compile(r"\*+\s*(\d{4})\b")


def _to_tiyin(number: str) -> int | None:
    """"250.000,00", "15 000.50", "58,200.00", "5000" → tiyin. Oxirgi ajratgichdan keyin 2 raqam bo'lsa — tiyin."""
    compact = re.sub(r"[\s']", "", number)
    match = re.fullmatch(r"(\d[\d.,]*?)(?:[.,](\d{2}))?", compact)
    if not match:
        return None
    whole = re.sub(r"[.,]", "", match.group(1))
    return int(whole) * 100 + int(match.group(2) or 0)


def parse_notice(text: str | None) -> tuple[int, str] | None:
    """Kirim xabari → (so'm, kartaning oxirgi 4 raqami). Shubhali yoki kirim bo'lmagan har qanday xabar → None."""
    if not text:
        return None
    clean = re.sub(r"[\u2018\u2019\u02bb\u02bc`]", "'", text.lower()).replace("\u00a0", " ").replace("\u202f", " ")
    if any(w in clean for w in _NOT_PAYMENT) or not any(w in clean for w in _INCOME):
        return None
    amounts = _AMOUNT_RE.findall(clean)
    cards = set(_LAST4_RE.findall(clean))
    if len(amounts) != 1 or len(cards) != 1:
        return None
    sign, number, currency = amounts[0]
    if sign not in "➕+" or currency in ("usd", "eur", "rub"):
        return None
    tiyin = _to_tiyin(number)
    if not tiyin or tiyin % 100:  # bizning summalar doim butun so'm
        return None
    return tiyin // 100, cards.pop()


# ---------- karta raqami ----------

def parse_card(text: str) -> tuple[str, str] | None:
    """"9860 1234 ..." → ("humo", "98601234..."). 16 raqam va nazorat raqami (Luhn) tekshiriladi."""
    digits = re.sub(r"[\s-]", "", text)
    if not re.fullmatch(r"[0-9]{16}", digits):
        return None
    total = sum(int(d) if i % 2 else sum(divmod(int(d) * 2, 10)) for i, d in enumerate(digits))
    if total % 10:
        return None
    return ("humo" if digits.startswith("9860") else "uzcard"), digits


def pretty_card(digits: str) -> str:
    return " ".join(digits[i:i + 4] for i in range(0, 16, 4))


def cards_of(settings: PremiumSettings) -> dict[str, str]:
    return {k: v for k, v in (("humo", settings.humo_card), ("uzcard", settings.uzcard_card)) if v}


# ---------- buyurtma ----------

async def watcher_alive() -> bool:
    """Kuzatuvchi ishlayaptimi. Ishlamasa odamga avtomatik to'lov va'da qilinmaydi, admin tasdig'iga o'tiladi."""
    from utils.redis_manager import r
    try:
        return bool(await r.exists(HEARTBEAT_KEY))
    except Exception as e:
        logger.warning("Karta kuzatuvchisi holatini o'qib bo'lmadi: %s", e)
        return False


async def create_card_order(user, plan, settings: PremiumSettings) -> PremiumOrder | None:
    """Noyob summali buyurtma. Hamma summa band bo'lsa None. Bir odam bir vaqtda bitta summani band qiladi."""
    now = timezone.now()
    current = await PremiumOrder.filter(user_id=user.id, provider="card", status=PremiumOrder.PENDING).first()
    if current:
        fresh = current.created_at > now - timedelta(minutes=PAY_MINUTES - 5)
        if fresh and current.days == plan.days and current.price == plan.price:
            return current
        await PremiumOrder.filter(id=current.id, status=PremiumOrder.PENDING).update(status=PremiumOrder.CANCELLED)

    await release_expired_orders()
    for offset in range(settings.offset_min, settings.offset_max + 1):
        try:
            # Bir xil summali ikkita kutilayotgan buyurtmaga bazadagi UNIQUE indeks yo'l qo'ymaydi
            return await PremiumOrder.create(
                user=user, days=plan.days, price=plan.price, pay_amount=plan.price + offset, provider="card",
            )
        except IntegrityError:
            continue
    return None


async def release_expired_orders() -> None:
    await PremiumOrder.filter(
        provider="card", status=PremiumOrder.PENDING, created_at__lt=timezone.now() - timedelta(minutes=HOLD_MINUTES),
    ).update(status=PremiumOrder.CANCELLED)


# ---------- to'lov ----------

async def process_notice(bot, source: str, message_id: int, text: str, received_at: datetime) -> str:
    """Karta botidan kelgan bitta xabar. Natija: ignored / duplicate / paid / review."""
    parsed = parse_notice(text)
    if parsed is None:
        return "ignored"
    amount, last4 = parsed
    settings = await PremiumSettings.get_settings()
    card = cards_of(settings).get(source)
    if not card or card[-4:] != last4:
        return "ignored"  # egasining boshqa kartasi
    order = await PremiumOrder.get_or_none(external_id=f"{source}:{message_id}").select_related("user")
    if order is not None:
        payment = await CardPayment.get_or_none(source=source, message_id=message_id)
        if payment is not None and payment.order_id is None:
            # Premium berilgan, lekin xabar yuborilishidan oldin server o'chib qolgan
            await _announce(bot, payment, order, order.user.premium_until or received_at)
        return "duplicate"

    window = dict(provider="card", created_at__lte=received_at + timedelta(minutes=1),
                  created_at__gte=received_at - timedelta(minutes=HOLD_MINUTES))
    exact = await PremiumOrder.filter(
        pay_amount=amount, status__in=[PremiumOrder.PENDING, PremiumOrder.CANCELLED], **window)
    near = [] if len(exact) == 1 else await PremiumOrder.filter(
        provider="card", status__in=[PremiumOrder.PENDING, PremiumOrder.CANCELLED],
        price__lte=amount, pay_amount__gte=amount - 1000,
        created_at__gte=received_at - timedelta(hours=24), created_at__lte=received_at + timedelta(minutes=1),
    ).order_by("-id").limit(5).select_related("user")
    near = [o for o in near if amount <= o.price + 1000]
    if not exact and not near:
        return "ignored"  # egasining shaxsiy o'tkazmasi: saqlamaymiz va hech kimga ko'rsatmaymiz

    try:
        payment = await CardPayment.create(source=source, message_id=message_id, amount=amount, received_at=received_at)
    except IntegrityError:
        payment = await CardPayment.get(source=source, message_id=message_id)
        if payment.order_id or payment.reviewed:
            return "duplicate"

    if len(exact) == 1 and await confirm_payment(bot, payment, exact[0].id):
        return "paid"

    await CardPayment.filter(id=payment.id).update(reviewed=True)
    rows = [[InlineKeyboardButton(f"✅ #{o.id} · {o.user.first_name or o.user.telegram_id}"[:60], callback_data=f"padm_match_{payment.id}_{o.id}")]
            for o in (near or await PremiumOrder.filter(id__in=[o.id for o in exact]).select_related("user"))]
    await _tell_admins(bot, f"❓ <b>Kartaga {format_price(amount)} tushdi, lekin buyurtma aniq topilmadi</b>\n\n"
                            f"🕓 {format_until(received_at)} · {source.title()} *{last4}\n\nKimniki bo'lsa, shuni tanlang. "
                            "Hech kimniki bo'lmasa, e'tibor bermang.", InlineKeyboardMarkup(rows))
    return "review"


async def confirm_payment(bot, payment: CardPayment, order_id: int) -> bool:
    """To'lovni buyurtmaga bog'lab, muddat beradi. Bitta to'lov faqat bitta buyurtmaga ketadi (external_id UNIQUE)."""
    try:
        done = await complete_order(order_id, external_id=f"{payment.source}:{payment.message_id}", allow_cancelled=True)
    except IntegrityError:
        return False
    if done is None:
        return False
    await _announce(bot, payment, *done)
    return True


async def _announce(bot, payment: CardPayment, order: PremiumOrder, until: datetime) -> None:
    """Xabarlar yuborilgandan KEYIN belgilanadi: orada o'chib qolsa, qayta yonganda xabar yana yuboriladi."""
    settings = await PremiumSettings.get_settings()
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("🚪 Premium guruhga kirish", callback_data="prem_join")]]) \
        if settings.premium_chat_id else None
    await bot.send_message(
        chat_id=order.user.telegram_id, parse_mode="HTML", reply_markup=markup,
        text=f"✅ <b>To'lov qabul qilindi!</b>\n\n💎 {order.days} kun premium yoqildi.\n⏳ {format_until(until)} gacha",
    )
    await _tell_admins(bot, f"💳 <b>Yangi to'lov: {format_price(payment.amount)}</b>\n\n👤 {user_label(order.user)}\n📅 {order.days} kun · buyurtma #{order.id}")
    await CardPayment.filter(id=payment.id).update(order_id=order.id)


async def _tell_admins(bot, text: str, markup=None) -> None:
    for admin_id in {ADMIN_ID, MANAGER_ID}:
        await bot.send_message(chat_id=admin_id, text=text, parse_mode="HTML", reply_markup=markup)
