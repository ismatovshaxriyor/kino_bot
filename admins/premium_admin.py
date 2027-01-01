"""💎 Premium sozlamalari (faqat ADMIN_ID/MANAGER_ID): barcha sonlar, tariflar, guruhlar va buyurtmalar shu yerdan boshqariladi.

Matn kutiladigan qadamlar user_data['state'] = "PREM_..." bilan ishlaydi (general_message_handler shu yerga yo'naltiradi).
"""
import logging
import re
import time
from datetime import timedelta
from html import escape

from telegram import (
    ChatAdministratorRights, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton,
    KeyboardButtonRequestChat, ReplyKeyboardMarkup, Update,
)
from telegram.error import TelegramError
from telegram.ext import ContextTypes
from tortoise import timezone

from database import CardPayment, PremiumOrder, PremiumPlan, PremiumSettings, User
from cardwatch import load_api, save_api
from handlers.support_handler import contact_rows
from services import card_login
from services.card_pay import cards_of, confirm_payment, parse_card, pretty_card, watcher_alive
from services.premium import (
    complete_order, format_minutes, format_price, format_until, grant_premium, is_premium, leave_premium_chat,
    minutes_left, refund_stars_order, revoke_premium, user_label,
)
from services.premium_stats import DEFAULT_PERIOD, PERIODS, premium_stats_text
from utils.admin_btns import get_admin_keyboard
from utils.movie_card import parse_parts_link
from utils.settings import ADMIN_ID, MANAGER_ID

logger = logging.getLogger(__name__)

MAX_DAYS = 3650
MAX_PRICE = 1_000_000_000
MAX_STARS = 10_000
REVOKE_SECONDS = 300  # VIP'ni bekor qilish tasdig'i shuncha vaqt amal qiladi
REQUEST_IDS = {"premium": 71, "free": 72}

# maydon: (savol, eng kichik, eng katta)
NUMBER_FIELDS = {
    "trial_minutes": ("🎁 Bepul sinov necha <b>daqiqa</b> bo'lsin? (0 — sinov yo'q)", 0, 43200),
    "referral_need": ("🤝 Bonus uchun nechta do'st taklif qilish kerak?", 1, 1000),
    "offset_max": ("🔢 Noyob summa uchun narxga eng ko'pi bilan necha so'm qo'shilsin?\n\nBir vaqtda shuncha odam to'lay oladi.", 1, 1000),
    "offset_min": ("🔢 Noyob summa nechadan boshlansin? (odatda 1; ikki bot bitta kartaga ulansa, ikkinchisida 11)", 1, 1000),
    "referral_days": ("🤝 Taklif uchun necha <b>kun</b> VIP berilsin? (0 — bonus yo'q)", 0, 365),
}


def _is_owner(update: Update) -> bool:
    return update.effective_user.id in (ADMIN_ID, MANAGER_ID)


def parse_two_numbers(text: str) -> tuple[int, int] | None:
    """"30 15000", "30 15 000", "30 - 15.000" → (30, 15000)."""
    match = re.fullmatch(r"\s*(\d+)\s*[-–—:,;]?\s+(\d[\d\s.,]*)\s*", text)
    if not match:
        return None
    return int(match.group(1)), int(re.sub(r"\D", "", match.group(2)))


def parse_contact(text: str) -> str | None:
    """@user, user yoki t.me/user → "user"; noto'g'ri bo'lsa None."""
    match = re.fullmatch(r"(?:https?://)?(?:t\.me/|telegram\.me/)?@?([A-Za-z][A-Za-z0-9_]{3,31})/?", text.strip())
    return match.group(1) if match else None


def _yes(value: bool) -> str:
    return "✅ Ha" if value else "❌ Yo'q"


