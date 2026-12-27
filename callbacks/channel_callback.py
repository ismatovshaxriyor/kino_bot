import asyncio
from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from database import Channels, ChannelSubscription, User
from admins import get_channel_btns
from utils.checker import channel_button_text, get_join_by_request_status, is_bot_entry


async def channel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data_sp = query.data.split('_')

    if data_sp[1] == 'add':
        await query.delete_message()
        context.user_data['state'] = "WAITING_CHANNEL_USERNAME"

        await update.effective_message.reply_text(
            "📢 <b>Kanal, guruh yoki bot qo'shish:</b>\n\n"
            "Quyidagi usullardan biri orqali qo'shishingiz mumkin:\n"
            "1️⃣ Kanal yoki guruhdan biror xabarni shu yerga <b>forward (uzatish)</b> qiling <i>(eng osoni)</i>\n"
            "2️⃣ Username yoki ID sini yuboring (masalan: <code>@kanal_nomi</code> yoki <code>-100xxxxxxxxxx</code>)\n"
            "3️⃣ 🤖 Bot qo'shish uchun uning username'ini (<code>@bot_nomi</code>), t.me havolasini yuboring yoki botdan xabar forward qiling\n\n"
            "⚠️ <i>Eslatma: kanal yoki guruhga avval botni qo'shib, <b>admin</b> huquqini bering! "
            "Botlar uchun bu shart emas, lekin ularga obuna tekshirilmaydi — faqat havola tugmasi sifatida ko'rsatiladi.</i>\n\n"
            "❌ Bekor qilish: /cancel",
            parse_mode="HTML"
        )

    elif data_sp[1] == 'delete':
        # channel_delete_-100xxx formatida keladi
        channel_id = int('_'.join(data_sp[2:]))

        confirm_btns = [
            [
                InlineKeyboardButton(text='✅ Tasdiqlash', callback_data=f'confirm_channel_delete_{channel_id}'),
                InlineKeyboardButton(text='❌ Bekor qilish', callback_data='reject_channel_delete')
            ]
        ]

        channel = await Channels.get_or_none(channel_id=channel_id)
        if channel:
            keyboard = InlineKeyboardMarkup(confirm_btns)
            username_text = f"@{channel.username}" if channel.username else "yo'q"
            await query.edit_message_text(
                f"{'🤖 Bot' if is_bot_entry(channel) else '📢 Kanal'}: {channel.name}\n"
                f"🆔 ID: {channel.channel_id}\n"
                f"👤 Username: {username_text}\n\n"
                "⚠️ O'chirishni tasdiqlang.",
                reply_markup=keyboard
            )
        else:
            keyboard, i = await get_channel_btns()
            await query.edit_message_text("Kanal topilmadi.", reply_markup=keyboard)

    elif data_sp[1] == 'back':
        keyboard, i = await get_channel_btns()

        if i == 1:
            await query.edit_message_text("Kanallar topilmadi.", reply_markup=keyboard)
        else:
            await query.edit_message_text('📢 Kanallar:', reply_markup=keyboard)

    else:
        # channel_{channel_id} formatida - kanal tanlash
        # channel_id manfiy bo'lishi mumkin: channel_-100xxx
        try:
            channel_id = int('_'.join(data_sp[1:]))
            channel = await Channels.get_or_none(channel_id=channel_id)

            if channel:
                join_by_request = None if is_bot_entry(channel) else await get_join_by_request_status(context.bot, channel_id)
                if is_bot_entry(channel):
                    status_text = "🤖 <b>Turi:</b> Bot — obuna tekshirilmaydi, faqat havola tugmasi sifatida ko'rsatiladi"
                elif join_by_request is None:
                    status_text = "❓ <b>Holati:</b> Aniqlab bo'lmadi (bot administrator emasligi mumkin)"
                elif join_by_request:
                    status_text = "🔒 <b>Holati:</b> Yopiq — faqat tasdiqlash so'rovi orqali qo'shiladi"
                else:
                    status_text = "🔓 <b>Holati:</b> Ochiq — erkin qo'shiladi"

                btns = [
                    [
                        InlineKeyboardButton("🗑 O'chirish", callback_data=f"channel_delete_{channel_id}"),
                        InlineKeyboardButton("⬅️ Ortga qaytish", callback_data='channel_back')
                    ]
                ]
                keyboard = InlineKeyboardMarkup(btns)
                username_text = f"@{channel.username}" if channel.username else "yo'q"
                from utils.checker import get_channel_url
                channel_link = await get_channel_url(context.bot, channel)
                await query.edit_message_text(
                    f"{'🤖 <b>Bot:</b>' if is_bot_entry(channel) else '📢 <b>Kanal:</b>'} {escape(channel.name)}\n"
                    f"🆔 <b>ID:</b> <code>{channel.channel_id}</code>\n"
                    f"👤 <b>Username:</b> {username_text}\n"
                    f"🔗 <b>Havola:</b> {channel_link}\n"
                    f"{status_text}\n\n"
                    "Harakatni tanlang:",
                    reply_markup=keyboard,
                    parse_mode="HTML"
                )
            else:
                btn = [[InlineKeyboardButton("⬅️ Ortga qaytish", callback_data='channel_back')]]
                keyboard = InlineKeyboardMarkup(btn)
                await query.edit_message_text("Kanal allaqachon o'chirilgan.", reply_markup=keyboard)
        except ValueError:
            pass


