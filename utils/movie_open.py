"""Kinoni foydalanuvchi chatida ochish (umumiy mantiq).

/kino buyrug'i, deep-link va "✅ Tekshirish" (obunadan keyin davom ettirish) shu yerdan o'tadi.
Callback'larda update.message bo'lmaydi, shuning uchun hammasi bot + chat_id orqali yuboriladi.
"""
from telegram.error import BadRequest

from database import Movie, User, UserMovieHistory
from utils.decorators import can_open_movie, send_vip_prompt
from utils.movie_card import (
    build_movie_card,
    build_parts_list_card,
    get_child_parts,
    is_privileged,
    is_protected,
    send_linked_series_card,
)


async def open_movie(bot, chat_id: int, user: User, movie: Movie, *, user_id: int, bot_username: str) -> None:
    """Link serial → karta; qismli kino → qismlar ro'yxati; qismsiz kino → video + karta (tarixga yoziladi)."""
    # Obunadan keyingi "✅ Tekshirish" va sinov ham shu yerdan o'tadi: VIP kino ular orqali ochilib ketmasin
    if not await can_open_movie(user, movie, user_id):
        await send_vip_prompt(bot, chat_id, user, movie)
        return

    child_parts = await get_child_parts(movie)

    if movie.is_linked_series:
        await send_linked_series_card(
            bot, chat_id, movie, child_parts, user=user, user_id=user_id, bot_username=bot_username,
        )
        return

    # Qismli kino: ro'yxatni ochish "ko'rish" emas — tarix/statistikaga yozilmaydi.
    if child_parts:
        text, markup = build_parts_list_card(movie, child_parts, is_admin=is_privileged(user, user_id))
        await bot.send_message(chat_id=chat_id, text=text, reply_markup=markup, parse_mode="HTML")
        return

    history, created = await UserMovieHistory.get_or_create(user=user, movie=movie)
    if not created:
        await history.save()

    caption, reply_markup = await build_movie_card(
        movie, user=user, user_id=user_id, bot_username=bot_username,
    )

    if movie.file_id:
        try:
            await bot.send_video(
                chat_id=chat_id, video=movie.file_id, caption=caption,
                parse_mode="HTML", reply_markup=reply_markup,
                protect_content=await is_protected(movie, user, user_id),
            )
            return
        except BadRequest:
            pass

    await bot.send_message(
        chat_id=chat_id,
        text=caption + "\n\n⚠️ Video fayli yaroqsiz yoki topilmadi.",
        parse_mode="HTML",
        reply_markup=reply_markup,
    )