async def _page() -> tuple[str, InlineKeyboardMarkup]:
    s = await PremiumSettings.get_settings()
    plans = await PremiumPlan.all().order_by("days", "id")
    now = timezone.now()
    active = await User.filter(premium_until__gt=now).count()
    pending = await PremiumOrder.filter(status=PremiumOrder.PENDING, provider="manual").count()
    paid = await PremiumOrder.filter(status=PremiumOrder.PAID, paid_at__gte=now - timedelta(days=30)).values_list("price", "stars")
    income, stars = sum(p for p, _ in paid), sum(st or 0 for _, st in paid)

    plans_text = "\n".join(f"  • {p.days} kun — {format_price(p.price)}{f' yoki ⭐ {p.stars}' if p.stars else ''}" for p in plans) or "  <i>hali yo'q</i>"
    text = (
        "👑 <b>VIP sozlamalari</b>\n\n"
        f"Holati: <b>{'🟢 yoqilgan' if s.enabled else '🔴 o`chirilgan (foydalanuvchilarga ko`rinmaydi)'}</b>\n\n"
        f"👥 Hozir VIP'da: <b>{active}</b>\n🧾 Kutilayotgan buyurtma: <b>{pending}</b>\n💰 30 kunlik tushum: <b>{format_price(income)}</b> + ⭐ <b>{stars}</b>\n\n"
        f"🎁 Bepul sinov: <b>{format_minutes(s.trial_minutes) if s.trial_minutes else 'yo`q'}</b>\n"
        f"🤝 Taklif bonusi: <b>{f'{s.referral_need} ta do`st = {s.referral_days} kun' if s.referral_days else 'yo`q'}</b>\n"
        f"📢 Guruhga kirishda obuna shart: <b>{_yes(s.group_requires_sub)}</b>\n"
        f"📞 Admin manzili: <b>{'@' + s.contact if s.contact else 'kiritilmagan'}</b>\n"
        f"🗞 Reklama kanali: <b>{escape(s.ads_link or 'kiritilmagan')}</b>\n"
        f"👑 VIP guruh: <b>{escape(s.premium_chat_title or 'ulanmagan')}</b>\n"
        f"🆓 Bepul guruh: <b>{escape(s.free_chat_title or 'ulanmagan')}</b>\n\n"
        f"📋 Tariflar:\n{plans_text}"
    ).replace("`", "'")

    def b(label, action):
        return InlineKeyboardButton(label, callback_data=f"padm_{action}")

    rows = [
        [b("🔴 O'chirish" if s.enabled else "🟢 Yoqish", "toggle")],
        [b("📊 Statistika", "stats")],
        [b("🎁 Sinov vaqti", "num_trial_minutes")],
        [b("🤝 Do'stlar soni", "num_referral_need"), b("🤝 Bonus kunlari", "num_referral_days")],
        [b("➕ Tarif qo'shish", "planadd"), b("🗑 Tarif o'chirish", "plans")],
        [b("⭐ Stars narxi", "starplans"), b("↩️ Stars qaytarish", "refunds")],
        [b("👑 VIP guruh", "chat_premium"), b("🆓 Bepul guruh", "chat_free")],
        [b("📞 Admin manzili", "contact"), b("📢 Obuna sharti", "subtoggle")],
        [b("🗞 Reklama kanali", "ads")],
        [b("💳 Karta to'lovi", "card")],
        [b("👤 Foydalanuvchiga kun berish", "give")],
        [b("🚫 Foydalanuvchi VIP'ini bekor qilish", "revoke")],
        [b("🧾 Kutilayotgan buyurtmalar", "orders")],
    ]
    return text, InlineKeyboardMarkup(rows)


async def premium_admin_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """💎 Premium sozlamalari tugmasi."""
    if not _is_owner(update):
        await update.message.reply_text("⛔ Bu bo'lim faqat bosh admin uchun.")
        return
    context.user_data['state'] = None
    text, markup = await _page()
    await update.message.reply_text(text, reply_markup=markup, parse_mode="HTML")


BACK = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ VIP sozlamalari", callback_data="padm_home")]])
CARD_BACK = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Karta to'lovi", callback_data="padm_card")]])


