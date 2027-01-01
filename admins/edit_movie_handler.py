from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, ConversationHandler, CallbackQueryHandler, MessageHandler, filters, CommandHandler

from database import Countries, Genre, LanguageEnum, Movie, PremiumSettings, QualityEnum, DEFAULT_LANGUAGE
from utils.decorators import admin_required
from utils import error_notificator, get_movies_page
from utils.movie_card import parse_parts_link
from admins.movie_handlers import get_movies_keyboard

SELECTING_ACTION, WAITING_INPUT, SELECTING_PART_ACTION, \
WAITING_PART_YEAR, WAITING_PART_DESC, WAITING_PART_DURATION, \
SELECTING_PART_QUALITY = range(7)


async def warn_if_vip_is_off(bot, chat_id: int, movie) -> None:
    """VIP sotuvi o'chiq botda kino VIP qilinsa, uni hech kim ocholmaydi — admin buni bilsin."""
    if movie.is_vip and not (await PremiumSettings.get_settings()).enabled:
        await bot.send_message(chat_id=chat_id, text="⚠️ VIP sotuvi hozir o'chiq: bu kinoni adminlardan boshqa hech kim ocholmaydi.")


EDIT_MENU_PATTERN = (
    r"^(cancel_edit$|delete_confirm$|delete_yes$|delete_no$|"
    r"edit_field_(name|year|code|duration|genres|countries|quality|lang|desc|link|series|vip|file|parts)$|"
    r"set_quality_|set_lang_|"
    r"edit_genre_toggle_|edit_country_toggle_|"
    r"edit_genre_confirm$|edit_country_confirm$|"
    r"add_part$|delete_part_\d+$|noop_part$|"
    r"back_to_menu$)"
)


async def _edit_message(query, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    if query.message.caption:
        await query.edit_message_caption(caption=text, reply_markup=reply_markup, parse_mode="HTML")
    else:
        await query.edit_message_text(text=text, reply_markup=reply_markup, parse_mode="HTML")


def _build_genre_keyboard(genres: list[Genre], selected_ids: list[int]) -> InlineKeyboardMarkup:
    rows = []
    row = []
    selected = set(selected_ids)
    for idx, genre in enumerate(genres):
        mark = "✅ " if genre.genre_id in selected else ""
        row.append(InlineKeyboardButton(f"{mark}{genre.name}", callback_data=f"edit_genre_toggle_{genre.genre_id}"))
        if idx % 2 == 1:
            rows.append(row)
            row = []

    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("✅ Tasdiqlash", callback_data="edit_genre_confirm")])
    rows.append([InlineKeyboardButton("🔙 Ortga", callback_data="back_to_menu")])
    return InlineKeyboardMarkup(rows)


def _build_country_keyboard(countries: list[Countries], selected_ids: list[int]) -> InlineKeyboardMarkup:
    rows = []
    row = []
    selected = set(selected_ids)
    for idx, country in enumerate(countries):
        mark = "✅ " if country.country_id in selected else ""
        row.append(InlineKeyboardButton(f"{mark}{country.name}", callback_data=f"edit_country_toggle_{country.country_id}"))
        if idx % 2 == 1:
            rows.append(row)
            row = []

    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("✅ Tasdiqlash", callback_data="edit_country_confirm")])
    rows.append([InlineKeyboardButton("🔙 Ortga", callback_data="back_to_menu")])
    return InlineKeyboardMarkup(rows)

async def _prepare_add_part(movie_id: int, context: ContextTypes.DEFAULT_TYPE) -> str:
    """Qism qo'shishga tayyorgarlik: kerak bo'lsa birinchi qismga avto-konvert qiladi,
    keyingi qism raqamini hisoblaydi va video kutish bosqichi uchun promt matnini qaytaradi.
    """
    movie = await Movie.get_or_none(movie_id=movie_id)
    child_parts = await Movie.filter(parent_movie_id=movie_id).order_by('part_number')

    if not child_parts and movie and movie.file_id:
        # Birinchi qism qo'shilmoqda — avto-konvert
        # Ota-kinoning videosi 1-qism bo'ladi
        new_part1 = await Movie.create(
            movie_name=movie.movie_name,
            file_id=movie.file_id,
            parent_movie=movie,
            part_number=1,
            movie_year=movie.movie_year,
            movie_duration=movie.movie_duration,
            movie_description=movie.movie_description,
            movie_quality=movie.movie_quality,
            movie_language=movie.movie_language,
        )
        # M2M fieldlarni nusxalash
        await new_part1.movie_genre.add(*await movie.movie_genre.all())
        await new_part1.movie_country.add(*await movie.movie_country.all())

        # Ota-kinoning file_id ni tozalash (container bo'ladi)
        movie.file_id = None
        await movie.save()
        context.user_data['add_part_number_auto'] = 2
    else:
        # Keyingi qism raqamini hisoblash
        max_part = max([p.part_number for p in child_parts], default=0)
        context.user_data['add_part_number_auto'] = max_part + 1

    context.user_data['edit_field'] = 'add_part_file'
    next_num = context.user_data['add_part_number_auto']
    return (
        f"🎬 <b>{next_num}-qism uchun videoni yuboring:</b>\n\n"
        "(Video forward qiling yoki to'g'ridan-to'g'ri yuboring)\n\n"
        "Bekor qilish uchun /cancel bosing"
    )


