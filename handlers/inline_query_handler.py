import re
import logging

from telegram import (
    InlineQueryResultArticle,
    InputTextMessageContent,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from database import Movie, User
from utils import INLINE_THUMB_URL
from utils.decorators import ensure_movie_access, user_registered_required
from utils.movie_card import part_prefix
from utils.movie_open import open_movie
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
    title = f"{'👑 ' if movie.is_vip else ''}{part_prefix(movie)}{movie.movie_name} ({movie.movie_year or '?'})"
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


async def find_movie_by_arg(raw_arg: str) -> tuple[Movie | None, str | None]:
    """/kino argumentidan kinoni topadi: (kino, None) yoki (None, foydalanuvchiga xabar)."""
    part_id = _extract_part_id(raw_arg)
    if part_id is not None:
        # Kodsiz, o'ziga xos nomli qism — ichki movie_id bo'yicha qidiriladi
        # (utils/search.py orqali topilib, inline natijada shu formatda beriladi).
        movie = await Movie.get_or_none(movie_id=part_id)
        return (movie, None) if movie else (None, "📭 Kino topilmadi.")

    movie_code = _extract_movie_code(raw_arg)
    if movie_code is None:
        return None, "⚠️ Kod noto'g'ri formatda. Masalan: /kino 41 yoki /kino movie_41"

    movie = await Movie.get_or_none(movie_code=movie_code)
    if not movie:
        return None, f"📭 <b>{movie_code}</b> kodli kino topilmadi."
    return movie, None


@user_registered_required
async def inline_movie_command_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return

    if not context.args:
        await update.message.reply_text("⚠️ Foydalanish: /kino <kod>\nMasalan: /kino 41")
        return

    raw_arg = context.args[0]
    movie, error = await find_movie_by_arg(raw_arg)
    if movie is None:
        await update.message.reply_text(error, parse_mode="HTML")
        return

    # Obuna faqat kinoni ochish payti so'raladi; a'zo bo'lgach shu kino o'zi ochiladi.
    if not await ensure_movie_access(update, context, movie, resume=raw_arg):
        return

    user = await User.get(telegram_id=update.effective_user.id)
    await open_movie(
        context.bot, update.effective_chat.id, user, movie,
        user_id=update.effective_user.id, bot_username=context.bot.username,
    )