async def premium_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _is_owner(update):
        await query.answer("⛔ Ruxsat yo'q", show_alert=True)
        return
    action = query.data.removeprefix("padm_")
    if context.user_data.get('state') != card_login.PASSWORD_STATE:  # kutilayotgan parol qidiruvga tushib ketmasin
        context.user_data['state'] = None

    async def show_home():
        text, markup = await _page()
        await query.edit_message_text(text, reply_markup=markup, parse_mode="HTML")

    async def ask(state, text):
        context.user_data['state'] = state
        await query.edit_message_text(f"{text}\n\n❌ Bekor qilish: /cancel", parse_mode="HTML", reply_markup=BACK)

    if action == "toggle":
        s = await PremiumSettings.get_settings()
        if not s.enabled:
            # Yarim tayyor premium foydalanuvchiga chiqib qolmasin
            has_offer = await PremiumPlan.exists() or s.trial_minutes > 0 or s.referral_days > 0
            if not has_offer:
                await query.answer("Avval kamida bitta tarif, sinov yoki bonus kiriting.", show_alert=True)
                return
        s.enabled = not s.enabled
        await s.save(update_fields=["enabled"])
        await query.answer("Yoqildi" if s.enabled else "O'chirildi")
        await show_home()
        return

    if action.startswith(("paid_", "cancel_", "nopay_")):
        await _close_order(query, context, action)
        return

    await query.answer()
    if action == "home":
        await show_home()
    elif action == "stats" or action.startswith("stats_"):
        period = action.removeprefix("stats").removeprefix("_")
        period = period if period in PERIODS else DEFAULT_PERIOD
        buttons = [InlineKeyboardButton(f"• {name} •" if key == period else name, callback_data=f"padm_stats_{key}")
                   for key, (name, _days) in PERIODS.items()]
        await query.edit_message_text(await premium_stats_text(context.bot, period), parse_mode="HTML",
                                      reply_markup=InlineKeyboardMarkup([buttons] + list(BACK.inline_keyboard)))
    elif action == "subtoggle":
        s = await PremiumSettings.get_settings()
        s.group_requires_sub = not s.group_requires_sub
        await s.save(update_fields=["group_requires_sub"])
        await show_home()
    elif action.startswith("num_") and action[4:] in NUMBER_FIELDS:
        await ask(f"PREM_NUM_{action[4:]}", NUMBER_FIELDS[action[4:]][0] + "\n\nFaqat son yuboring.")
    elif action == "planadd":
        await ask("PREM_PLAN", "➕ Kun va narxni (so'mda) yuboring.\n\nMasalan: <code>30 15000</code>")
    elif action == "contact":
        await ask("PREM_CONTACT", "📞 Admin username'ini yuboring.\n\nMasalan: <code>@admin</code>\nO'chirish uchun: <code>-</code>")
    elif action == "ads":
        await ask("PREM_ADS", "🗞 Reklama kanali havolasini yuboring. U «Reklama berish» bo'limida tugma bo'lib chiqadi.\n\n"
                              "Masalan: <code>@kanal</code> yoki <code>https://t.me/kanal</code>\nO'chirish uchun: <code>-</code>")
    elif action == "give":
        await ask("PREM_GIVE", "👤 Foydalanuvchi ID (yoki @username) va kun sonini yuboring.\n\nMasalan: <code>123456789 30</code>")
    elif action == "revoke":
        await ask("PREM_REVOKE", "🚫 Kimning VIP'i bekor qilinsin? ID yoki @username yuboring.\n\nHali hech narsa o'chmaydi: avval ma'lumotini ko'rsataman.")
    elif action in ("chat_premium", "chat_free"):
        await _ask_chat(query, context, action.removeprefix("chat_"))
    elif action == "plans" or action.startswith("plandel_"):
        if action != "plans":
            await PremiumPlan.filter(id=int(action.removeprefix("plandel_"))).delete()
        plans = await PremiumPlan.all().order_by("days", "id")
        rows = [[InlineKeyboardButton(f"🗑 {p.days} kun — {format_price(p.price)}", callback_data=f"padm_plandel_{p.id}")] for p in plans]
        await query.edit_message_text(
            "🗑 O'chirish uchun tarifni bosing. Oldin berilgan muddat va buyurtmalarga ta'sir qilmaydi." if plans else "📋 Tariflar yo'q.",
            reply_markup=InlineKeyboardMarkup(rows + list(BACK.inline_keyboard)),
        )
    elif action in ("card", "cardtoggle"):
        s = await PremiumSettings.get_settings()
        if action == "cardtoggle":
            s.card_enabled = not s.card_enabled
            await s.save(update_fields=["card_enabled"])
        text, markup = await _card_page(s)
        await query.edit_message_text(text, reply_markup=markup, parse_mode="HTML")
    elif action == "cardapi":
        await ask("PREM_CARDAPI", "🔑 <b>API kalit</b>\n\nKarta egasi my.telegram.org → <b>API development tools</b> bo'limida ilova ochadi. "
                                  "Chiqqan <b>api_id</b> va <b>api_hash</b> ni bitta xabarda, orasida probel bilan yuboring.\n\n"
                                  "Xabaringiz darhol o'chiriladi.")
    elif action == "cardlogin":
        if query.message.chat.type != "private":
            return
        if card_login.is_connected():
            await query.edit_message_text("✅ Akkaunt allaqachon ulangan. Boshqasini ulash uchun avval uni uzing.", reply_markup=CARD_BACK)
        elif load_api() is None:
            await query.edit_message_text("🔑 Avval API kalitni kiriting.", reply_markup=CARD_BACK)
        else:
            await query.edit_message_text("⏳ QR kod tayyorlanyapti...", reply_markup=CARD_BACK)
            card_login.start_login(context.application, context.bot, query.message.chat.id, context.user_data)
    elif action == "cardstop":
        card_login.stop_login()
    elif action == "cardout":
        await query.edit_message_text("🔌 Akkauntni uzasizmi? Avtomatik tasdiqlash to'xtaydi, qayta ulash uchun yana QR kod kerak bo'ladi.",
                                      reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Ha, uzish", callback_data="padm_cardoutyes")]] + list(CARD_BACK.inline_keyboard)))
    elif action == "cardoutyes":
        card_login.request_disconnect()
        await query.edit_message_text("⏳ Uzilyapti, bir daqiqada tasdiq xabari keladi.", reply_markup=CARD_BACK)
    elif action == "cardnum":
        await ask("PREM_CARDNUM", "💳 16 xonali karta raqamini yuboring. Humo yoki Uzcard ekanini bot o'zi aniqlaydi.\n\n"
                                  "Kartani o'chirish: <code>- humo</code> yoki <code>- uzcard</code>")
    elif action == "cardowner":
        await ask("PREM_CARDOWNER", "👤 Karta egasining ismini yuboring (to'lovchi shu ismni ko'radi).\n\nO'chirish: <code>-</code>")
    elif action.startswith("match_"):
        payment_id, order_id = action.removeprefix("match_").split("_")
        payment = await CardPayment.get_or_none(id=int(payment_id))
        ok = payment is not None and payment.order_id is None and await confirm_payment(context.bot, payment, int(order_id))
        await query.edit_message_text(f"✅ To'lov #{order_id} buyurtmaga biriktirildi." if ok else "⚠️ Bu to'lov yoki buyurtma allaqachon yopilgan.",
                                      reply_markup=BACK)
    elif action == "starplans":
        plans = await PremiumPlan.all().order_by("days", "id")
        rows = [[InlineKeyboardButton(f"{p.days} kun — {f'⭐ {p.stars}' if p.stars else 'Stars narxi yo`q'}".replace("`", "'"),
                                      callback_data=f"padm_star_{p.id}")] for p in plans]
        await query.edit_message_text(
            "⭐ Qaysi tarifga Stars narxi qo'yamiz?" if plans else "Avval tarif qo'shing.",
            reply_markup=InlineKeyboardMarkup(rows + list(BACK.inline_keyboard)),
        )
    elif action.startswith("star_"):
        await ask(f"PREM_STARS_{int(action.removeprefix('star_'))}", "⭐ Bu tarif necha Stars? Faqat son yuboring (0 — Stars bilan sotilmaydi).")
    elif action == "refunds":
        orders = await PremiumOrder.filter(status=PremiumOrder.PAID, provider="stars").order_by("-paid_at").limit(10).select_related("user")
        lines = ["↩️ <b>Stars to'lovlari</b> (oxirgi 10 ta)", "", "Qaytarilsa, berilgan kunlar ham ayiriladi.", ""]
        lines += [f"<b>#{o.id}</b> {user_label(o.user)}\n   {o.days} kun — ⭐ {o.stars}, {format_until(o.paid_at)}" for o in orders]
        rows = [[InlineKeyboardButton(f"↩️ #{o.id} — ⭐ {o.stars}", callback_data=f"padm_refundask_{o.id}")] for o in orders]
        await query.edit_message_text("\n".join(lines) if orders else "⭐ Stars to'lovlari hali yo'q.", parse_mode="HTML",
                                      reply_markup=InlineKeyboardMarkup(rows + list(BACK.inline_keyboard)))
    elif action.startswith("refundask_"):
        order_id = int(action.removeprefix("refundask_"))
        await query.edit_message_text(
            f"↩️ #{order_id} to'lovini qaytarasizmi? Buni ortga qaytarib bo'lmaydi.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Ha, qaytarish", callback_data=f"padm_refund_{order_id}")]] + list(BACK.inline_keyboard)))
    elif action.startswith("refund_"):
        try:
            order = await refund_stars_order(context.bot, int(action.removeprefix("refund_")))
        except TelegramError as e:
            await query.edit_message_text(f"❌ Telegram qaytarishni rad etdi: {e}", reply_markup=BACK)
            return
        if order is None:
            await query.edit_message_text("Bu to'lov allaqachon qaytarilgan.", reply_markup=BACK)
            return
        await query.edit_message_text(f"✅ #{order.id}: ⭐ {order.stars} qaytarildi, {order.days} kun ayirildi.", reply_markup=BACK)
        await context.bot.send_message(chat_id=order.user.telegram_id, text=f"↩️ #{order.id} to'lovingiz qaytarildi: ⭐ {order.stars}. VIP muddati mos ravishda kamaydi.")
    elif action == "orders":
        orders = await PremiumOrder.filter(status=PremiumOrder.PENDING, provider="manual").order_by("-id").limit(10).select_related("user")
        rows = []
        lines = ["🧾 <b>Kutilayotgan buyurtmalar</b> (oxirgi 10 ta)", ""]
        for o in orders:
            lines.append(f"<b>#{o.id}</b> {user_label(o.user)}\n   {o.days} kun — {format_price(o.price)}")
            rows.append([InlineKeyboardButton(f"✅ #{o.id} to'landi", callback_data=f"padm_paid_{o.id}"),
                         InlineKeyboardButton(f"❌ #{o.id}", callback_data=f"padm_cancel_{o.id}")])
        await query.edit_message_text("\n".join(lines) if orders else "🧾 Kutilayotgan buyurtma yo'q.", parse_mode="HTML",
                                      reply_markup=InlineKeyboardMarkup(rows + list(BACK.inline_keyboard)))