@admin_required
async def start_add_part_direct(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Qismlar ro'yxati kartasidagi "➕ Qism qo'shish" tugmasi — to'g'ridan-to'g'ri
    kino tahrirlash menyusiga kirmasdan, video so'rash bosqichidan boshlaydi.
    """
    query = update.callback_query
    await query.answer()

    movie_id = int(query.data.removeprefix("add_part_direct_"))
    context.user_data['edit_movie_id'] = movie_id
    context.user_data['state'] = 'EDIT_MOVIE'
    context.user_data['editor_msg_id'] = query.message.message_id
    context.user_data['editor_is_caption'] = bool(query.message.caption)

    prompt = await _prepare_add_part(movie_id, context)
    await _edit_message(query, prompt)
    return WAITING_INPUT


@admin_required
async def start_edit_movie(update: Update, context: ContextTypes.DEFAULT_TYPE, movie_id: int = None):
    """Kinoni tahrirlashni boshlash"""
    query = update.callback_query

    if query:
        await query.answer()
        if movie_id is None:
            movie_id = int(query.data.split("_")[2])
        context.user_data['edit_movie_id'] = movie_id
        context.user_data['editor_msg_id'] = query.message.message_id
        context.user_data['editor_is_caption'] = bool(query.message.caption)
    else:
        # Message handlerdan chaqirilgan
        if movie_id is None:
            movie_id = context.user_data.get('edit_movie_id')

    context.user_data['state'] = 'EDIT_MOVIE'

    movie = await Movie.get_or_none(movie_id=movie_id).prefetch_related("movie_genre", "movie_country")
    if not movie:
        await _edit_message(query, "❌ Kino topilmadi.")
        context.user_data['state'] = None
        return ConversationHandler.END

    movie_genres = await movie.movie_genre.all().order_by('name')
    movie_countries = await movie.movie_country.all().order_by('name')

    series_label = "✅ Ha" if movie.is_series else "❌ Yo'q"

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"📝 Nomi: {movie.movie_name[:20]}...", callback_data="edit_field_name")],
        [InlineKeyboardButton(f"📅 Yil: {movie.movie_year or '-'}", callback_data="edit_field_year"),
         InlineKeyboardButton(f"📥 Kod: {movie.movie_code}", callback_data="edit_field_code")],
        [InlineKeyboardButton(f"⏱ Davomiylik: {movie.movie_duration or '-'} min", callback_data="edit_field_duration")],
        [InlineKeyboardButton(f"🎭 Janrlar: {len(movie_genres)} ta", callback_data="edit_field_genres"),
         InlineKeyboardButton(f"🌍 Davlatlar: {len(movie_countries)} ta", callback_data="edit_field_countries")],

        [InlineKeyboardButton(f"📺 Sifat: {movie.movie_quality.value if movie.movie_quality else '-'}", callback_data="edit_field_quality"),
         InlineKeyboardButton(f"🗣 Til: {movie.movie_language.value if movie.movie_language else '-'}", callback_data="edit_field_lang")],

        [InlineKeyboardButton("📝 Tavsifni o'zgartirish", callback_data="edit_field_desc")],
        [InlineKeyboardButton(f"🔗 Qolgan qismlari havolasi{' ✅' if movie.parts_link else ''}", callback_data="edit_field_link")],
        *([[InlineKeyboardButton(f"📺 Serial: {series_label}", callback_data="edit_field_series")]]
          if not movie.parent_movie_id else []),
        *([[InlineKeyboardButton(f"👑 VIP kino: {'✅ Ha' if movie.is_vip else '❌ Yo`q'}".replace("`", "'"), callback_data="edit_field_vip")]]
          if not movie.parent_movie_id else []),
        [InlineKeyboardButton("🎥 Video almashtirish", callback_data="edit_field_file")],

        [InlineKeyboardButton(f"🎬 Qismlar: {await Movie.filter(parent_movie=movie).count()} ta", callback_data="edit_field_parts")],

        [InlineKeyboardButton("🗑 O'chirish", callback_data="delete_confirm")],
        [InlineKeyboardButton("🔙 Bekor qilish", callback_data="cancel_edit")]
    ])

    text = f"📝 <b>Kino tahrirlash:</b>\n\n🎬 {movie.movie_name}\n\nO'zgartirmoqchi bo'lgan ma'lumotni tanlang:"

    # Xabarni tahrirlash
    if query:
        if query.message.caption:
            await query.edit_message_caption(caption=text, reply_markup=keyboard, parse_mode="HTML")
        else:
            await query.edit_message_text(text=text, reply_markup=keyboard, parse_mode="HTML")
    else:
        # Message handlerdan kelgan - oldingi xabarni tahrirlash
        msg_id = context.user_data.get('editor_msg_id')
        chat_id = update.effective_chat.id
        success = False

        if msg_id:
            is_caption = context.user_data.get('editor_is_caption', False)
            try:
                # Xabar turini tekshirish
                if is_caption:
                    await context.bot.edit_message_caption(
                        chat_id=chat_id, message_id=msg_id, caption=text, reply_markup=keyboard, parse_mode="HTML"
                    )
                else:
                    await context.bot.edit_message_text(
                        chat_id=chat_id, message_id=msg_id, text=text, reply_markup=keyboard, parse_mode="HTML"
                    )
                success = True
            except Exception:
                pass

        if not success:
            sent_msg = await context.bot.send_message(chat_id, text, reply_markup=keyboard, parse_mode="HTML")
            context.user_data['editor_msg_id'] = sent_msg.message_id
            context.user_data['editor_is_caption'] = False

    return SELECTING_ACTION

async def select_field_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Qaysi maydonni tahrirlashni tanlash"""
    query = update.callback_query
    await query.answer()
    data = query.data

    # Bekor qilish
    if data == "cancel_edit":
        movie_id = context.user_data.get('edit_movie_id')
        await query.delete_message()
        # Kinoni qayta ko'rsatish (user_callback dagi umovie_ logicni chaqirish o'rniga shunchaki xabar)
        await context.bot.send_message(chat_id=update.effective_chat.id, text=f"✅ Tahrirlash bekor qilindi. Kino ID: {movie_id}. Qayta ko'rish uchun menyuni ishlating.")

        context.user_data['state'] = None
        return ConversationHandler.END

    # O'chirishni so'rash
    if data == "delete_confirm":
        movie_id = context.user_data.get('edit_movie_id')
        parts_count = await Movie.filter(parent_movie_id=movie_id).count()

        warning = ""
        if parts_count > 0:
            warning = f"\n\n⚠️ <b>DIQQAT! Bu kinoning {parts_count} ta qismi bor.</b>\nOta-kinoni o'chirsangiz, barcha qismlar ham o'chib ketadi!"

        btns = [
            [InlineKeyboardButton("🗑 HA, O'CHIRISH", callback_data="delete_yes")],
            [InlineKeyboardButton("🔙 YO'Q, QAYTISH", callback_data="delete_no")]
        ]
        await _edit_message(
            query,
            f"🗑 <b>Kino o'chirilmoqda...</b>\n\nRostdan ham o'chirmoqchimisiz?{warning}",
            InlineKeyboardMarkup(btns)
        )
        return SELECTING_ACTION

    # O'chirishni tasdiqlash
    if data == "delete_yes":
        movie_id = context.user_data.get('edit_movie_id')
        movie = await Movie.get_or_none(movie_id=movie_id)
        if movie:
            await movie.delete()
            if query.message.caption:
                await query.edit_message_caption("🗑 <b>Kino muvaffaqiyatli o'chirildi!</b>", parse_mode="HTML", reply_markup=None)
            else:
                await query.edit_message_text("🗑 <b>Kino muvaffaqiyatli o'chirildi!</b>", parse_mode="HTML", reply_markup=None)
        else:
            if query.message.caption:
                await query.edit_message_caption("⚠️ Kino topilmadi.", reply_markup=None)
            else:
                await query.edit_message_text("⚠️ Kino topilmadi.", reply_markup=None)
        return ConversationHandler.END
        context.user_data['state'] = None

    if data == "delete_no":
        movie_id = context.user_data.get('edit_movie_id')
        return await start_edit_movie(update, context, movie_id=movie_id)

    # 📺 Serial belgisini almashtirish (bo'lim: foydalanuvchi menyusidagi "📺 Serial")
    if data == "edit_field_series":
        movie_id = context.user_data.get('edit_movie_id')
        movie = await Movie.get_or_none(movie_id=movie_id)
        if movie:
            movie.is_series = not movie.is_series
            await movie.save(update_fields=["is_series"])
        return await start_edit_movie(update, context, movie_id=movie_id)

    # 👑 VIP belgisi: qismlar ota-kinodan meros oladi (utils/movie_card.py::is_vip_movie)
    if data == "edit_field_vip":
        movie_id = context.user_data.get('edit_movie_id')
        movie = await Movie.get_or_none(movie_id=movie_id)
        if movie:
            movie.is_vip = not movie.is_vip
            await movie.save(update_fields=["is_vip"])
            await warn_if_vip_is_off(context.bot, update.effective_chat.id, movie)
        return await start_edit_movie(update, context, movie_id=movie_id)

    if data == "edit_field_genres":
        movie_id = context.user_data.get("edit_movie_id")
        movie = await Movie.get_or_none(movie_id=movie_id).prefetch_related("movie_genre")
        if not movie:
            await _edit_message(query, "⚠️ Kino topilmadi.")
            return ConversationHandler.END

        genres = await Genre.all().order_by('name')
        if not genres:
            await query.answer("Janrlar ro'yxati bo'sh.", show_alert=True)
            return SELECTING_ACTION

        selected_genres = await movie.movie_genre.all().order_by('name')
        context.user_data["edit_genre_ids"] = [g.genre_id for g in selected_genres]
        keyboard = _build_genre_keyboard(genres, context.user_data["edit_genre_ids"])
        await _edit_message(query, "🎭 <b>Janrlarni tanlang:</b>\n\nTanlanganlarini ✅ bilan belgilang.", keyboard)
        return SELECTING_ACTION

    if data.startswith("edit_genre_toggle_"):
        genre_id = int(data.split("_")[3])
        selected = context.user_data.setdefault("edit_genre_ids", [])
        if genre_id in selected:
            selected.remove(genre_id)
        else:
            selected.append(genre_id)

        genres = await Genre.all().order_by('name')
        keyboard = _build_genre_keyboard(genres, selected)
        await _edit_message(query, "🎭 <b>Janrlarni tanlang:</b>\n\nTanlanganlarini ✅ bilan belgilang.", keyboard)
        return SELECTING_ACTION

    if data == "edit_genre_confirm":
        movie_id = context.user_data.get("edit_movie_id")
        movie = await Movie.get_or_none(movie_id=movie_id)
        if not movie:
            await _edit_message(query, "⚠️ Kino topilmadi.")
            return ConversationHandler.END

        selected_ids = context.user_data.pop("edit_genre_ids", [])
        await movie.movie_genre.clear()
        if selected_ids:
            genres = await Genre.filter(genre_id__in=selected_ids).order_by('name')
            await movie.movie_genre.add(*genres)

        await query.answer("✅ Janrlar yangilandi.", show_alert=True)
        return await start_edit_movie(update, context, movie_id=movie_id)

    if data == "edit_field_countries":
        movie_id = context.user_data.get("edit_movie_id")
        movie = await Movie.get_or_none(movie_id=movie_id).prefetch_related("movie_country")
        if not movie:
            await _edit_message(query, "⚠️ Kino topilmadi.")
            return ConversationHandler.END

        countries = await Countries.all().order_by('name')
        if not countries:
            await query.answer("Davlatlar ro'yxati bo'sh.", show_alert=True)
            return SELECTING_ACTION

        selected_countries = await movie.movie_country.all().order_by('name')
        context.user_data["edit_country_ids"] = [c.country_id for c in selected_countries]
        keyboard = _build_country_keyboard(countries, context.user_data["edit_country_ids"])
        await _edit_message(query, "🌍 <b>Davlatlarni tanlang:</b>\n\nTanlanganlarini ✅ bilan belgilang.", keyboard)
        return SELECTING_ACTION

    if data.startswith("edit_country_toggle_"):
        country_id = int(data.split("_")[3])
        selected = context.user_data.setdefault("edit_country_ids", [])
        if country_id in selected:
            selected.remove(country_id)
        else:
            selected.append(country_id)

        countries = await Countries.all().order_by('name')
        keyboard = _build_country_keyboard(countries, selected)
        await _edit_message(query, "🌍 <b>Davlatlarni tanlang:</b>\n\nTanlanganlarini ✅ bilan belgilang.", keyboard)
        return SELECTING_ACTION

    if data == "edit_country_confirm":
        movie_id = context.user_data.get("edit_movie_id")
        movie = await Movie.get_or_none(movie_id=movie_id)
        if not movie:
            await _edit_message(query, "⚠️ Kino topilmadi.")
            return ConversationHandler.END

        selected_ids = context.user_data.pop("edit_country_ids", [])
        await movie.movie_country.clear()
        if selected_ids:
            countries = await Countries.filter(country_id__in=selected_ids).order_by('name')
            await movie.movie_country.add(*countries)

        await query.answer("✅ Davlatlar yangilandi.", show_alert=True)
        return await start_edit_movie(update, context, movie_id=movie_id)

    # Sifat va Til uchun alohida menyu
    if data == "edit_field_quality":
        btns = [[InlineKeyboardButton(q.value, callback_data=f"set_quality_{q.value}")] for q in QualityEnum]
        btns.append([InlineKeyboardButton("🔙 Ortga", callback_data="back_to_menu")])
        await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(btns))
        return SELECTING_ACTION

    if data == "edit_field_lang":
        btns = [[InlineKeyboardButton(l.value, callback_data=f"set_lang_{l.value}")] for l in LanguageEnum]
        btns.append([InlineKeyboardButton("🔙 Ortga", callback_data="back_to_menu")])
        await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(btns))
        return SELECTING_ACTION

    # Sifat/Til ni saqlash
    if data.startswith("set_quality_") or data.startswith("set_lang_"):
        movie_id = context.user_data.get('edit_movie_id')
        movie = await Movie.get_or_none(movie_id=movie_id)

        if data.startswith("set_quality_"):
            val = data.split("_", 2)[2] # set_quality_1080p -> 1080p
            movie.movie_quality = val
            msg = f"✅ Sifat o'zgartirildi: {val}"
        else:
            val = data.split("_", 2)[2]
            movie.movie_language = val
            msg = f"✅ Til o'zgartirildi: {val}"

        await movie.save()
        await query.answer(msg, show_alert=True)
        # Menyuga qaytish
        return await start_edit_movie(update, context, movie_id=movie_id)

    if data == "back_to_menu":
        movie_id = context.user_data.get('edit_movie_id')
        context.user_data.pop("edit_genre_ids", None)
        context.user_data.pop("edit_country_ids", None)
        return await start_edit_movie(update, context, movie_id=movie_id)

    if data == "noop_part":
        return SELECTING_ACTION

    # ========== QISMLAR BOSHQARUVI ==========
    if data == "edit_field_parts":
        movie_id = context.user_data.get('edit_movie_id')
        movie = await Movie.get_or_none(movie_id=movie_id)
        child_parts = await Movie.filter(parent_movie_id=movie_id).order_by('part_number')

        btns = []
        # Agar ota-kinoning file_id bor bo'lsa, u 1-qism
        if movie and movie.file_id:
            btns.append([
                InlineKeyboardButton(f"📀 1-qism (asosiy)", callback_data="noop_part"),
            ])
        for part in child_parts:
            label = f"{part.part_number}-qism"
            btns.append([
                InlineKeyboardButton(f"📀 {label}", callback_data="noop_part"),
                InlineKeyboardButton("✏️", callback_data=f"edit_movie_{part.movie_id}"),
                InlineKeyboardButton("🗑", callback_data=f"delete_part_{part.movie_id}")
            ])

        total = len(child_parts) + (1 if movie and movie.file_id else 0)
        btns.append([InlineKeyboardButton("➕ Qism qo'shish", callback_data="add_part")])
        btns.append([InlineKeyboardButton("🔙 Ortga", callback_data="back_to_menu")])

        text = f"🎬 <b>Qismlar boshqaruvi</b>\n\nJami: {total} ta qism"
        await _edit_message(query, text, InlineKeyboardMarkup(btns))
        return SELECTING_ACTION

    if data == "add_part":
        movie_id = context.user_data.get('edit_movie_id')
        prompt = await _prepare_add_part(movie_id, context)
        await _edit_message(query, prompt)
        return WAITING_INPUT

    if data.startswith("delete_part_"):
        part_movie_id = int(data.split("_")[2])
        part = await Movie.get_or_none(movie_id=part_movie_id)
        if part and part.parent_movie_id:
            await part.delete()
            await query.answer("🗑 Qism o'chirildi!", show_alert=True)
        else:
            await query.answer("⚠️ Qism topilmadi.", show_alert=True)

        # Qismlar ro'yxatiga qaytish
        movie_id = context.user_data.get('edit_movie_id')
        movie = await Movie.get_or_none(movie_id=movie_id)
        child_parts = await Movie.filter(parent_movie_id=movie_id).order_by('part_number')

        btns = []
        if movie and movie.file_id:
            btns.append([
                InlineKeyboardButton(f"📀 1-qism (asosiy)", callback_data="noop_part"),
            ])
        for p in child_parts:
            label = f"{p.part_number}-qism"
            btns.append([
                InlineKeyboardButton(f"📀 {label}", callback_data="noop_part"),
                InlineKeyboardButton("✏️", callback_data=f"edit_movie_{p.movie_id}"),
                InlineKeyboardButton("🗑", callback_data=f"delete_part_{p.movie_id}")
            ])

        total = len(child_parts) + (1 if movie and movie.file_id else 0)
        btns.append([InlineKeyboardButton("➕ Qism qo'shish", callback_data="add_part")])
        btns.append([InlineKeyboardButton("🔙 Ortga", callback_data="back_to_menu")])

        text = f"🎬 <b>Qismlar boshqaruvi</b>\n\nJami: {total} ta qism"
        await _edit_message(query, text, InlineKeyboardMarkup(btns))
        return SELECTING_ACTION

    # Video almashtirish — alohida prompt
    if data == "edit_field_file":
        context.user_data['edit_field'] = 'edit_field_file'
        prompt_text = (
            "🎥 <b>Yangi video yuboring:</b>\n\n"
            "Video forward qiling yoki to'g'ridan-to'g'ri yuboring.\n\n"
            "(Bekor qilish uchun /cancel bosing)"
        )
        if query.message.caption:
            await query.edit_message_caption(
                caption=prompt_text,
                reply_markup=None,
                parse_mode="HTML"
            )
        else:
            await query.edit_message_text(
                text=prompt_text,
                reply_markup=None,
                parse_mode="HTML"
            )
        return WAITING_INPUT

    # Text input talab qiladigan fieldlar
    field_map = {
        'edit_field_name': 'Nomi',
        'edit_field_year': 'Yili',
        'edit_field_code': 'Kodi (Dublicate bo\'lmasligi kerak)',
        'edit_field_duration': 'Davomiylik (daqiqada)',
        'edit_field_desc': 'Tavsif',
        'edit_field_link': 'Qolgan qismlari havolasi',
    }

    field_name = field_map.get(data)
    if not field_name:
        return SELECTING_ACTION

    context.user_data['edit_field'] = data

    prompt_text = f"✍️ <b>Yangi {field_name}ni kiriting:</b>\n\n(Bekor qilish uchun /cancel bosing)"
    if data == 'edit_field_link':
        prompt_text = (
            "🔗 <b>\"Qolgan qismlari\" havolasini yuboring:</b>\n\n"
            "Masalan: <code>https://t.me/kanal/123</code>\n"
            "Kartada bosiladigan <b>Qolgan qismlari</b> yozuvi bo'lib chiqadi.\n"
            "Havolani olib tashlash uchun <code>-</code> yuboring.\n\n"
            "(Bekor qilish uchun /cancel bosing)"
        )
    if query.message.caption:
        await query.edit_message_caption(
            caption=prompt_text,
            reply_markup=None, # Keyboardni olib tashlash
            parse_mode="HTML"
        )
    else:
        await query.edit_message_text(
            text=prompt_text,
            reply_markup=None, # Keyboardni olib tashlash
            parse_mode="HTML"
        )

    return WAITING_INPUT

