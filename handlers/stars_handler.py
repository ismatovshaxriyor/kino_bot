"""⭐ Telegram Stars bilan avtomatik to'lov.

Telegram qoidasi: bot ichida raqamli xizmat faqat Stars (XTR) orqali sotiladi va bot /paysupport ga javob berishi shart.
Oqim: hisob-faktura → pre_checkout (10 soniyada javob) → successful_payment → muddat o'zi beriladi.
"""
import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, Update
from telegram.ext import ContextTypes

from database import PremiumOrder, PremiumSettings, User
from services.premium import complete_stars_payment, format_until, user_label
from utils.settings import ADMIN_ID, MANAGER_ID

logger = logging.getLogger(__name__)

PAYLOAD_RE = re.compile(r"prem:(\d+)")


def order_id_from(payload: str) -> int | None:
    match = PAYLOAD_RE.fullmatch(payload or "")
    return int(match.group(1)) if match else None


async def send_stars_invoice(bot, user, plan) -> None:
    order = await PremiumOrder.filter(
        user_id=user.id, status=PremiumOrder.PENDING, provider="stars", days=plan.days, stars=plan.stars,
    ).first() or await PremiumOrder.create(user=user, days=plan.days, price=0, stars=plan.stars, provider="stars")
    await bot.send_invoice(
        chat_id=user.telegram_id,
        title=f"Premium — {plan.days} kun",
        description="To'lovdan keyin premium darhol yoqiladi.",
        payload=f"prem:{order.id}",
        currency="XTR",
        prices=[LabeledPrice(f"{plan.days} kun", plan.stars)],
    )


async def pre_checkout_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Pul yechilishidan oldingi oxirgi tekshiruv."""
    query = update.pre_checkout_query
    order_id = order_id_from(query.invoice_payload)
    order = await PremiumOrder.get_or_none(id=order_id).select_related("user") if order_id else None
    valid = (order is not None and order.provider == "stars" and order.status == PremiumOrder.PENDING
             and order.user.telegram_id == query.from_user.id
             and query.currency == "XTR" and query.total_amount == order.stars)
    if valid and (await PremiumSettings.get_settings()).enabled:
        await query.answer(ok=True)
    else:
        await query.answer(ok=False, error_message="Bu hisob eskirgan yoki to'langan. Premium sahifasidan yangisini oching.")


async def successful_payment_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Pul yechildi. Telegram bu xabarni qayta yubormaydi, shuning uchun har qanday xatoda admin darhol xabar oladi."""
    payment = update.message.successful_payment
    telegram_id = update.effective_user.id
    charge_id = payment.telegram_payment_charge_id
    try:
        order_id = order_id_from(payment.invoice_payload)
        if order_id is None:
            raise ValueError(f"noma'lum payload: {payment.invoice_payload!r}")
        done = await complete_stars_payment(order_id, charge_id, payment.total_amount)
    except Exception as e:
        logger.exception("Stars to'lovini yozib bo'lmadi: user=%s charge=%s", telegram_id, charge_id)
        await update.message.reply_text("⚠️ To'lov qabul qilindi, lekin premium yoqilmadi. Admin xabardor qilindi, tez orada hal qiladi.")
        for admin_id in {ADMIN_ID, MANAGER_ID}:
            await context.bot.send_message(
                chat_id=admin_id, parse_mode="HTML",
                text=f"🚨 <b>Stars to'landi, lekin premium berilmadi!</b>\n\n👤 <code>{telegram_id}</code>\n⭐ {payment.total_amount}\n"
                     f"🧾 <code>{charge_id}</code>\nXato: {type(e).__name__}\n\nPremium sozlamalari → «Foydalanuvchiga kun berish» orqali bering.",
            )
        return
    if done is None:
        return  # shu to'lov allaqachon hisoblangan

    order, until = done
    settings = await PremiumSettings.get_settings()
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("🚪 Premium guruhga kirish", callback_data="prem_join")]]) \
        if settings.premium_chat_id else None
    await update.message.reply_text(
        f"✅ <b>To'lov qabul qilindi!</b>\n\n💎 {order.days} kun premium yoqildi.\n⏳ {format_until(until)} gacha",
        reply_markup=markup, parse_mode="HTML",
    )
    for admin_id in {ADMIN_ID, MANAGER_ID}:
        await context.bot.send_message(
            chat_id=admin_id, parse_mode="HTML",
            text=f"⭐ <b>Yangi to'lov: {order.stars} Stars</b>\n\n👤 {user_label(order.user)}\n📅 {order.days} kun",
        )


async def paysupport_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/paysupport — to'lov bo'yicha yordam (Telegram talabi)."""
    settings = await PremiumSettings.get_settings()
    user = await User.get_or_none(telegram_id=update.effective_user.id)
    orders = await PremiumOrder.filter(user_id=user.id, status=PremiumOrder.PAID).order_by("-id").limit(3) if user else []
    lines = ["💬 <b>To'lov bo'yicha yordam</b>", "", "Premium yoqilmagan bo'lsa yoki pulni qaytarmoqchi bo'lsangiz, adminga buyurtma raqamini yozing."]
    if orders:
        lines += ["", "Oxirgi to'lovlaringiz:"] + [f"• #{o.id} — {o.days} kun, {format_until(o.paid_at)}" for o in orders]
    if settings.contact:
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("💬 Adminga yozish", url=f"https://t.me/{settings.contact}")]])
    else:
        markup = None
        for admin_id in {ADMIN_ID, MANAGER_ID}:
            await context.bot.send_message(
                chat_id=admin_id, parse_mode="HTML",
                text=f"💬 To'lov bo'yicha yordam so'raldi: {user_label(user) if user else update.effective_user.id}",
            )
        lines += ["", "Admin xabardor qilindi."]
    await update.message.reply_text("\n".join(lines), reply_markup=markup, parse_mode="HTML")