async def _card_page(s: PremiumSettings) -> tuple[str, InlineKeyboardMarkup]:
    cards = "\n".join(f"💳 {kind.title()}: <code>{pretty_card(number)}</code>" for kind, number in cards_of(s).items()) or "💳 Karta: <b>kiritilmagan</b>"
    auto = bool(cards_of(s)) and await watcher_alive()
    linked = card_login.is_connected()
    text = (
        "💳 <b>Karta to'lovi</b>\n\n"
        f"Karta usuli: <b>{'🟢 yoqilgan' if s.card_enabled else '🔴 o`chirilgan, faqat Stars sotiladi'}</b>\n"
        f"Avtomatik tasdiqlash: <b>{'🟢 ishlayapti' if auto else '🟡 ishlamayapti, buyurtmani siz tasdiqlaysiz'}</b>\n\n"
        f"🔗 Telegram akkaunt: <b>{'🟢 ulangan' if linked else '🔴 ulanmagan'}</b>\n🔑 API kalit: <b>{'kiritilgan' if load_api() else 'kiritilmagan'}</b>\n"
        f"{cards}\n👤 Egasi: <b>{escape(s.card_owner or 'kiritilmagan')}</b>\n"
        f"🔢 Noyob summa: narxga <b>{s.offset_min}–{s.offset_max}</b> so'm qo'shiladi"
    ).replace("`", "'")
    rows = [[("🔴 Kartani o'chirish" if s.card_enabled else "🟢 Kartani yoqish", "cardtoggle")],
            [("🔌 Akkauntni uzish", "cardout") if linked else ("🔗 Akkauntni ulash", "cardlogin"), ("🔑 API kalit", "cardapi")],
            [("💳 Karta raqami", "cardnum"), ("👤 Egasi", "cardowner")],
            [("🔢 Eng kami", "num_offset_min"), ("🔢 Eng ko'pi", "num_offset_max")]]
    return text, InlineKeyboardMarkup(
        [[InlineKeyboardButton(label, callback_data=f"padm_{a}") for label, a in row] for row in rows] + list(BACK.inline_keyboard))