async def receive_new_value(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Yangi qiymatni qabul qilish va saqlash"""
    msg = update.message
    if not msg or not msg.text:
        return
    new_value = msg.text
    movie_id = context.user_data.get('edit_movie_id')
    edit_field = context.user_data.get('edit_field')
    chat_id = update.effective_chat.id
    editor_msg_id = context.user_data.get('editor_msg_id')

    # Foydalanuvchi xabarini o'chirish
    try:
        await msg.delete()
    except Exception:
        pass

    async def show_error(error_text):
        if editor_msg_id:
            try:
                await context.bot.edit_message_caption(
                    chat_id=chat_id, message_id=editor_msg_id,
                    caption=f"⚠️ {error_text}\n\nQaytadan urinib ko'ring:", parse_mode="HTML"
                )
            except Exception:
                try:
                    await context.bot.edit_message_text(
                        chat_id=chat_id, message_id=editor_msg_id,
                        text=f"⚠️ {error_text}\n\nQaytadan urinib ko'ring:", parse_mode="HTML"
                    )
                except Exception:
                    pass

    movie = await Movie.get_or_none(movie_id=movie_id)
    if not movie:
        await show_error("Kino topilmadi.")
        return ConversationHandler.END

    try:
        if edit_field == 'edit_field_name':
            movie.movie_name = new_value
        elif edit_field == 'edit_field_year':
            if not new_value.isdecimal():
                await show_error("Yil raqam bo'lishi kerak!")
                return WAITING_INPUT
            movie.movie_year = int(new_value)
        elif edit_field == 'edit_field_code':
            if not new_value.isdecimal():
                await show_error("Kod raqam bo'lishi kerak!")
                return WAITING_INPUT
            # Check duplicate
            existing = await Movie.get_or_none(movie_code=int(new_value))
            if existing and existing.movie_id != movie_id:
                await show_error("Bu kod band!")
                return WAITING_INPUT
            movie.movie_code = int(new_value)
        elif edit_field == 'edit_field_duration':
            if not new_value.isdecimal():
                await show_error("Davomiylik faqat raqam bo'lishi kerak (daqiqada)!")
                return WAITING_INPUT
            movie.movie_duration = int(new_value)
        elif edit_field == 'edit_field_desc':
            movie.movie_description = new_value
        elif edit_field == 'edit_field_link':
            try:
                movie.parts_link = parse_parts_link(new_value)
            except ValueError as e:
                await show_error(str(e))
                return WAITING_INPUT
        elif edit_field in ('edit_field_file', 'add_part_file'):
            await show_error("⚠️ Iltimos, video yuboring! Matn qabul qilinmaydi.")
            return WAITING_INPUT

        await movie.save()

        # Muvaffaqiyatli saqlandi -> Menyuga qaytish (xabarni yangilash)
        return await start_edit_movie(update, context, movie_id)

    except Exception as e:
        await show_error(f"Xatolik: {e}")
        return WAITING_INPUT

async def receive_part_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Video qabul qilish (qism qo'shish uchun)"""
    edit_field = context.user_data.get('edit_field')
    movie_id = context.user_data.get('edit_movie_id')

    if edit_field == 'edit_field_file':
        if not update.message:
            return
        video = update.message.video or update.message.document
        if not video:
            return
        # Kinoning file_id sini yangilash
        file_id = video.file_id
        movie = await Movie.get_or_none(movie_id=movie_id)
        if not movie:
            await update.message.reply_text("❌ Kino topilmadi.")
            return ConversationHandler.END
        movie.file_id = file_id
        await movie.save()
        await update.message.reply_text("✅ Video muvaffaqiyatli saqlandi!")
        return await start_edit_movie(update, context, movie_id)

    if edit_field != 'add_part_file':
        # Bu holatda video kutilmaydi
        return WAITING_INPUT

    try:
        if not update.message:
            return
        video = update.message.video or update.message.document
        if not video:
            return
        file_id = video.file_id
        part_number = context.user_data.pop('add_part_number_auto', 2)
        movie = await Movie.get_or_none(movie_id=movie_id)

        if not movie:
            await update.message.reply_text("❌ Kino topilmadi.")
            context.user_data['state'] = None
            return ConversationHandler.END

        # Fayl ID ni saqlash
        context.user_data['new_part_file_id'] = file_id
        context.user_data['new_part_number'] = part_number

        # Tanlov: Nusxalash yoki Yangi kiritish
        btns = [
            [InlineKeyboardButton("📋 Nusxalash (Tezkor)", callback_data="copy_part_data")],
            [InlineKeyboardButton("✍️ Yangi kiritish", callback_data="new_part_data")],
            [InlineKeyboardButton("🔙 Bekor qilish", callback_data="cancel_part_add")]
        ]

        await update.message.reply_text(
            f"🎬 <b>{part_number}-qism</b> videosi qabul qilindi.\n\n"
            f"Ma'lumotlarni (Yil, Tavsif, Sifat...) qanday kiritamiz?",
            reply_markup=InlineKeyboardMarkup(btns),
            parse_mode="HTML"
        )
        return SELECTING_PART_ACTION

    except Exception as e:
        await error_notificator.notify(context, e, update)
        context.user_data['state'] = None
        return ConversationHandler.END

async def cancel_edit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("❌ Tahrirlash bekor qilindi.")

    context.user_data['state'] = None
    return ConversationHandler.END


async def create_part_movie_helper(update: Update, context: ContextTypes.DEFAULT_TYPE, copy_from_parent: bool):
    """Qismni yaratish logikasi (Nusxalash yoki Yangi)"""
    movie_id = context.user_data.get('edit_movie_id')
    file_id = context.user_data.get('new_part_file_id')
    part_number = context.user_data.get('new_part_number')
    movie = await Movie.get_or_none(movie_id=movie_id).prefetch_related("movie_genre", "movie_country")

    if not movie:
        await context.bot.send_message(chat_id=update.effective_chat.id, text="❌ Kino topilmadi.")
        context.user_data['state'] = None
        return ConversationHandler.END

    # Metadata tayyorlash
    if copy_from_parent:
        year = movie.movie_year
        duration = movie.movie_duration
        desc = movie.movie_description
        quality = movie.movie_quality
        lang = movie.movie_language
    else:
        year = context.user_data.get('new_part_year')
        duration = context.user_data.get('new_part_duration')
        desc = context.user_data.get('new_part_desc')
        quality = context.user_data.get('new_part_quality')
        lang = DEFAULT_LANGUAGE

    # Yangi qism (Movie) yaratish
    new_part = await Movie.create(
        movie_name=f"{movie.movie_name}",
        file_id=file_id,
        parent_movie=movie,
        part_number=part_number,
        movie_year=year,
        movie_duration=duration,
        movie_description=desc,
        movie_quality=quality,
        movie_language=lang,
    )
    # M2M fieldlarni nusxalash (Har doim nusxalanadi)
    await new_part.movie_genre.add(*await movie.movie_genre.all())
    await new_part.movie_country.add(*await movie.movie_country.all())

    msg_text = (
        f"✅ <b>{part_number}-qism</b> muvaffaqiyatli qo'shildi!\n\n"
        f"📝 Qism ma'lumotlarini tahrirlash uchun qismlar menyusidan ✏️ tugmasini bosing."
    )
    if update.callback_query:
        await update.callback_query.message.reply_text(msg_text, parse_mode="HTML")
    else:
         await update.message.reply_text(msg_text, parse_mode="HTML")

    # Kino detail sahifasiga qaytish
    return await start_edit_movie(update, context, movie_id=movie_id)


async def select_part_action_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == "cancel_part_add":
        await query.edit_message_text("❌ Qism qo'shish bekor qilindi.")
        context.user_data['state'] = None
        return ConversationHandler.END

    if data == "copy_part_data":
        await query.edit_message_text("📋 Ma'lumotlar nusxalanmoqda...")
        return await create_part_movie_helper(update, context, copy_from_parent=True)

    if data == "new_part_data":
        await query.edit_message_text("✍️ <b>Yilni kiriting:</b>\n\n(Masalan: 2024)", parse_mode="HTML")
        return WAITING_PART_YEAR

    return SELECTING_PART_ACTION

async def receive_part_year(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    text = update.message.text
    if not text.isdecimal():
        await update.message.reply_text("⚠️ Yil raqam bo'lishi kerak! Qaytadan kiriting:")
        return WAITING_PART_YEAR

    context.user_data['new_part_year'] = int(text)
    await update.message.reply_text("✍️ <b>Tavsifni kiriting:</b>", parse_mode="HTML")
    return WAITING_PART_DESC

async def receive_part_desc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    context.user_data['new_part_desc'] = update.message.text
    await update.message.reply_text("✍️ <b>Davomiylikni kiriting (daqiqada):</b>\n\n(Masalan: 120)", parse_mode="HTML")
    return WAITING_PART_DURATION

async def receive_part_duration(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    text = update.message.text
    if not text.isdecimal():
        await update.message.reply_text("⚠️ Davomiylik raqam bo'lishi kerak! Qaytadan kiriting:")
        return WAITING_PART_DURATION

    context.user_data['new_part_duration'] = int(text)

    btns = [[InlineKeyboardButton(q.value, callback_data=f"set_part_quality_{q.value}")] for q in QualityEnum]
    await update.message.reply_text("📺 <b>Sifatni tanlang:</b>", reply_markup=InlineKeyboardMarkup(btns), parse_mode="HTML")
    return SELECTING_PART_QUALITY

async def select_part_quality_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data.startswith("set_part_quality_"):
        val = data.split("_", 3)[3]
        context.user_data['new_part_quality'] = val

        await query.edit_message_text("✅ Ma'lumotlar saqlandi. Qism yaratilmoqda...")
        return await create_part_movie_helper(update, context, copy_from_parent=False)
    return SELECTING_PART_QUALITY


async def cancel_edit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("❌ Tahrirlash bekor qilindi.")

    context.user_data['state'] = None
    return ConversationHandler.END

edit_movie_handler = ConversationHandler(
    entry_points=[
        CallbackQueryHandler(start_edit_movie, pattern=r"^edit_movie_\d+$"),
        CallbackQueryHandler(start_add_part_direct, pattern=r"^add_part_direct_\d+$"),
    ],
    states={
        SELECTING_ACTION: [
            CallbackQueryHandler(start_edit_movie, pattern=r"^edit_movie_\d+$"),
            CallbackQueryHandler(select_field_callback, pattern=EDIT_MENU_PATTERN),
        ],
        WAITING_INPUT: [
            MessageHandler(filters.VIDEO | filters.Document.ALL, receive_part_video),
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_new_value),
        ],
        SELECTING_PART_ACTION: [CallbackQueryHandler(select_part_action_callback)],
        WAITING_PART_YEAR: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_part_year)],
        WAITING_PART_DESC: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_part_desc)],
        WAITING_PART_DURATION: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_part_duration)],
        SELECTING_PART_QUALITY: [CallbackQueryHandler(select_part_quality_callback)],
    },
    fallbacks=[CommandHandler('cancel', cancel_edit)],
)
