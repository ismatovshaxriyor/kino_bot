import re
import logging

from telegram import (
    InlineQueryResultArticle,
    InputTextMessageContent,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from database import Movie, User, UserMovieHistory
from utils import INLINE_THUMB_URL
from utils.decorators import channel_subscription_required, user_registered_required
from utils.movie_card import part_prefix, build_movie_card, build_parts_list_card, get_child_parts, is_privileged, send_linked_series_card
from utils.search import search_movies


MAX_INLINE_RESULTS = 15
logger = logging.getLogger(__name__)


async def _answer_inline_query_safely(query, results, cache_time: int = 30) -> None:
    try:
        await query.answer(results=results, cache_time=cache_time, is_personal=True)
    except BadRequest as e:
        msg = str(e).lower()
        # Inline query expires quickly; in this case we just ignore it.
        if "query is too old" in msg or "query id is invalid" in msg:
            logger.warning("Skipped expired inline query answer: %s", e)
            return
        raise


def _to_result(movie: Movie) -> InlineQueryResultArticle:
    title = f"{part_prefix(movie)}{movie.movie_name} ({movie.movie_year or '?'})"
    desc_rating = f"{movie.average_rating}/5" if movie.rating_count > 0 else "N/A"

    # O'ziga xos nom bergan qismlar (utils/search.py) movie_code'ga ega emas
    # (faqat qidiruv orqali topiladi, alohida kod berilmagan) — bunday holda
    # ichki movie_id bo'yicha topiladigan "part_<id>" formatidan foydalanamiz.
    if movie.movie_code:
        description = f"⭐ {desc_rating} • Kod: {movie.movie_code}"
        payload = f"movie_{movie.movie_code}"
    else:
        description = f"⭐ {desc_rating}"
        payload = f"part_{movie.movie_id}"

    return InlineQueryResultArticle(
        id=f"mv_{movie.movie_id}",
        title=title[:80],
        description=description[:256],
        thumbnail_url=INLINE_THUMB_URL if INLINE_THUMB_URL else None,
        input_message_content=InputTextMessageContent(f"/kino {payload}"),
    )


async def inline_query_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.inline_query
    if not query:
        return

    q = (query.query or "").strip()
    movies: list[Movie] = []

    if not q:
        await _answer_inline_query_safely(query, [], cache_time=5)
        return
    elif q.isdecimal():
        # code first
        exact = await Movie.get_or_none(movie_code=int(q))
        if exact:
            movies = [exact]
        name_matches, _ = await search_movies(q, limit=MAX_INLINE_RESULTS)
        if exact:
            movies.extend([m for m in name_matches if m.movie_id != exact.movie_id])
        else:
            movies = list(name_matches)
    else:
        movies, _ = await search_movies(q, limit=MAX_INLINE_RESULTS)

    results = [_to_result(movie) for movie in movies[:MAX_INLINE_RESULTS]]

    await _answer_inline_query_safely(query, results, cache_time=30)


def _extract_movie_code(raw_arg: str) -> int | None:
    value = raw_arg.strip()
    if value.isdecimal():
        return int(value)
    m = re.match(r"^movie_(\d+)$", value)
    if m:
        return int(m.group(1))
    return None


def _extract_part_id(raw_arg: str) -> int | None:
    """"part_<movie_id>" formatidagi (kodsiz qism) argumentni ajratib oladi."""
    m = re.match(r"^part_(\d+)$", raw_arg.strip())
    return int(m.group(1)) if m else None


@user_registered_required
@channel_subscription_required
async def inline_movie_command_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return

    if not context.args:
        await update.message.reply_text("⚠️ Foydalanish: /kino <kod>\nMasalan: /kino 41")
        return

    part_id = _extract_part_id(context.args[0])
    if part_id is not None:
        # Kodsiz, o'ziga xos nomli qism — ichki movie_id bo'yicha qidiriladi
        # (utils/search.py orqali topilib, inline natijada shu formatda beriladi).
        movie = await Movie.get_or_none(movie_id=part_id)
        if not movie:
            await update.message.reply_text("📭 Kino topilmadi.", parse_mode="HTML")
            return
    else:
        movie_code = _extract_movie_code(context.args[0])
        if movie_code is None:
            await update.message.reply_text("⚠️ Kod noto'g'ri formatda. Masalan: /kino 41 yoki /kino movie_41")
            return

        movie = await Movie.get_or_none(movie_code=movie_code)
        if not movie:
            await update.message.reply_text(f"📭 <b>{movie_code}</b> kodli kino topilmadi.", parse_mode="HTML")
            return

    user = await User.get(telegram_id=update.effective_user.id)

    # Link asosidagi serial — rasm/matn + har bir qism uchun havola tugmasi
    if movie.is_linked_series:
        child_parts = await get_child_parts(movie)
        await send_linked_series_card(
            context.bot, update.effective_chat.id, movie, child_parts,
            user=user, user_id=update.effective_user.id, bot_username=context.bot.username,
        )
        return

    # Qismli kino — qismlar ro'yxatini ko'rsatish. Bu bosqichda hali hech narsa
    # tomosha qilinmagani uchun tarixga (UserMovieHistory) yozilmaydi — aks holda
    # faqat ro'yxatni ochish ham "ko'rish" sifatida hisoblanib, statistika/
    # grafiklarni buzib yuboradi.
    child_parts = await get_child_parts(movie)
    if child_parts:
        parts_text, markup = build_parts_list_card(
            movie, child_parts, is_admin=is_privileged(user, update.effective_user.id)
        )
        await update.message.reply_text(parts_text, reply_markup=markup, parse_mode="HTML")
        return

    # Qismsiz kino — video + karta
    history, created = await UserMovieHistory.get_or_create(user=user, movie=movie)
    if not created:
        await history.save()

    caption, reply_markup = await build_movie_card(
        movie,
        user=user,
        user_id=update.effective_user.id,
        bot_username=context.bot.username,
    )

    if movie.file_id:
        try:
            await context.bot.send_video(
                chat_id=update.effective_chat.id,
                video=movie.file_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=reply_markup,
            )
            return
        except BadRequest:
            pass

    await update.message.reply_text(
        caption + "\n\n⚠️ Video fayli yaroqsiz yoki topilmadi.",
        parse_mode="HTML",
        reply_markup=reply_markup,
    )