async def _close_order(query, context, action: str) -> None:
    kind, order_id = action.split("_")
    if kind == "paid":
        done = await complete_order(int(order_id), allow_cancelled=True)
        if done is None:
            await query.answer("Bu buyurtma allaqachon yopilgan.", show_alert=True)
            return
        order, until = done
        await query.answer("Tasdiqlandi")
        await query.edit_message_text(
            f"✅ <b>Buyurtma #{order.id} to'landi</b>\n\n👤 {user_label(order.user)}\n📅 {order.days} kun — {format_price(order.price)}\n"
            f"⏳ {format_until(until)} gacha", parse_mode="HTML", reply_markup=BACK)
        await _notify_granted(context.bot, order.user.telegram_id, order.days, until, "✅ <b>To'lovingiz tasdiqlandi!</b>")
        return

    order = await PremiumOrder.get_or_none(id=int(order_id)).select_related("user")
    if kind == "nopay":
        # 60 daqiqadan o'tgan karta buyurtmasi CANCELLED bo'ladi — mijozning savoliga baribir javob berish kerak
        if not await PremiumOrder.filter(
            id=int(order_id), status__in=(PremiumOrder.PENDING, PremiumOrder.CANCELLED),
        ).update(status=PremiumOrder.REJECTED):
            await query.answer("Bu buyurtma allaqachon yopilgan.", show_alert=True)
            return
        await query.answer("Mijozga xabar yuborildi")
        await query.edit_message_text(
            f"❌ Buyurtma #{order.id}: pul tushmagan deb belgilandi.\n👤 {user_label(order.user)}\n\nPul keyin topilsa, pastdagi tugmani bosing.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Pul topildi, to'landi", callback_data=f"padm_paid_{order.id}")]] + list(BACK.inline_keyboard)))
        await context.bot.send_message(
            chat_id=order.user.telegram_id,
            text=f"❌ Buyurtma #{order.id}: admin kartani tekshirdi, pul tushmagan.\n\nTo'lagan bo'lsangiz, chekni yuboring 👇",
            reply_markup=InlineKeyboardMarkup(contact_rows(await PremiumSettings.get_settings())))
        return

    changed = await PremiumOrder.filter(id=int(order_id), status=PremiumOrder.PENDING).update(status=PremiumOrder.CANCELLED)
    if not changed:
        await query.answer("Bu buyurtma allaqachon yopilgan.", show_alert=True)
        return
    await query.answer("Bekor qilindi")
    await query.edit_message_text(f"❌ Buyurtma #{order.id} bekor qilindi.\n👤 {user_label(order.user)}", parse_mode="HTML", reply_markup=BACK)
    await context.bot.send_message(chat_id=order.user.telegram_id, text=f"❌ Buyurtma #{order.id} bekor qilindi.")


async def _notify_granted(bot, telegram_id: int, days: int, until, title: str) -> None:
    s = await PremiumSettings.get_settings()
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("🚪 VIP guruhga kirish", callback_data="prem_join")]]) if s.premium_chat_id else None
    await bot.send_message(
        chat_id=telegram_id, parse_mode="HTML", reply_markup=markup,
        text=f"{title}\n\n👑 Sizga <b>{days} kun</b> VIP berildi.\n⏳ Amal qiladi: <b>{format_until(until)}</b> gacha",
    )


# ---------- guruh ulash ----------