async def check_subscription_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Foydalanuvchi a'zoligini qayta tekshirish callback'i"""
    from utils.checker import is_user_subscribed

    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id
    channels = await Channels.all()

    if not channels:
        await query.edit_message_text("✅ Hozircha majburiy kanallar yo'q.")
        return

    membership_results = await asyncio.gather(*(
        is_user_subscribed(context.bot, user_id, channel, use_cache=False)
        for channel in channels
    ))
    not_subscribed = [
        channel for channel, is_member in zip(channels, membership_results) if not is_member
    ]

    from services.premium import is_premium, reward_referrer
    if not_subscribed and context.user_data.get('pending_movie'):
        # So'rov chiqqandan keyin premium olgan odam kinosini obunasiz ochadi.
        # pending_movie bo'lmasa (masalan premium guruhga kirish) obuna odatdagidek so'raladi.
        user = await User.get_or_none(telegram_id=user_id)
        if is_premium(user):
            from handlers.premium_handler import open_pending_movie
            await query.edit_message_text("💎 Premium faol. Kinoni yuklayapmiz...")
            await open_pending_movie(update, context)
            return

    if not_subscribed:
        from utils.checker import subscription_rows
        keyboard = InlineKeyboardMarkup(await subscription_rows(context.bot, channels, not_subscribed))

        await query.edit_message_text(
            "⚠️ <b>Siz hali barcha kanallarga a'zo bo'lmadingiz!</b>\n\n"
            "Quyidagi kanallarga a'zo bo'ling yoki <b>qo'shilish so'rovi</b> yuboring, "
            "so'ngra <b>\"✅ Tekshirish\"</b> tugmasini bosing:",
            reply_markup=keyboard,
            parse_mode="HTML",
        )
    else:
        # Har bir kanal uchun "bot orqali tasdiqlangan obunachi" hodisasini
        # belgilaymiz (statistika uchun) — get_or_create bo'lgani sabab
        # foydalanuvchi qayta tekshirsa ham qatorlar takrorlanmaydi.
        # Botlar tekshirilmaydi, shuning uchun ular statistikaga "obunachi" bo'lib yozilmaydi
        await asyncio.gather(*(
            ChannelSubscription.get_or_create(channel=channel, telegram_id=user_id)
            for channel in channels if not is_bot_entry(channel)
        ))

        user = await User.get_or_none(telegram_id=user_id)
        if user is None:
            # Eski so'rov xabari: foydalanuvchi hali ro'yxatdan o'tmagan, menyusi ham yo'q
            await query.edit_message_text(
                "✅ Ajoyib! Siz barcha kanallarga a'zo bo'ldingiz!\n\n"
                "Endi botdan foydalanish uchun /start bosing."
            )
            return

        await reward_referrer(context.bot, user_id)

        pending_movie = context.user_data.pop('pending_movie', None)
        if pending_movie:
            from handlers.inline_query_handler import find_movie_by_arg
            from utils.movie_open import open_movie

            movie, _error = await find_movie_by_arg(pending_movie)
            if movie is not None:
                await query.edit_message_text(
                    "✅ Ajoyib! Siz barcha kanallarga a'zo bo'ldingiz!\n\n"
                    "🎬 Kinoni yuklayapmiz...",
                    parse_mode="HTML"
                )
                await open_movie(
                    context.bot, update.effective_chat.id, user, movie,
                    user_id=user_id, bot_username=context.bot.username,
                )
                return

        await query.edit_message_text(
            "✅ Ajoyib! Siz barcha kanallarga a'zo bo'ldingiz!\n\n"
            "Endi botdan to'liq foydalanishingiz mumkin — kerakli tugmani qayta bosing."
        )