async def _ask_chat(query, context, kind: str) -> None:
    label = "👑 VIP" if kind == "premium" else "🆓 Bepul"
    context.user_data['state'] = f"PREM_CHAT_{kind}"
    rights = ChatAdministratorRights(
        is_anonymous=False, can_manage_chat=True, can_delete_messages=False, can_manage_video_chats=False,
        can_restrict_members=True, can_promote_members=False, can_change_info=False, can_invite_users=True,
        can_post_stories=False, can_edit_stories=False, can_delete_stories=False,
    )
    # Yopiq guruhning username'i yo'q — Telegram'ning o'z tanlash oynasi ID qidirib yurishdan qutqaradi
    button = KeyboardButton(f"👥 {label} guruhni tanlash", request_chat=KeyboardButtonRequestChat(
        request_id=REQUEST_IDS[kind], chat_is_channel=False,
        user_administrator_rights=rights, bot_administrator_rights=rights,
    ))
    await context.bot.send_message(
        chat_id=query.message.chat.id, parse_mode="HTML",
        text=f"{label} guruhni ulash\n\nPastdagi tugmani bosib guruhni tanlang yoki guruh ID sini yuboring "
             "(<code>-100...</code>).\n\nBot guruhda <b>admin</b> bo'lishi va «Taklif havolalari» hamda «A'zolarni bloklash» huquqiga ega "
             "bo'lishi kerak.\n\nUzish uchun <code>-</code> yuboring. Bekor qilish: /cancel",
        reply_markup=ReplyKeyboardMarkup([[button]], resize_keyboard=True, one_time_keyboard=True),
    )


async def premium_chat_shared_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin Telegram oynasidan guruh tanlaganda keladi."""
    shared = update.message.chat_shared
    kind = next((k for k, v in REQUEST_IDS.items() if v == shared.request_id), None)
    if kind and _is_owner(update):
        await _connect_chat(update, context, kind, shared.chat_id)


async def _connect_chat(update, context, kind: str, chat_id: int) -> None:
    reply = update.message.reply_text
    bot = context.bot
    s = await PremiumSettings.get_settings()
    other = s.free_chat_id if kind == "premium" else s.premium_chat_id
    if chat_id == other:
        await reply("⚠️ VIP va bepul guruh bitta guruh bo'la olmaydi. Boshqasini tanlang.")
        return
    try:
        chat = await bot.get_chat(chat_id=chat_id)
        me = await bot.get_chat_member(chat_id=chat_id, user_id=bot.id)
    except TelegramError as e:
        await reply(f"❌ Guruh topilmadi yoki bot unga qo'shilmagan.\n({e})")
        return
    if chat.type not in ("supergroup", "channel"):
        await reply("⚠️ Bu oddiy guruh: uning ID si keyin o'zgarib ketishi mumkin.\n\nGuruh sozlamalarida "
                    "«Yangi a'zolar uchun tarix»ni «Ko'rinadi» qiling (guruh superguruhga aylanadi), so'ng qayta tanlang.")
        return
    if me.status != "administrator" or not me.can_invite_users or (kind == "premium" and not me.can_restrict_members):
        await reply("❌ Botga guruhda admin huquqi bering: «Taklif havolalari»" + (" va «A'zolarni bloklash»" if kind == "premium" else "") + ". So'ng qayta tanlang.")
        return
    try:
        if kind == "premium":
            link = (await bot.create_chat_invite_link(chat_id=chat_id, creates_join_request=True, name="VIP bot")).invite_link
        elif chat.username:
            link = f"https://t.me/{chat.username}"
        else:
            link = (await bot.create_chat_invite_link(chat_id=chat_id, name="Bepul guruh")).invite_link
    except TelegramError as e:
        await reply(f"❌ Taklif havolasini yaratib bo'lmadi: {e}")
        return

    title = (chat.title or str(chat_id))[:255]
    for field, value in (("chat_id", chat_id), ("chat_title", title), ("chat_link", link)):
        setattr(s, f"{kind}_{field}", value)
    await s.save()
    context.user_data['state'] = None
    warning = ""
    if kind == "premium" and chat.username:
        warning = "\n\n⚠️ Bu guruh ochiq (username bor): VIP'siz odamlar ham kira oladi. Uni yopiq qiling."
    await reply(f"✅ Ulandi: {title}{warning}", reply_markup=get_admin_keyboard(update.effective_user.id))


# ---------- matn kutish ----------

async def _find_user(who: str) -> User | None:
    """ID yoki @username. Username egasi almashgan bo'lishi mumkin: bir nechta mos kelsa, eng oxirgi yangilangani."""
    if re.fullmatch(r"@\w{4,32}", who):
        return await User.filter(username__iexact=who[1:]).order_by("-updated_at").first()
    return await User.get_or_none(telegram_id=int(who)) if re.fullmatch(r"[0-9]{1,15}", who) else None


async def premium_admin_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = context.user_data.get('state') or ""
    if not _is_owner(update) or not update.message.text:
        return
    text = update.message.text.strip()
    reply = update.message.reply_text

    async def done(message):
        context.user_data['state'] = None
        await reply(message, parse_mode="HTML", reply_markup=BACK)

    if state.startswith("PREM_NUM_"):
        field = state.removeprefix("PREM_NUM_")
        _question, low, high = NUMBER_FIELDS[field]
        if not re.fullmatch(r"[0-9]{1,9}", text) or not low <= int(text) <= high:
            await reply(f"⚠️ {low} dan {high} gacha son yuboring.")
            return
        s = await PremiumSettings.get_settings()
        if (field == "offset_min" and int(text) > s.offset_max) or (field == "offset_max" and int(text) < s.offset_min):
            await reply(f"⚠️ Oraliq noto'g'ri bo'lib qoladi (hozir {s.offset_min}–{s.offset_max}).")
            return
        setattr(s, field, int(text))
        await s.save(update_fields=[field])
        await done("✅ Saqlandi.")

    elif state == "PREM_PLAN":
        numbers = parse_two_numbers(text)
        if not numbers or not 1 <= numbers[0] <= MAX_DAYS or not 1 <= numbers[1] <= MAX_PRICE:
            await reply("⚠️ Kun va narxni shunday yuboring: 30 15000")
            return
        days, price = numbers
        await PremiumPlan.create(days=days, price=price)
        await done(f"✅ Tarif qo'shildi: <b>{days} kun — {format_price(price)}</b>")

    elif state.startswith("PREM_STARS_"):
        if not re.fullmatch(r"[0-9]{1,6}", text) or int(text) > MAX_STARS:
            await reply(f"⚠️ 0 dan {MAX_STARS} gacha son yuboring.")
            return
        changed = await PremiumPlan.filter(id=int(state.removeprefix("PREM_STARS_"))).update(stars=int(text) or None)
        await done("✅ Saqlandi." if changed else "⚠️ Bu tarif o'chirilgan.")

    elif state == card_login.PASSWORD_STATE:
        password = update.message.text  # strip qilinmaydi: parolda probel bo'lishi mumkin
        await update.message.delete()
        context.user_data['state'] = None
        if not card_login.give_password(password):
            await reply("⌛ Ulash vaqti tugagan. Qayta boshlang.", reply_markup=CARD_BACK)

    elif state == "PREM_CARDAPI":
        await update.message.delete()
        match = re.fullmatch(r"([0-9]{4,12})\s+([0-9a-fA-F]{32})", text)
        if not match:
            await reply("⚠️ Shunday yuboring: api_id, probel, 32 belgili api_hash.")
            return
        save_api(int(match.group(1)), match.group(2).lower())
        context.user_data['state'] = None
        await reply("✅ API kalit saqlandi. Endi akkauntni ulang.", reply_markup=CARD_BACK)

    elif state == "PREM_CARDNUM":
        s = await PremiumSettings.get_settings()
        removing = re.fullmatch(r"-\s*(humo|uzcard)", text.lower())
        if removing:
            kind, number = removing.group(1), None
        else:
            parsed = parse_card(text)
            if parsed is None:
                await reply("⚠️ Karta raqami noto'g'ri. 16 ta raqamni tekshirib, qayta yuboring.")
                return
            kind, number = parsed
        setattr(s, f"{kind}_card", number)
        await s.save(update_fields=[f"{kind}_card"])
        await done(f"✅ {kind.title()} kartasi {'saqlandi: <code>' + pretty_card(number) + '</code>' if number else 'o`chirildi'}".replace("`", "'"))

    elif state == "PREM_CARDOWNER":
        s = await PremiumSettings.get_settings()
        s.card_owner = None if text == "-" else text[:128]
        await s.save(update_fields=["card_owner"])
        await done("✅ Saqlandi.")

    elif state == "PREM_CONTACT":
        contact = None if text == "-" else parse_contact(text)
        if text != "-" and contact is None:
            await reply("⚠️ Username noto'g'ri. Masalan: @admin")
            return
        s = await PremiumSettings.get_settings()
        s.contact = contact
        await s.save(update_fields=["contact"])
        await done(f"✅ Admin manzili: @{contact}" if contact else "✅ Admin manzili o'chirildi.")

    elif state == "PREM_ADS":
        try:
            link = parse_parts_link(f"https://t.me/{text[1:]}" if re.fullmatch(r"@\w{4,32}", text) else text)
        except ValueError as e:
            await reply(f"⚠️ {e}")
            return
        s = await PremiumSettings.get_settings()
        s.ads_link = link
        await s.save(update_fields=["ads_link"])
        await done(f"✅ Reklama kanali: {escape(link)}" if link else "✅ Reklama kanali olib tashlandi.")

    elif state == "PREM_GIVE":
        match = re.fullmatch(r"(\d{1,15}|@\w{4,32})\s+(\d{1,4})", text)
        if not match or not 1 <= int(match.group(2)) <= MAX_DAYS:
            await reply("⚠️ Shunday yuboring: 123456789 30")
            return
        who, days = match.group(1), int(match.group(2))
        user = await _find_user(who)
        if user is None:
            await reply("❌ Bunday foydalanuvchi topilmadi. U avval botda /start bosgan bo'lishi kerak.")
            return
        until = await grant_premium(user.id, days * 1440, "admin")
        await _notify_granted(context.bot, user.telegram_id, days, until, "🎁 <b>Admin sovg'asi!</b>")
        await done(f"✅ {user_label(user)}\n{days} kun berildi, {format_until(until)} gacha.")

    elif state == "PREM_REVOKE":
        user = await _find_user(text)
        if user is None:
            await reply("❌ Bunday foydalanuvchi topilmadi. ID yoki @username yuboring.")
            return
        if not is_premium(user):
            await done(f"ℹ️ {user_label(user)}\nFaol VIP'i yo'q, bekor qiladigan narsa ham yo'q.")
            return
        paid = await PremiumOrder.filter(user_id=user.id, status=PremiumOrder.PAID).order_by("-id").first()
        context.user_data['state'] = "PREM_REVOKE_OK"
        context.user_data['revoke'] = (user.telegram_id, user.premium_until, time.time())
        await reply(
            f"⚠️ <b>VIP'ni bekor qilish</b>\n\n👤 {user_label(user)}\n⏳ Qolgan: <b>{format_minutes(minutes_left(user))}</b> ({format_until(user.premium_until)} gacha)\n"
            + (f"💰 Oxirgi xaridi: #{paid.id}, {paid.days} kun, {f'⭐ {paid.stars}' if paid.stars else format_price(paid.price)}\n" if paid else "💰 Pul to'lamagan\n")
            + "\nVIP darhol tugaydi, odam VIP guruhdan chiqariladi va unga xabar boradi. <b>Pul avtomatik qaytarilmaydi.</b>\n\n"
            f"Tasdiqlash uchun aynan shuni yozing:\n<code>BEKOR {user.telegram_id}</code>\n\nBoshqa har qanday xabar amalni to'xtatadi.",
            parse_mode="HTML", reply_markup=BACK)

    elif state == "PREM_REVOKE_OK":
        telegram_id, until, asked_at = context.user_data.pop('revoke', (None, None, 0))
        if telegram_id is None or text != f"BEKOR {telegram_id}":
            await done("✅ To'xtatildi: tasdiq matni mos kelmadi. VIP o'zgarmadi.")
            return
        if time.time() - asked_at > REVOKE_SECONDS:
            await done("⌛ Tasdiqlash vaqti o'tdi. VIP o'zgarmadi, qaytadan boshlang.")
            return
        user = await User.get(telegram_id=telegram_id)
        minutes = await revoke_premium(user.id, until)
        if minutes is None:
            await done("⚠️ Shu orada muddat o'zgargan yoki tugagan. Hech narsa qilinmadi, qaytadan tekshiring.")
            return
        logger.info("VIP bekor qilindi: user=%s admin=%s daqiqa=%s", telegram_id, update.effective_user.id, minutes)
        left = await leave_premium_chat(context.bot, user)
        await done(f"🚫 <b>VIP bekor qilindi</b>\n\n👤 {user_label(user)}\nOlib tashlandi: <b>{format_minutes(minutes)}</b>"
                   + ("" if left else "\n⚠️ Guruhdan hali chiqmadi, bot o'zi qayta urinadi.")
                   + "\n\nAdashgan bo'lsangiz: «Foydalanuvchiga kun berish» orqali qaytaring.")
        await context.bot.send_message(
            chat_id=telegram_id, text="🚫 VIP'ingiz admin tomonidan bekor qilindi. Savolingiz bo'lsa, yozing 👇",
            reply_markup=InlineKeyboardMarkup(contact_rows(await PremiumSettings.get_settings())))
        for other in {ADMIN_ID, MANAGER_ID} - {update.effective_user.id}:
            await context.bot.send_message(chat_id=other, parse_mode="HTML",
                                           text=f"ℹ️ VIP bekor qilindi: {user_label(user)}\nOlib tashlandi: {format_minutes(minutes)}")

    elif state.startswith("PREM_CHAT_"):
        kind = state.removeprefix("PREM_CHAT_")
        if text == "-":
            s = await PremiumSettings.get_settings()
            for field in ("chat_id", "chat_title", "chat_link"):
                setattr(s, f"{kind}_{field}", None)
            await s.save()
            context.user_data['state'] = None
            await reply("✅ Guruh uzildi.", reply_markup=get_admin_keyboard(update.effective_user.id))
        elif re.fullmatch(r"-\d{5,20}", text):
            await _connect_chat(update, context, kind, int(text))
        else:
            await reply("⚠️ Guruh ID si -100 bilan boshlanadi. Yoki pastdagi tugma bilan tanlang.")
